"""Aşama 6: tek tıkla üretim akışı.

Testler ağa/LLM'e/ffmpeg'e çıkmaz; her adım sahte fonksiyonlarla değiştirilir.
Denetlenen şey akışın kendisi: doğru sıra, devam edebilirlik ve hata raporu.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import tablo.auto_pipeline as auto
from tablo.audio.timeline_builder import SceneAudioResult, Timeline
from tablo.auto_pipeline import AutoPipelineError, run_auto_pipeline
from tablo.models import (
    ArtworkCandidate,
    CandidateSearchResult,
    ImageInfo,
    LicenseInfo,
)
from tablo.project_manager import TabloProjectManager
from tablo.research_models import (
    Camera,
    Crop,
    Fact,
    ResearchResult,
    Scene,
    SourcePack,
    Storyboard,
)
from tablo.vision_models import BBox, Region, RegionSet


def _candidate() -> ArtworkCandidate:
    return ArtworkCandidate(
        source_id="met:1",
        provider="met",
        object_id="1",
        title="Test Tablosu",
        artist="Bir Ressam",
        image=ImageInfo(url="https://example.test/a.jpg", width=3000, height=2000),
        license=LicenseInfo(
            is_public_domain=True, license_name="CC0", evidence="isPublicDomain"
        ),
        score=90.0,
    )


def _storyboard() -> Storyboard:
    return Storyboard(
        title="Test",
        artwork_id="met:1",
        scenes=[
            Scene(
                scene_id=f"scene_{i:03d}",
                order=i,
                narration=f"{i}. sahne anlatımı.",
                claim_type="visual_observation",
            )
            for i in (1, 2)
        ],
    )


def _region_set() -> RegionSet:
    return RegionSet(
        artwork_id="met:1",
        image_width=3000,
        image_height=2000,
        regions=[
            Region(id="region_01", label="left figure", bbox=BBox(x=0.1, y=0.1, width=0.3, height=0.4)),
            Region(id="region_02", label="right figure", bbox=BBox(x=0.5, y=0.2, width=0.3, height=0.4)),
        ],
    )


class Recorder:
    """Hangi adımın gerçekten çalıştığını sayar."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def note(self, name: str):
        def wrapped(*args, **kwargs):
            self.calls.append(name)
            return self.results[name](*args, **kwargs)

        return wrapped


@pytest.fixture
def stubbed(monkeypatch, tmp_path: Path):
    """Tüm pahalı adımları sahteleyip çağrıları kaydeder."""
    calls: list[str] = []
    candidate = _candidate()
    storyboard = _storyboard()
    regions = _region_set()

    def record(name, value=None):
        def wrapped(*args, **kwargs):
            calls.append(name)
            return value

        return wrapped

    monkeypatch.setattr(
        auto,
        "search_candidates",
        record(
            "arama",
            CandidateSearchResult(query="test", candidates=[candidate], providers_used=["met"]),
        ),
    )

    class FakeResearch:
        def research(self, cand):
            calls.append("arastirma")
            return (
                SourcePack(artwork_id="met:1"),
                ResearchResult(
                    artwork_id="met:1",
                    facts=[Fact(id="fact_001", claim_type="visual_observation", text="Bir şey.")],
                ),
            )

    class FakeGenerator:
        def generate(self, cand, facts, pack, duration):
            calls.append("senaryo")
            return storyboard, ["senaryo uyarısı"]

    class FakeDetector:
        def detect(self, *args, **kwargs):
            calls.append("bolgeler")
            return regions

    monkeypatch.setattr(auto, "ResearchService", FakeResearch)
    monkeypatch.setattr(auto, "StoryboardGenerator", FakeGenerator)
    monkeypatch.setattr(auto, "RegionDetector", FakeDetector)

    def fake_files(cand, artwork_dir, force=False):
        artwork_dir.mkdir(parents=True, exist_ok=True)
        paths = {}
        for key in ("original", "preview", "vision"):
            path = artwork_dir / f"{key}.jpg"
            path.write_bytes(b"jpg")
            paths[key] = path
        return paths

    monkeypatch.setattr(auto, "ensure_artwork_files", fake_files)
    monkeypatch.setattr(auto, "image_size", lambda path: (3000, 2000))
    monkeypatch.setattr(auto, "render_region_map", record("region_map"))
    monkeypatch.setattr(auto, "render_scene_previews", record("previews"))

    def fake_match(board, region_set, adapter=None):
        calls.append("eslestirme")
        for index, scene in enumerate(board.scenes):
            region = region_set.regions[index % len(region_set.regions)]
            scene.region_id = region.id
            scene.camera = Camera(
                motion="static",
                start_crop=Crop(x=0.1, y=0.0, width=0.3, height=0.9),
                end_crop=Crop(x=0.1, y=0.0, width=0.3, height=0.9),
            )
        return []

    monkeypatch.setattr(auto, "match_scenes", fake_match)

    def fake_audio(board, audio_dir, **kwargs):
        calls.append("ses")
        audio_dir.mkdir(parents=True, exist_ok=True)
        narration = audio_dir / "narration.mp3"
        narration.write_bytes(b"mp3")
        results = []
        for index, scene in enumerate(sorted(board.scenes, key=lambda s: s.order)):
            scene.audio_duration = 3.5
            scene.start_time = index * 3.65
            scene.end_time = scene.start_time + 3.5
            results.append(
                SceneAudioResult(scene.scene_id, audio_dir / f"{scene.scene_id}.mp3", 3.5)
            )
        return Timeline(scenes=results, narration_file=narration, total_duration=7.15)

    monkeypatch.setattr(auto, "synthesize_storyboard_audio", fake_audio)
    monkeypatch.setattr(auto, "MPTVoiceAdapter", lambda: object())

    def fake_render(artwork, scenes, scenes_dir, fps=30):
        calls.append("render")
        scenes_dir.mkdir(parents=True, exist_ok=True)
        files = []
        for scene in scenes:
            path = scenes_dir / f"{scene.scene_id}.mp4"
            path.write_bytes(b"mp4")
            files.append(path)
        return files

    def fake_concat(files, output, **kwargs):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"mp4")
        return output

    def fake_compose(video, audio, subs, output, **kwargs):
        calls.append("final")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"final")
        return output

    monkeypatch.setattr(auto, "render_storyboard_scenes", fake_render)
    monkeypatch.setattr(auto, "concatenate_scene_videos", fake_concat)
    monkeypatch.setattr(auto, "compose_final_video", fake_compose)

    return calls


def test_auto_pipeline_runs_every_step_and_produces_the_final_video(stubbed, tmp_path) -> None:
    result = run_auto_pipeline("gladiator", providers=["met"], duration=45)

    assert stubbed == [
        "arama",
        "arastirma",
        "senaryo",
        "bolgeler",
        "region_map",
        "eslestirme",
        "previews",
        "ses",
        "render",
        "final",
    ]
    assert result.final_video and result.final_video.exists()
    assert result.project.stage == "completed"
    assert result.project.selected_artwork.source_id == "met:1"
    assert "senaryo uyarısı" in result.warnings


def test_rerunning_skips_finished_steps(stubbed) -> None:
    """Yarıda kalan üretimde araştırma ve senaryo (yani LLM parası) tekrarlanmamalı."""
    first = run_auto_pipeline("gladiator", providers=["met"], duration=45)
    stubbed.clear()

    second = run_auto_pipeline(manager=first.manager, providers=["met"])

    assert "arastirma" not in stubbed
    assert "senaryo" not in stubbed
    assert "bolgeler" not in stubbed
    assert "ses" not in stubbed
    # Video her zaman yeniden üretilir; kadraj/ses değişmiş olabilir.
    assert stubbed == ["render", "final"]
    assert {"arama", "secim", "arastirma", "senaryo", "bolgeler", "ses"} <= set(second.skipped)


def test_no_museum_search_when_the_artwork_is_already_chosen(stubbed) -> None:
    """Eser seçiliyse devam koşusunda müze taraması yapılmamalı."""
    first = run_auto_pipeline("gladiator", providers=["met"], duration=45)
    # Adayları sil: yalnızca seçili eser kalsın (betikle kurulmuş projeler böyle).
    first.manager.candidates_file.unlink()
    stubbed.clear()

    result = run_auto_pipeline(manager=first.manager, providers=["met"])

    assert "arama" not in stubbed
    assert result.project.selected_artwork.source_id == "met:1"


def test_audio_is_regenerated_when_the_storyboard_changed(stubbed) -> None:
    """Senaryo yeniden üretilince eski ses dosyaları yerinde kalıyor.

    Yalnızca "narration.mp3 var mı" diye bakmak, videoya ESKİ anlatımı
    koyduruyordu.
    """
    first = run_auto_pipeline("gladiator", providers=["met"], duration=45)

    # Yeni senaryo: farklı sahne kimlikleri, süre alanları boş.
    board = _storyboard()
    board.scenes[0].scene_id = "scene_009"
    first.manager.save_storyboard(board)
    stubbed.clear()

    result = run_auto_pipeline(manager=first.manager, providers=["met"])

    assert "ses" in stubbed
    assert "ses" not in result.skipped


def test_audio_is_reused_when_the_storyboard_is_unchanged(stubbed) -> None:
    first = run_auto_pipeline("gladiator", providers=["met"], duration=45)
    stubbed.clear()

    result = run_auto_pipeline(manager=first.manager, providers=["met"])

    assert "ses" not in stubbed
    assert "ses" in result.skipped


def test_force_regenerates_everything(stubbed) -> None:
    first = run_auto_pipeline("gladiator", providers=["met"], duration=45)
    stubbed.clear()

    run_auto_pipeline("gladiator", manager=first.manager, providers=["met"], force=True)

    assert "arastirma" in stubbed
    assert "senaryo" in stubbed
    assert "bolgeler" in stubbed
    assert "ses" in stubbed


def test_failure_reports_which_step_broke(stubbed, monkeypatch) -> None:
    class BrokenResearch:
        def research(self, cand):
            raise RuntimeError("LLM cevabı bozuk")

    monkeypatch.setattr(auto, "ResearchService", BrokenResearch)

    with pytest.raises(AutoPipelineError) as exc:
        run_auto_pipeline("gladiator", providers=["met"], duration=45)

    assert exc.value.step == "arastirma"
    assert "LLM cevabı bozuk" in str(exc.value)


def test_progress_callback_reports_each_step(stubbed) -> None:
    seen: list[str] = []
    run_auto_pipeline(
        "gladiator", providers=["met"], duration=45, on_progress=lambda label, detail: seen.append(label)
    )

    assert "Tablo adayları aranıyor" in seen
    assert "Sahne sahne seslendiriliyor" in seen
    assert seen[-1] == "Sahneler render ediliyor ve birleştiriliyor"


def test_pipeline_stops_when_no_eligible_artwork(stubbed, monkeypatch) -> None:
    monkeypatch.setattr(
        auto, "search_candidates", lambda *a, **k: CandidateSearchResult(query="yok")
    )

    with pytest.raises(AutoPipelineError) as exc:
        run_auto_pipeline("olmayan konu", providers=["met"], duration=45)

    assert exc.value.step == "secim"
