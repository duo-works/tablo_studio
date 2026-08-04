"""Aşama 6: tek tıkla uçtan uca üretim.

Arayüzdeki 12 adımın hepsini sırayla çalıştırır. Yeni bir mantık yazmaz; her
adımda arayüzün kullandığı fonksiyonun aynısını çağırır — böylece elle ilerleyen
akışla otomatik akış birbirinden ayrışmaz.

İki tasarım kararı:

1. **Devam edebilir.** Her adım önce diskteki çıktıya bakar. TTS'te hata alıp
   yeniden çalıştırırsanız arama/araştırma/senaryo yeniden üretilmez (ve LLM
   parası yeniden harcanmaz). `force=True` her şeyi baştan üretir.
2. **Streamlit'ten bağımsız.** İlerleme `on_progress` geri çağrısıyla bildirilir;
   böylece hem arayüzden hem betikten hem de testten çalışır.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from tablo.artwork_downloader import ensure_artwork_files, image_size
from tablo.audio.external_audio import apply_external_narration
from tablo.audio.mpt_voice_adapter import MPTVoiceAdapter
from tablo.audio.timeline_builder import synthesize_storyboard_audio
from tablo.config import load_config
from tablo.models import TabloProject
from tablo.project_manager import TabloProjectManager
from tablo.render.scene_renderer import render_storyboard_scenes
from tablo.render.video_composer import compose_final_video, concatenate_scene_videos
from tablo.research.artwork_search import search_candidates, used_artwork_ids
from tablo.research.research_service import ResearchService
from tablo.script.storyboard_generator import StoryboardGenerator
from tablo.vision.preview import render_region_map, render_scene_previews
from tablo.vision.region_detector import RegionDetector
from tablo.vision.scene_matcher import match_scenes

ProgressCallback = Callable[[str, str], None]

STEPS = (
    ("arama", "Tablo adayları aranıyor"),
    ("secim", "En iyi eser seçiliyor"),
    ("arastirma", "Kaynaklar toplanıyor ve doğrulanıyor"),
    ("senaryo", "Senaryo yazılıyor"),
    ("bolgeler", "Tablo inceleniyor, bölgeler bulunuyor"),
    ("eslestirme", "Sahneler bölgelerle eşleştiriliyor"),
    ("ses", "Sahne sahne seslendiriliyor"),
    ("video", "Sahneler render ediliyor ve birleştiriliyor"),
)


class AutoPipelineError(RuntimeError):
    """Hangi adımda kalındığını taşıyan hata."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(f"{step}: {message}")
        self.step = step


@dataclass
class AutoResult:
    manager: TabloProjectManager
    final_video: Optional[Path] = None
    combined_video: Optional[Path] = None
    warnings: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def project(self) -> TabloProject:
        return self.manager.project


def _audio_is_stale(
    manager: TabloProjectManager, storyboard, narration: Path
) -> bool:
    """Diskteki seslendirme bu senaryoya mı ait?

    "narration.mp3 var" demek yetmiyor: senaryo yeniden üretildiğinde sahneler
    değişiyor ama eski ses dosyaları yerinde kalıyor. Bu kontrol olmadan
    otomatik akış ses adımını atlayıp videoya ESKİ anlatımı koyuyordu.
    """
    timeline = manager.load_timeline()
    if timeline is None or not narration.exists():
        return True
    # Taze senaryoda süre alanları boştur; dolu olması sesin bu senaryo için
    # üretildiğini gösterir.
    if any(scene.audio_duration is None for scene in storyboard.scenes):
        return True
    recorded = {item.get("scene_id") for item in timeline.get("scenes", [])}
    return recorded != {scene.scene_id for scene in storyboard.scenes}


def run_auto_pipeline(
    subject: str = "",
    *,
    providers: Optional[list[str]] = None,
    duration: int = 60,
    # None = config.toml'daki [voice] varsayılanları.
    voice_name: Optional[str] = None,
    voice_rate: Optional[float] = None,
    gap_seconds: Optional[float] = None,
    fps: int = 30,
    burn_subtitles: bool = True,
    manager: Optional[TabloProjectManager] = None,
    force: bool = False,
    on_progress: Optional[ProgressCallback] = None,
    voice_adapter=None,
    # Bu adımdan sonra dur. "eslestirme" verildiğinde kadrajlar hesaplanmış
    # ama ses üretilmemiş bir proje kalır — dışarıda seslendirme yaptırıp
    # `external_audio` ile geri dönmek için kullanılır.
    stop_after: Optional[str] = None,
    # Dolu ise TTS hiç çalıştırılmaz; bu dosya anlatım olarak kullanılır.
    external_audio: Optional[Path] = None,
    external_align: str = "auto",
    whisper_model: str = "small",
) -> AutoResult:
    """Konudan final.mp4'e kadar tüm akışı çalıştırır."""
    if stop_after is not None and stop_after not in dict(STEPS):
        raise ValueError(f"Bilinmeyen adım: {stop_after}")
    voice_cfg = load_config().voice
    voice_name = voice_name or voice_cfg.default_voice
    voice_rate = voice_cfg.default_rate if voice_rate is None else voice_rate
    gap_seconds = voice_cfg.gap_seconds if gap_seconds is None else gap_seconds

    labels = dict(STEPS)
    result = AutoResult(manager=manager) if manager is not None else None

    def report(step: str, detail: str = "") -> None:
        if on_progress:
            on_progress(labels.get(step, step), detail)

    def skip(step: str, detail: str) -> None:
        report(step, f"atlandı — {detail}")
        result.skipped.append(step)

    def halt(step: str) -> bool:
        return stop_after == step

    # ------------------------------------------------------------- 1. arama
    # Eser zaten seçiliyse aramaya hiç çıkılmaz: aksi hâlde yarıda kalmış bir
    # projeye devam ederken boşuna müze taraması yapılıp proje konusu eziliyordu.
    already_chosen = manager is not None and manager.project.selected_artwork is not None
    if force or (not already_chosen and (manager is None or manager.load_candidates() is None)):
        report("arama")
        try:
            if manager is None:
                manager = TabloProjectManager.create(
                    name=subject.strip() or "otomatik-konu",
                    subject=subject.strip(),
                    target_duration_seconds=duration,
                    auto_topic=not subject.strip(),
                )
            search = search_candidates(subject, providers=providers or ["met", "artic"])
            manager.project.subject = search.query
            manager.project.auto_topic = search.auto_topic
            manager.save_candidates(search)
        except Exception as exc:  # noqa: BLE001 - adım adı hataya iliştirilir
            raise AutoPipelineError("arama", f"{type(exc).__name__}: {exc}") from exc
        if result is None:
            result = AutoResult(manager=manager)
        report("arama", f"{len(search.eligible)} uygun aday")
    else:
        skip("arama", "adaylar zaten kayıtlı")

    if halt("arama"):
        return result

    # ------------------------------------------------------------- 2. seçim
    if manager.project.selected_artwork is None or force:
        report("secim")
        candidates = manager.load_candidates()
        ranked = candidates.top(10) if candidates else []
        # Aynı eseri ikinci kez anlatmak kanalda tekrar demek. Farklı sorgular
        # aynı tabloya çıkabildiği için konu süzgeci bunu yakalayamıyor; ölçüt
        # eserin kimliği olmalı. Hepsi kullanılmışsa en iyisine geri dönülür —
        # üretimi tamamen durdurmak daha kötü bir davranış olurdu.
        # Projenin KENDİ eseri "kullanılmış" sayılmaz; aksi hâlde `force` ile
        # yeniden çalıştırınca sistem kendi tablosunu atlayıp başkasına geçerdi.
        already_used = used_artwork_ids(exclude_slug=manager.project.slug)
        fresh = [item for item in ranked if item.source_id not in already_used]
        top = fresh or ranked
        if fresh and ranked and fresh[0].source_id != ranked[0].source_id:
            report("secim", f"{len(ranked) - len(fresh)} eser daha önce kullanılmış, atlandı")
        if not top:
            raise AutoPipelineError(
                "secim", "ölçütleri karşılayan kamu malı tablo bulunamadı"
            )
        try:
            manager.select_artwork(top[0])
        except ValueError as exc:
            raise AutoPipelineError("secim", str(exc)) from exc
        report("secim", top[0].title)
    else:
        skip("secim", manager.project.selected_artwork.title)

    candidate = manager.project.selected_artwork

    if halt("secim"):
        return result

    # -------------------------------------------------------- 3. araştırma
    pack = manager.load_sources()
    research = manager.load_research()
    if pack is None or research is None or force:
        report("arastirma")
        try:
            pack, research = ResearchService().research(candidate)
            manager.save_research(pack, research)
        except Exception as exc:  # noqa: BLE001
            raise AutoPipelineError("arastirma", f"{type(exc).__name__}: {exc}") from exc
        report("arastirma", f"{len(research.facts)} doğrulanmış bilgi")
    else:
        skip("arastirma", f"{len(research.facts)} bilgi kayıtlı")

    if halt("arastirma"):
        return result

    # ----------------------------------------------------------- 4. senaryo
    storyboard = manager.load_storyboard()
    if storyboard is None or force:
        report("senaryo")
        try:
            storyboard, warnings = StoryboardGenerator().generate(
                candidate, research.facts, pack, manager.project.target_duration_seconds
            )
            manager.save_storyboard(storyboard)
        except Exception as exc:  # noqa: BLE001
            raise AutoPipelineError("senaryo", f"{type(exc).__name__}: {exc}") from exc
        result.warnings.extend(warnings)
        report("senaryo", f"{len(storyboard.scenes)} sahne")
    else:
        skip("senaryo", f"{len(storyboard.scenes)} sahne kayıtlı")

    if halt("senaryo"):
        return result

    # ---------------------------------------------------------- 5. bölgeler
    try:
        files = ensure_artwork_files(candidate, manager.artwork_dir)
        width, height = image_size(files["original"])
    except Exception as exc:  # noqa: BLE001
        raise AutoPipelineError("bolgeler", f"tablo hazırlanamadı: {exc}") from exc

    region_set = manager.load_regions()
    if region_set is None or force:
        report("bolgeler")
        try:
            region_set = RegionDetector().detect(
                files["vision"],
                width,
                height,
                {
                    "artwork_id": candidate.source_id,
                    "title": candidate.title,
                    "artist": candidate.artist,
                },
            )
            manager.save_regions(region_set)
            render_region_map(
                files["preview"], region_set, manager.previews_dir / "region_map.jpg"
            )
        except Exception as exc:  # noqa: BLE001
            raise AutoPipelineError("bolgeler", f"{type(exc).__name__}: {exc}") from exc
        result.warnings.extend(region_set.warnings)
        report("bolgeler", f"{len(region_set.regions)} bölge")
    else:
        skip("bolgeler", f"{len(region_set.regions)} bölge kayıtlı")

    if halt("bolgeler"):
        return result

    # ------------------------------------------------------- 6. eşleştirme
    needs_matching = force or any(
        scene.region_id is None or scene.camera.start_crop is None
        for scene in storyboard.scenes
    )
    if needs_matching:
        report("eslestirme")
        try:
            warnings = match_scenes(storyboard, region_set)
            manager.save_regions(region_set)  # Türkçe etiketler burada üretilir
            manager.save_storyboard(storyboard)
            render_scene_previews(
                files["preview"], storyboard, region_set, manager.previews_dir
            )
        except Exception as exc:  # noqa: BLE001
            raise AutoPipelineError("eslestirme", f"{type(exc).__name__}: {exc}") from exc
        result.warnings.extend(warnings)
        report("eslestirme", f"{len(storyboard.scenes)} sahne eşleşti")
    else:
        skip("eslestirme", "kadrajlar zaten hesaplanmış")

    if halt("eslestirme"):
        return result

    # -------------------------------------------------------------- 7. ses
    narration = manager.root / "audio" / "narration.mp3"
    # Dışarıdan ses verildiyse tazelik kontrolü atlanır: kullanıcı dosyayı
    # bilerek verdi, "zaten ses var" diye yok saymak sessiz bir hata olurdu.
    if external_audio is not None:
        report("ses", f"dış ses hizalanıyor ({external_audio.name})")
        try:
            timeline = apply_external_narration(
                storyboard,
                manager,
                external_audio,
                method=external_align,
                whisper_model=whisper_model,
            )
        except Exception as exc:  # noqa: BLE001
            raise AutoPipelineError("ses", f"{type(exc).__name__}: {exc}") from exc
        result.warnings.extend(timeline.warnings)
        report("ses", f"{timeline.total_duration:.1f} sn ({len(storyboard.scenes)} sahne)")
    elif _audio_is_stale(manager, storyboard, narration) or force:
        report("ses")
        try:
            timeline = synthesize_storyboard_audio(
                storyboard,
                manager.root / "audio",
                adapter=voice_adapter or MPTVoiceAdapter(),
                voice_name=voice_name,
                voice_rate=voice_rate,
                gap_seconds=gap_seconds,
            )
            manager.project.voice_name = voice_name
            manager.project.voice_rate = voice_rate
            manager.save_audio_stage(storyboard, timeline)
        except Exception as exc:  # noqa: BLE001
            raise AutoPipelineError("ses", f"{type(exc).__name__}: {exc}") from exc
        result.warnings.extend(timeline.warnings)
        report("ses", f"{timeline.total_duration:.1f} sn")
    else:
        skip("ses", "seslendirme kayıtlı")

    if halt("ses"):
        return result

    # ------------------------------------------------------------ 8. video
    report("video")
    try:
        scene_files = render_storyboard_scenes(
            files["original"], storyboard.scenes, manager.root / "scenes", fps=fps
        )
        combined = concatenate_scene_videos(
            scene_files, manager.root / "output" / "combined.mp4"
        )
        subtitles = manager.root / "subtitles" / "subtitles.srt"
        final = compose_final_video(
            combined,
            narration,
            subtitles if burn_subtitles else None,
            manager.root / "output" / "final.mp4",
        )
        manager.save_render_stage(scene_files, combined, final, result.warnings)
    except Exception as exc:  # noqa: BLE001
        raise AutoPipelineError("video", f"{type(exc).__name__}: {exc}") from exc

    result.combined_video = combined
    result.final_video = final
    report("video", f"{final.name} hazır")
    return result
