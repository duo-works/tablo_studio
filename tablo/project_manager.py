"""Proje diski yönetimi.

Her pahalı adımın çıktısı diske yazılır; Streamlit yeniden çalıştığında veya
bir aşama hata verdiğinde önceki aşamalar KAYBOLMAZ (MD şartı).

Klasör düzeni (MD'deki şemaya birebir):
    storage/tablo_projects/<slug>/
        project.json
        artwork/  research/  storyboard/  audio/  subtitles/  scenes/  output/  logs/
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Optional

from tablo.config import load_config
from tablo.models import (
    ArtworkCandidate,
    CandidateSearchResult,
    TabloProject,
    slugify,
    utcnow_iso,
)
from tablo.audio.timeline_builder import Timeline
from tablo.research_models import ResearchResult, SourcePack, Storyboard
from tablo.vision_models import RegionSet

SUBDIRS = (
    "artwork",
    "research",
    "storyboard",
    "audio",
    "subtitles",
    "scenes",
    "output",
    "logs",
)


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Yarım yazılmış JSON bırakmamak için önce .tmp'ye yazıp taşır."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


class TabloProjectManager:
    """Tek bir projenin diskteki temsilini yönetir."""

    def __init__(self, project: TabloProject, root: Path):
        self.project = project
        self.root = root

    # ------------------------------------------------------------ oluşturma

    @classmethod
    def create(
        cls,
        name: str,
        subject: str = "",
        target_duration_seconds: int = 60,
        auto_topic: bool = False,
        overwrite: bool = False,
    ) -> "TabloProjectManager":
        projects_dir = load_config().paths.projects_dir
        slug = slugify(name)
        root = projects_dir / slug

        if root.exists() and not overwrite:
            # Aynı isim varsa üzerine yazmak yerine sayı ekliyoruz.
            index = 2
            while (projects_dir / f"{slug}-{index}").exists():
                index += 1
            slug = f"{slug}-{index}"
            root = projects_dir / slug
        elif root.exists() and overwrite:
            shutil.rmtree(root)

        project = TabloProject(
            name=name,
            slug=slug,
            subject=subject,
            auto_topic=auto_topic,
            target_duration_seconds=target_duration_seconds,
        )
        manager = cls(project, root)
        manager.ensure_dirs()
        manager.save()
        return manager

    @classmethod
    def load(cls, slug: str) -> "TabloProjectManager":
        root = load_config().paths.projects_dir / slug
        project_file = root / "project.json"
        if not project_file.exists():
            raise FileNotFoundError(f"Proje bulunamadı: {slug}")
        with project_file.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(TabloProject.model_validate(data), root)

    @classmethod
    def list_projects(cls) -> list[dict[str, Any]]:
        """Var olan projelerin özeti (UI'da 'devam et' listesi için)."""
        projects_dir = load_config().paths.projects_dir
        items: list[dict[str, Any]] = []
        if not projects_dir.exists():
            return items
        for child in sorted(projects_dir.iterdir()):
            project_file = child / "project.json"
            if not project_file.is_file():
                continue
            try:
                with project_file.open("r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                continue
            items.append(
                {
                    "slug": data.get("slug", child.name),
                    "name": data.get("name", child.name),
                    "stage": data.get("stage", "created"),
                    "subject": data.get("subject", ""),
                    "updated_at": data.get("updated_at", ""),
                }
            )
        items.sort(key=lambda i: i.get("updated_at", ""), reverse=True)
        return items

    # ------------------------------------------------------------- yollar

    def ensure_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in SUBDIRS:
            (self.root / sub).mkdir(exist_ok=True)

    @property
    def project_file(self) -> Path:
        return self.root / "project.json"

    @property
    def candidates_file(self) -> Path:
        return self.root / "research" / "candidates.json"

    @property
    def license_file(self) -> Path:
        return self.root / "artwork" / "license.json"

    @property
    def sources_file(self) -> Path:
        return self.root / "research" / "sources.json"

    @property
    def facts_file(self) -> Path:
        return self.root / "research" / "facts.json"

    @property
    def notes_file(self) -> Path:
        return self.root / "research" / "research_notes.md"

    @property
    def storyboard_file(self) -> Path:
        return self.root / "storyboard" / "storyboard.json"

    @property
    def script_file(self) -> Path:
        return self.root / "storyboard" / "script.txt"

    @property
    def regions_file(self) -> Path:
        return self.root / "storyboard" / "regions.json"

    @property
    def timeline_file(self) -> Path:
        return self.root / "audio" / "timeline.json"

    @property
    def render_manifest_file(self) -> Path:
        return self.root / "output" / "render_manifest.json"

    @property
    def artwork_dir(self) -> Path:
        return self.root / "artwork"

    @property
    def previews_dir(self) -> Path:
        return self.root / "artwork" / "previews"

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    # -------------------------------------------------------------- kayıt

    def save(self) -> None:
        self.project.updated_at = utcnow_iso()
        _atomic_write_json(self.project_file, self.project.model_dump(mode="json"))

    def save_candidates(self, result: CandidateSearchResult) -> Path:
        """candidates.json — puanlama sonuçları dahil tüm arama çıktısı."""
        self.ensure_dirs()
        _atomic_write_json(self.candidates_file, result.model_dump(mode="json"))
        self.project.mark_stage("candidates_found")
        self.save()
        return self.candidates_file

    def load_candidates(self) -> Optional[CandidateSearchResult]:
        if not self.candidates_file.exists():
            return None
        try:
            with self.candidates_file.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return None
        return CandidateSearchResult.model_validate(data)

    # ---------------------------------------------------- araştırma (Aşama 2)

    def save_research(self, pack: SourcePack, result: ResearchResult) -> None:
        """sources.json + facts.json + research_notes.md üretir."""
        self.ensure_dirs()
        _atomic_write_json(self.sources_file, pack.model_dump(mode="json"))
        _atomic_write_json(self.facts_file, result.model_dump(mode="json", exclude={"notes"}))
        self.notes_file.write_text(result.notes, encoding="utf-8")
        self.project.mark_stage("research_done")
        self.save()

    def load_sources(self) -> Optional[SourcePack]:
        data = self._read_json(self.sources_file)
        return SourcePack.model_validate(data) if data else None

    def load_research(self) -> Optional[ResearchResult]:
        data = self._read_json(self.facts_file)
        if not data:
            return None
        result = ResearchResult.model_validate(data)
        if self.notes_file.exists():
            result.notes = self.notes_file.read_text(encoding="utf-8")
        return result

    def save_storyboard(self, storyboard: Storyboard) -> None:
        """storyboard.json + script.txt üretir."""
        self.ensure_dirs()
        _atomic_write_json(self.storyboard_file, storyboard.model_dump(mode="json"))
        self.script_file.write_text(storyboard.full_script, encoding="utf-8")
        self.project.mark_stage("storyboard_done")
        self.save()

    def load_storyboard(self) -> Optional[Storyboard]:
        data = self._read_json(self.storyboard_file)
        return Storyboard.model_validate(data) if data else None

    # ------------------------------------------------ görsel bölge (Aşama 3)

    def save_regions(self, region_set: RegionSet) -> None:
        self.ensure_dirs()
        _atomic_write_json(self.regions_file, region_set.model_dump(mode="json"))
        self.project.mark_stage("regions_done")
        self.save()

    def load_regions(self) -> Optional[RegionSet]:
        data = self._read_json(self.regions_file)
        return RegionSet.model_validate(data) if data else None

    # ----------------------------------------------------------- ses (Aşama 4)

    def save_audio_stage(self, storyboard: Storyboard, timeline: Timeline) -> None:
        """Aşama 4 çıktılarını kalıcılaştırır.

        - storyboard.json gerçek audio_duration/start_time/end_time alanlarıyla güncellenir
        - audio/timeline.json sahne ses dosyalarını ve toplam süreyi kaydeder
        - project.json audio_done aşamasına taşınır
        """
        self.ensure_dirs()
        self.save_storyboard(storyboard)
        _atomic_write_json(
            self.timeline_file,
            {
                "total_duration": timeline.total_duration,
                "narration_file": str(timeline.narration_file),
                "subtitle_file": str(timeline.subtitle_file) if timeline.subtitle_file else "",
                "scenes": [
                    {
                        "scene_id": item.scene_id,
                        "audio_file": str(item.audio_file),
                        "duration": item.duration,
                    }
                    for item in timeline.scenes
                ],
                "warnings": timeline.warnings,
                "saved_at": utcnow_iso(),
            },
        )
        self.project.mark_stage("audio_done")
        self.save()

    def load_timeline(self) -> Optional[dict[str, Any]]:
        return self._read_json(self.timeline_file)

    # -------------------------------------------------------- render (Aşama 5)

    def save_render_stage(
        self,
        scene_files: list[Path],
        combined_video: Path,
        final_video: Path | None = None,
        warnings: list[str] | None = None,
    ) -> None:
        """Aşama 5 çıktılarını manifest olarak kaydeder.

        Manifest yalnızca DİSKTE GERÇEKTEN VAR OLAN dosyaları "üretildi" diye
        yazar; aksi hâlde silinmiş/oluşmamış bir final videosu tamamlanmış gibi
        görünüyordu. Final video doğrulanabiliyorsa proje `completed` aşamasına
        geçer — bu aşama daha önce hiçbir yerde işaretlenmiyordu.
        """
        self.ensure_dirs()
        final_ok = bool(
            final_video and final_video.exists() and final_video.stat().st_size > 0
        )
        _atomic_write_json(
            self.render_manifest_file,
            {
                "scene_files": [str(path) for path in scene_files],
                "combined_video": str(combined_video),
                "final_video": str(final_video) if final_ok else "",
                "warnings": warnings or [],
                "saved_at": utcnow_iso(),
            },
        )
        self.project.mark_stage("completed" if final_ok else "scenes_rendered")
        self.save()

    def load_render_manifest(self) -> Optional[dict[str, Any]]:
        return self._read_json(self.render_manifest_file)

    def _read_json(self, path: Path) -> Optional[Any]:
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return None

    def select_artwork(self, candidate: ArtworkCandidate) -> None:
        """Seçilen eseri ve lisans kanıtını kalıcı hâle getirir.

        Lisans doğrulanmamış eser seçilemez — kabul kriteri 6.
        """
        if not candidate.license.is_verified:
            raise ValueError(
                f"Lisansı doğrulanmamış eser seçilemez: {candidate.source_id} "
                f"({candidate.license.evidence or 'kanıt yok'})"
            )
        self.project.selected_artwork = candidate
        self.project.mark_stage("artwork_selected")
        _atomic_write_json(
            self.license_file,
            {
                "source_id": candidate.source_id,
                "provider": candidate.provider,
                "title": candidate.title,
                "artist": candidate.artist,
                "museum": candidate.museum,
                "source_url": candidate.source_url,
                "image_url": candidate.image.url,
                "license": candidate.license.model_dump(mode="json"),
                "saved_at": utcnow_iso(),
            },
        )
        self.save()
