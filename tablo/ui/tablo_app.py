"""Tablo Modu — Streamlit arayüzü (Aşama 1).

Bu uygulama MoneyPrinterTurbo'nun WebUI'sinden BAĞIMSIZ, ayrı bir portta
çalışır. MPT'nin hiçbir dosyası değiştirilmez.

Çalıştırma:  tablo_studio/run_webui.cmd
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# DİKKAT: Bu dosyanın adı `app.py` OLAMAZ. Streamlit giriş betiğinin klasörünü
# sys.path başına ekler; `app.py` adı MoneyPrinterTurbo'nun `app` PAKETİNİ
# gölgeleyip "No module named 'app.models'" hatasına yol açar.
#
# Uygulama doğrudan `streamlit run` ile çalıştırıldığında paket kökü
# import yolunda olmayabilir.
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st  # noqa: E402

from tablo.config import load_config  # noqa: E402
from tablo.llm.mpt_llm_adapter import get_adapter  # noqa: E402
from tablo.models import slugify  # noqa: E402
from tablo.mpt_bridge import mpt_status  # noqa: E402
from tablo.project_manager import TabloProjectManager  # noqa: E402
from tablo.research.artwork_search import PROVIDER_REGISTRY, search_candidates  # noqa: E402
from tablo.research.research_service import ResearchService  # noqa: E402
from tablo.script.storyboard_generator import StoryboardGenerator  # noqa: E402
from tablo.script.validators import estimate_duration  # noqa: E402
from tablo.ui import state as ui_state  # noqa: E402
from tablo.artwork_downloader import ensure_artwork_files, image_size  # noqa: E402
from tablo.auto_pipeline import AutoPipelineError, run_auto_pipeline  # noqa: E402
from tablo.audio.mpt_voice_adapter import MPTVoiceAdapter  # noqa: E402
from tablo.audio.timeline_builder import synthesize_storyboard_audio  # noqa: E402
from tablo.render.scene_renderer import render_storyboard_scenes  # noqa: E402
from tablo.render.video_composer import compose_final_video, concatenate_scene_videos  # noqa: E402
from tablo.vision.preview import (  # noqa: E402
    render_region_map,
    render_scene_previews,
)
from tablo.vision.region_detector import RegionDetector  # noqa: E402
from tablo.vision.scene_matcher import (  # noqa: E402
    match_scenes,
    set_scene_motion,
    set_scene_region,
)
from tablo.ui.components import (  # noqa: E402
    render_candidate_card,
    render_pipeline_progress,
    render_region_list,
    render_research_result,
    render_scene_framing,
    render_search_stats,
    render_source_pack,
    render_storyboard,
)

st.set_page_config(page_title="Tablo Modu", page_icon="🖼️", layout="wide")

PROVIDER_LABELS = {
    "met": "The Metropolitan Museum of Art",
    "artic": "Art Institute of Chicago",
}

# Senaryo dili -> seslendirme yerel ayarı.
LANGUAGE_LOCALES = {
    "tr": "tr-TR",
    "en": "en-US",
    "de": "de-DE",
    "fr": "fr-FR",
    "es": "es-ES",
}


def _select_artwork(source_id: str) -> None:
    """Aday seçimi — lisans doğrulanmamışsa reddedilir."""
    manager = ui_state.get_manager()
    result = ui_state.get_candidates()
    if manager is None or result is None:
        st.session_state["tablo_last_error"] = "Önce aday araması yapmalısınız."
        return
    match = next((c for c in result.candidates if c.source_id == source_id), None)
    if match is None:
        st.session_state["tablo_last_error"] = f"Aday bulunamadı: {source_id}"
        return
    try:
        manager.select_artwork(match)
        st.session_state["tablo_last_error"] = ""
    except ValueError as exc:
        st.session_state["tablo_last_error"] = str(exc)


def _run_search(subject: str, providers: list[str], duration: int) -> None:
    """Arama yapar ve sonucu DİSKE yazar (yeniden çalıştırmada kaybolmasın)."""
    if not providers:
        st.session_state["tablo_last_error"] = "En az bir müze kaynağı seçmelisiniz."
        return

    project_name = subject.strip() or "otomatik-konu"
    manager = TabloProjectManager.create(
        name=project_name,
        subject=subject.strip(),
        target_duration_seconds=duration,
        auto_topic=not subject.strip(),
    )

    result = search_candidates(subject, providers=providers)
    manager.project.subject = result.query
    manager.project.auto_topic = result.auto_topic
    manager.save_candidates(result)

    ui_state.set_manager(manager)
    st.query_params["proje"] = manager.project.slug
    st.session_state["tablo_last_error"] = ""


def _run_auto_pipeline(subject: str, providers: list[str], duration: int) -> None:
    """⚡ düğmesi: konudan final.mp4'e kadar her adımı sırayla çalıştırır.

    Mevcut bir proje açıksa onun üstünde devam eder — böylece yarıda kalan bir
    üretimde arama/araştırma/senaryo (ve LLM maliyeti) tekrarlanmaz.
    """
    if not providers:
        st.session_state["tablo_last_error"] = "En az bir müze kaynağı seçmelisiniz."
        return

    manager = ui_state.get_manager()
    with st.status("Tam otomatik üretim çalışıyor...", expanded=True) as status:
        def report(label: str, detail: str) -> None:
            st.write(f"**{label}**" + (f" — {detail}" if detail else "..."))

        try:
            result = run_auto_pipeline(
                subject,
                providers=providers,
                duration=duration,
                manager=manager,
                on_progress=report,
            )
        except AutoPipelineError as exc:
            status.update(label=f"Üretim durdu: {exc}", state="error")
            st.session_state["tablo_last_error"] = (
                f"{exc} — düzeltip tekrar denerseniz tamamlanan adımlar korunur."
            )
            return
        except Exception as exc:  # noqa: BLE001 - UI çökmemeli
            status.update(label="Üretim başarısız", state="error")
            st.session_state["tablo_last_error"] = f"{type(exc).__name__}: {exc}"
            return

        status.update(label="Video hazır 🎬", state="complete")

    ui_state.set_manager(result.manager)
    st.query_params["proje"] = result.manager.project.slug
    st.session_state["tablo_framing_warnings"] = result.warnings
    st.session_state["tablo_last_error"] = ""


def _sync_project_from_url() -> None:
    """?proje=<slug> ile doğrudan bir projeye dönülebilsin.

    Streamlit yeniden başlasa bile açık proje URL'de kalır; sekmeyi
    yer imine ekleyip kaldığınız yerden devam edebilirsiniz.
    """
    requested = st.query_params.get("proje", "")
    current = st.session_state.get("tablo_project_slug", "")
    if requested and requested != current:
        st.session_state["tablo_project_slug"] = requested
    elif current and not requested:
        st.query_params["proje"] = current


def main() -> None:
    ui_state.init_state()
    _sync_project_from_url()
    cfg = load_config()

    st.title("🖼️ Tablo Modu")
    st.caption(
        "Müze tablolarından otomatik anlatım videosu — MoneyPrinterTurbo eklentisi. "
        "Tablo bulma, araştırma, senaryo, kadraj, seslendirme ve final video."
    )

    # ---------------------------------------------------------------- kenar çubuğu
    with st.sidebar:
        st.header("Durum")

        status = mpt_status()
        if status["importable"]:
            st.success("MoneyPrinterTurbo bağlı", icon="🔗")
            st.caption(status["root"])
        elif status["found"]:
            st.warning("MPT bulundu ama import edilemedi", icon="⚠️")
            st.caption(status["error"])
        else:
            st.error("MoneyPrinterTurbo bulunamadı", icon="❌")
            st.caption(status["error"])
        st.caption("LLM, seslendirme ve altyazı bu bağlantı üzerinden kullanılıyor.")

        st.divider()
        st.header("Akış")
        manager = ui_state.get_manager()
        render_pipeline_progress(
            manager.project.stage if manager else "created",
            manager.project.completed_stages if manager else None,
        )

        st.divider()
        st.header("Projeler")
        projects = TabloProjectManager.list_projects()
        if projects:
            options = {f"{p['name']} — {p['stage']}": p["slug"] for p in projects}
            picked = st.selectbox(
                "Kayıtlı projeyi aç",
                options=["—"] + list(options.keys()),
                key="tablo_project_picker",
            )
            if picked != "—" and options[picked] != st.session_state.get("tablo_project_slug"):
                st.session_state["tablo_project_slug"] = options[picked]
                st.query_params["proje"] = options[picked]
                st.rerun()
        else:
            st.caption("Henüz proje yok.")

    if st.session_state.get("tablo_last_error"):
        st.error(st.session_state["tablo_last_error"])

    # ------------------------------------------------------ 1-3. adım: arama
    st.subheader("1-3. Konu, kaynaklar ve aday arama")

    with st.form("tablo_search_form"):
        col1, col2 = st.columns([3, 1])
        with col1:
            subject = st.text_input(
                "Konu (boş bırakırsanız sistem anlatılmaya değer bir tablo seçer)",
                value=st.session_state.get("tablo_subject", ""),
                placeholder="örn. gladiator arena, shipwreck, peasant wedding",
            )
        with col2:
            duration = st.selectbox(
                "Video süresi (sn)",
                options=[45, 60, 90],
                index=[45, 60, 90].index(st.session_state.get("tablo_duration", 60)),
            )

        providers = st.multiselect(
            "Tablo kaynakları",
            options=list(PROVIDER_REGISTRY.keys()),
            default=st.session_state.get("tablo_providers", cfg.search.providers),
            format_func=lambda p: PROVIDER_LABELS.get(p, p),
        )
        st.caption(
            f"Yalnızca kamu malı, en az {cfg.search.min_width}×{cfg.search.min_height} "
            f"({cfg.search.min_megapixels} MP) ve 9:16 kırpmaya uygun tablolar kabul edilir. "
            "**⚡ Tam otomatik üret** aramadan final videoya kadar her adımı kendi çalıştırır "
            "(~8-12 dk); açık bir proje varsa onun kaldığı yerden devam eder."
        )

        col_a, col_b = st.columns(2)
        with col_a:
            submitted = st.form_submit_button("🔍 Tablo adaylarını bul", type="primary")
        with col_b:
            auto_submitted = st.form_submit_button("⚡ Tam otomatik üret")

    if auto_submitted:
        st.session_state["tablo_subject"] = subject
        st.session_state["tablo_duration"] = duration
        st.session_state["tablo_providers"] = providers
        _run_auto_pipeline(subject, providers, duration)
        st.rerun()

    if submitted:
        st.session_state["tablo_subject"] = subject
        st.session_state["tablo_duration"] = duration
        st.session_state["tablo_providers"] = providers
        with st.spinner("Müze koleksiyonları taranıyor, lisanslar doğrulanıyor..."):
            try:
                _run_search(subject, providers, duration)
            except Exception as exc:  # noqa: BLE001 - UI çökmemeli
                st.session_state["tablo_last_error"] = f"Arama başarısız: {type(exc).__name__}: {exc}"
        st.rerun()

    # ------------------------------------------------- 4. adım: aday listesi
    result = ui_state.get_candidates()
    manager = ui_state.get_manager()

    if result is None:
        # Eser zaten seçilmişse aday listesi olmadan da devam edilebilmeli:
        # aksi hâlde tamamlanmış bir proje arayüzde "henüz arama yapılmadı"
        # diyerek açılmıyor, kaldığı yerden devam edilemiyordu.
        if manager and manager.project.selected_artwork:
            st.info(
                f"Kayıtlı proje açıldı: **{manager.project.selected_artwork.title}** "
                f"(aday listesi bu projede saklanmamış).",
                icon="📂",
            )
            _render_research_section(manager)
        else:
            st.info("Henüz arama yapılmadı. Yukarıdan bir konu girip aramayı başlatın.")
        return

    st.divider()
    st.subheader("4. Tabloyu seç")

    if result.auto_topic:
        st.info(f"Konu otomatik seçildi: **{result.query}**", icon="🎲")
    else:
        st.caption(f"Arama: **{result.query}**")

    for error in result.errors:
        st.warning(error, icon="⚠️")

    render_search_stats(result)

    top = result.top(cfg.search.display_count)
    if not top:
        st.error(
            "Ölçütleri karşılayan kamu malı tablo bulunamadı. "
            "Farklı bir konu deneyin veya başka bir kaynak ekleyin."
        )
        return

    selected_id = (
        manager.project.selected_artwork.source_id
        if manager and manager.project.selected_artwork
        else ""
    )

    if selected_id:
        st.success(
            f"Seçili tablo: **{manager.project.selected_artwork.title}** "
            f"(`{selected_id}`) — lisans ve kaynak bilgisi `artwork/license.json` içine kaydedildi.",
            icon="✅",
        )

    auto_col, _ = st.columns([1, 3])
    with auto_col:
        if st.button("⭐ En iyi eseri otomatik seç", width="stretch"):
            _select_artwork(top[0].source_id)
            st.rerun()

    st.caption(f"En yüksek puanlı {len(top)} aday:")
    for index, candidate in enumerate(top, start=1):
        render_candidate_card(
            candidate,
            index,
            on_select=lambda sid: (_select_artwork(sid)),
            selected=candidate.source_id == selected_id,
        )

    if not selected_id:
        return

    _render_research_section(manager)


def _render_research_section(manager: TabloProjectManager) -> None:
    """5. ve 7. adım: araştırma ve storyboard (Aşama 2)."""
    candidate = manager.project.selected_artwork

    st.divider()
    st.subheader("5. Araştırma")

    llm = get_adapter().status()
    if llm["ready"]:
        model_label = f"({llm["model"]})" if llm["model"] else ""
        st.caption(f"LLM: **{llm["provider"]}** {model_label}")
    else:
        st.error(llm["error"], icon="🤖")
        st.caption(
            "Araştırma ve senaryo için MoneyPrinterTurbo'da bir LLM sağlayıcısı "
            "ayarlanmış olmalı. Yeni bir servis eklemenize gerek yok."
        )
        return

    pack = manager.load_sources()
    research = manager.load_research()

    col1, col2 = st.columns([1, 3])
    with col1:
        rerun_label = "🔄 Araştırmayı yenile" if research else "🔬 Araştırmayı oluştur"
        if st.button(rerun_label, type="primary" if not research else "secondary"):
            with st.spinner("Kaynaklar toplanıyor ve doğrulanıyor..."):
                try:
                    service = ResearchService()
                    pack, research = service.research(candidate)
                    manager.save_research(pack, research)
                    st.session_state["tablo_last_error"] = ""
                except Exception as exc:  # noqa: BLE001 - UI çökmemeli
                    st.session_state["tablo_last_error"] = (
                        f"Araştırma başarısız: {type(exc).__name__}: {exc}"
                    )
            st.rerun()

    if pack is None or research is None:
        # Araştırma dosyaları eksikse bile diskteki senaryo akışı taşımalı;
        # aksi hâlde bitmiş bir proje yeniden render edilemez hâle geliyordu.
        saved = manager.load_storyboard()
        if saved is None:
            st.info("Araştırma henüz yapılmadı.")
            return
        st.info(
            "Araştırma dosyaları bu projede yok; kayıtlı senaryoyla devam ediliyor.",
            icon="📄",
        )
        st.divider()
        st.subheader("7. Senaryo ve storyboard")
        render_storyboard(saved, estimate_duration)
        _render_framing_section(manager, saved)
        return

    with st.expander(f"Toplanan {len(pack.sources)} kaynak", expanded=False):
        render_source_pack(pack)

    render_research_result(research)

    with st.expander("research_notes.md"):
        st.markdown(research.notes)

    # ------------------------------------------------- 7. adım: storyboard
    st.divider()
    st.subheader("7. Senaryo ve storyboard")

    storyboard = manager.load_storyboard()

    col1, col2 = st.columns([1, 3])
    with col1:
        label = "🔄 Senaryoyu yenile" if storyboard else "✍️ Senaryoyu oluştur"
        if st.button(label, type="primary" if not storyboard else "secondary"):
            with st.spinner("Senaryo yazılıyor ve doğrulanıyor..."):
                try:
                    generator = StoryboardGenerator()
                    storyboard, warnings = generator.generate(
                        candidate,
                        research.facts,
                        pack,
                        manager.project.target_duration_seconds,
                    )
                    manager.save_storyboard(storyboard)
                    st.session_state["tablo_storyboard_warnings"] = warnings
                    st.session_state["tablo_last_error"] = ""
                except Exception as exc:  # noqa: BLE001 - UI çökmemeli
                    st.session_state["tablo_last_error"] = (
                        f"Senaryo üretilemedi: {type(exc).__name__}: {exc}"
                    )
            st.rerun()
    with col2:
        st.caption(
            f"Hedef süre: {manager.project.target_duration_seconds} sn · "
            f"{len(research.facts)} doğrulanmış bilgi kullanılacak"
        )

    if storyboard is None:
        st.info("Senaryo henüz oluşturulmadı.")
        return

    for warning in st.session_state.get("tablo_storyboard_warnings", []):
        st.warning(warning, icon="⚠️")

    render_storyboard(storyboard, estimate_duration)

    _render_framing_section(manager, storyboard)


def _render_framing_section(manager: TabloProjectManager, storyboard) -> None:
    """6. ve 8. adım: görsel bölgeler ve sahne kadrajları (Aşama 3)."""
    candidate = manager.project.selected_artwork

    st.divider()
    st.subheader("6. Görsel bölgeler")

    detector = RegionDetector()
    vision = detector.status()
    if vision["available"]:
        st.caption(f"Görme modeli: **{vision['model']}** — {vision['message']}")
    else:
        st.warning(vision["message"], icon="🤖")
        st.caption(
            "Kurulum olmadan da devam edebilirsiniz: bölgeler kompozisyon "
            "tahminine göre üretilir, kadrajları aşağıdan elle düzeltirsiniz."
        )

    region_set = manager.load_regions()

    col1, col2 = st.columns([1, 3])
    with col1:
        label = "🔄 Bölgeleri yenile" if region_set else "🔍 Bölgeleri bul"
        if st.button(label, type="primary" if not region_set else "secondary"):
            with st.spinner("Tablo indiriliyor ve inceleniyor... (ilk çalıştırma uzun sürebilir)"):
                try:
                    files = ensure_artwork_files(candidate, manager.artwork_dir)
                    width, height = image_size(files["original"])
                    region_set = detector.detect(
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
                    st.session_state["tablo_last_error"] = ""
                except Exception as exc:  # noqa: BLE001 - UI çökmemeli
                    st.session_state["tablo_last_error"] = (
                        f"Bölge tespiti başarısız: {type(exc).__name__}: {exc}"
                    )
            st.rerun()

    if region_set is None:
        # Render için gereken şey bölge listesi değil, sahnelerin kadrajıdır.
        # Kadrajlar kayıtlıysa bölge dosyası olmadan da akış sürmeli.
        if all(s.camera.start_crop and s.camera.end_crop for s in storyboard.scenes):
            st.info(
                "Bölge dosyası bu projede yok; sahne kadrajları kayıtlı olduğu için "
                "akışa devam ediliyor.",
                icon="🖼️",
            )
            _render_audio_section(manager, storyboard)
        else:
            st.info("Bölgeler henüz bulunmadı.")
        return

    render_region_list(region_set, manager.previews_dir / "region_map.jpg")

    # ------------------------------------------- 8. adım: sahne kadrajları
    st.divider()
    st.subheader("8. Sahne ve kadrajlar")

    needs_matching = any(s.region_id is None for s in storyboard.scenes)

    col1, col2 = st.columns([1, 3])
    with col1:
        label = "🎯 Sahneleri eşleştir" if needs_matching else "🔄 Eşleştirmeyi yenile"
        if st.button(label, type="primary" if needs_matching else "secondary"):
            with st.spinner("Sahneler bölgelerle eşleştiriliyor (LLM)..."):
                try:
                    warnings = match_scenes(storyboard, region_set)
                    # Türkçe etiketler eşleştirme sırasında üretilir; kalıcı olsun.
                    manager.save_regions(region_set)
                    manager.save_storyboard(storyboard)
                    _refresh_previews(manager, storyboard, region_set)
                    st.session_state["tablo_framing_warnings"] = warnings
                    st.session_state["tablo_last_error"] = ""
                except Exception as exc:  # noqa: BLE001
                    st.session_state["tablo_last_error"] = (
                        f"Eşleştirme başarısız: {type(exc).__name__}: {exc}"
                    )
            st.rerun()
    with col2:
        matched = sum(1 for s in storyboard.scenes if s.region_id)
        st.caption(f"{matched}/{len(storyboard.scenes)} sahne bir bölgeyle eşleşti")

    if needs_matching:
        st.info("Sahneler henüz bölgelerle eşleştirilmedi.")
        return

    for warning in st.session_state.get("tablo_framing_warnings", []):
        st.caption(f"⚠️ {warning}")

    previews = _load_preview_paths(manager, storyboard)

    def on_region_change(scene_id: str, region_id: str) -> None:
        set_scene_region(storyboard, scene_id, region_set, region_id)
        manager.save_storyboard(storyboard)
        _refresh_previews(manager, storyboard, region_set)

    def on_motion_change(scene_id: str, motion: str) -> None:
        set_scene_motion(storyboard, scene_id, region_set, motion)
        manager.save_storyboard(storyboard)
        _refresh_previews(manager, storyboard, region_set)

    for scene in sorted(storyboard.scenes, key=lambda s: s.order):
        render_scene_framing(
            scene,
            region_set,
            previews,
            on_region_change=on_region_change,
            on_motion_change=on_motion_change,
        )

    _render_audio_section(manager, storyboard)


def _render_audio_section(manager: TabloProjectManager, storyboard) -> None:
    """9. ve 10. adım: MPT sesi seçimi, sahne sahne TTS, timeline ve SRT."""
    st.divider()
    st.subheader("9. MoneyPrinterTurbo sesi")

    adapter = MPTVoiceAdapter()
    status = adapter.status()
    if not status["ready"]:
        st.error(status["error"] or "MoneyPrinterTurbo voice servisi hazır değil.", icon="🔊")
        return

    # Ses, ANLATIM DİLİNE göre süzülür. Aksi hâlde İngilizce senaryolu bir proje
    # Türkçe sesle okunuyordu (tr-TR-AhmetNeural İngilizce metin okuyordu).
    cfg = load_config()
    locale = LANGUAGE_LOCALES.get((storyboard.language or "tr").lower(), "tr-TR")
    st.caption(
        f"Anlatım dili: **{storyboard.language or 'tr'}** → `{locale}` sesleri. "
        "Listenin başındaki **Multilingual** sesler her dili okuyabilir ve tonlamaları "
        "tek dilli seslere göre daha doğaldır."
    )
    show_all = st.checkbox("Tüm dillerdeki sesleri listele", value=False)

    default_voice = manager.project.voice_name or cfg.voice.default_voice
    # Elle yazılan voice adı MPT'de yoksa TTS sessizce boş dosya üretiyor;
    # bu yüzden MPT'nin kendi listesinden seçtiriyoruz.
    voices = adapter.available_voices(() if show_all else (locale,))
    if voices:
        if default_voice and default_voice not in voices:
            voices = [default_voice] + voices
        voice_name = st.selectbox(
            "Seslendirme (MoneyPrinterTurbo ses listesi)",
            voices,
            index=voices.index(default_voice) if default_voice in voices else 0,
        )
    else:
        voice_name = st.text_input("Voice adı", value=default_voice)

    if st.button("🔊 Sesi dinle", help="Seçili sesle kısa bir örnek üretir"):
        with st.spinner("Örnek üretiliyor..."):
            try:
                sample = _voice_sample(adapter, voice_name, storyboard)
                st.audio(str(sample))
            except Exception as exc:  # noqa: BLE001 - UI çökmemeli
                st.error(f"Örnek üretilemedi: {type(exc).__name__}: {exc}")

    voice_rate = st.slider(
        "Ses hızı",
        min_value=0.5,
        max_value=2.0,
        value=float(manager.project.voice_rate or cfg.voice.default_rate),
        step=0.05,
    )
    gap_ms = st.slider(
        "Sahneler arası boşluk (ms)",
        min_value=0,
        max_value=500,
        value=int(cfg.voice.gap_seconds * 1000),
        step=25,
    )

    timeline = manager.load_timeline()
    if timeline:
        st.success(
            f"Seslendirme hazır: {timeline.get('total_duration', 0):.2f} sn · "
            f"{len(timeline.get('scenes', []))} sahne",
            icon="✅",
        )
        for warning in timeline.get("warnings", []):
            st.warning(warning, icon="⚠️")
        narration = manager.root / "audio" / "narration.mp3"
        if narration.exists():
            st.audio(str(narration))

    st.subheader("10. Seslendirmeyi oluştur")
    if st.button("🔊 Sahne sahne TTS üret", type="primary"):
        with st.spinner("MoneyPrinterTurbo TTS ile sahneler seslendiriliyor..."):
            try:
                manager.project.voice_name = voice_name
                manager.project.voice_rate = voice_rate
                result = synthesize_storyboard_audio(
                    storyboard,
                    manager.root / "audio",
                    adapter=adapter,
                    voice_name=voice_name,
                    voice_rate=voice_rate,
                    gap_seconds=gap_ms / 1000.0,
                    concatenate=True,
                )
                manager.save_audio_stage(storyboard, result)
                st.session_state["tablo_last_error"] = ""
            except Exception as exc:  # noqa: BLE001 - UI çökmemeli
                st.session_state["tablo_last_error"] = (
                    f"Seslendirme başarısız: {type(exc).__name__}: {exc}"
                )
        st.rerun()

    if manager.load_timeline():
        _render_video_section(manager, storyboard)
    else:
        st.info(
            "Aşama 4 burada biter. Sonraki aşama için önce seslendirmeyi üretin.",
            icon="🚧",
        )


def _render_video_section(manager: TabloProjectManager, storyboard) -> None:
    """11. ve 12. adım: sahne MP4'leri ve birleşik tablo videosu."""
    st.divider()
    st.subheader("11. Önizleme / sahne videoları")

    manifest = manager.load_render_manifest()
    if manifest:
        st.success(
            f"Sahne render hazır: {len(manifest.get('scene_files', []))} sahne · "
            f"{manifest.get('combined_video', '')}",
            icon="✅",
        )

    # Render MUTLAKA orijinal çözünürlükten yapılmalı: 900 px'lik preview.jpg
    # 1080x1920'ye büyütülünce görüntü bulanıklaşıyor. Dosya yoksa indirilir.
    artwork_file = manager.artwork_dir / "original.jpg"
    if not artwork_file.exists():
        try:
            artwork_file = ensure_artwork_files(
                manager.project.selected_artwork, manager.artwork_dir
            )["original"]
        except Exception as exc:  # noqa: BLE001 - UI çökmemeli
            st.warning(f"Tablo görseli hazırlanamadı: {exc}", icon="🖼️")
            return

    fps = st.selectbox("Render FPS", [24, 30], index=1)
    burn_subtitles = st.checkbox("Altyazıyı videoya göm", value=True)
    if st.button("🎬 Sahne videolarını üret ve birleştir", type="primary"):
        with st.spinner("Tek tablo üzerinde kamera hareketleri render ediliyor..."):
            try:
                narration = manager.root / "audio" / "narration.mp3"
                if not narration.exists():
                    raise FileNotFoundError(
                        "narration.mp3 yok — önce 10. adımda seslendirmeyi üretin."
                    )
                subtitles = manager.root / "subtitles" / "subtitles.srt"
                scene_files = render_storyboard_scenes(
                    artwork_file,
                    storyboard.scenes,
                    manager.root / "scenes",
                    fps=int(fps),
                )
                combined = concatenate_scene_videos(scene_files, manager.root / "output" / "combined.mp4")
                final = compose_final_video(
                    combined,
                    narration,
                    subtitles if burn_subtitles else None,
                    manager.root / "output" / "final.mp4",
                )
                manager.save_render_stage(scene_files, combined, final)
                st.session_state["tablo_last_error"] = ""
            except Exception as exc:  # noqa: BLE001
                st.session_state["tablo_last_error"] = (
                    f"Video render başarısız: {type(exc).__name__}: {exc}"
                )
        st.rerun()

    # ------------------------------------------------------- 12. adım: sonuç
    st.divider()
    st.subheader("12. Final video")

    final_path = ""
    if manifest:
        final_path = manifest.get("final_video", "")
    if not final_path:
        st.info("Final video henüz üretilmedi.", icon="🚧")
        return

    final_file = Path(final_path)
    if not final_file.exists():
        st.warning(f"Manifestteki final video diskte yok: {final_file}", icon="⚠️")
        return

    st.video(str(final_file))
    size_mb = final_file.stat().st_size / 1_048_576
    st.caption(f"{final_file} · {size_mb:.1f} MB")
    st.download_button(
        "⬇️ Videoyu indir",
        data=final_file.read_bytes(),
        file_name=f"{manager.project.slug}.mp4",
        mime="video/mp4",
    )


def _voice_sample(adapter, voice_name: str, storyboard) -> Path:
    """Seçili sesi denemek için kısa örnek. Senaryonun ilk cümlesi kullanılır."""
    first = min(storyboard.scenes, key=lambda s: s.order)
    text = first.narration[:180]
    sample_dir = Path(tempfile.gettempdir()) / "tablo_ses_ornekleri"
    sample_dir.mkdir(parents=True, exist_ok=True)
    output = sample_dir / f"{slugify(voice_name)}.mp3"
    adapter.synthesize(text, voice_name=voice_name, voice_rate=1.0, output_file=output)
    return output


def _refresh_previews(manager: TabloProjectManager, storyboard, region_set) -> None:
    """Kadraj değişince önizlemeler bayatlar; yeniden kesilir."""
    preview_image = manager.artwork_dir / "preview.jpg"
    if not preview_image.exists():
        return
    render_scene_previews(preview_image, storyboard, region_set, manager.previews_dir)


def _load_preview_paths(manager: TabloProjectManager, storyboard) -> dict:
    """Diskteki önizleme dosyalarını sahne kimliğine göre toplar."""
    previews: dict = {}
    for scene in storyboard.scenes:
        start = manager.previews_dir / f"{scene.scene_id}_start.jpg"
        end = manager.previews_dir / f"{scene.scene_id}_end.jpg"
        if start.exists() and end.exists():
            previews[scene.scene_id] = {"start": start, "end": end}
    return previews


main()
