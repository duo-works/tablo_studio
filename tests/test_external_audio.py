"""Dışarıda üretilmiş tek parça anlatımın sahnelere bölünmesi."""

from __future__ import annotations

from pathlib import Path

import pytest

from tablo.audio.external_audio import (
    AlignmentError,
    align_narration,
    apply_external_narration,
    detect_silences,
    estimate_boundaries,
    snap_to_silences,
)
from tablo.project_manager import TabloProjectManager
from tablo.research_models import Scene, Storyboard


def storyboard_with(narrations: list[str]) -> Storyboard:
    return Storyboard(
        title="Test Tablo",
        artwork_id="met:1",
        target_duration_seconds=45,
        scenes=[
            Scene(
                scene_id=f"scene_{index:03d}",
                order=index,
                narration=text,
                claim_type="visual_observation",
                region_id=f"region_{index:02d}",
            )
            for index, text in enumerate(narrations, 1)
        ],
    )


class FakeCompleted:
    def __init__(self, stderr: str = "", returncode: int = 0) -> None:
        self.stderr = stderr
        self.stdout = ""
        self.returncode = returncode


# ------------------------------------------------------------------ silencedetect


def test_detect_silences_parses_ffmpeg_output(tmp_path: Path) -> None:
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"fake")
    stderr = (
        "[silencedetect @ 0x1] silence_start: 4.012\n"
        "[silencedetect @ 0x1] silence_end: 4.361 | silence_duration: 0.349\n"
        "[silencedetect @ 0x1] silence_start: 11.6\n"
        "[silencedetect @ 0x1] silence_end: 11.94 | silence_duration: 0.34\n"
    )
    result = detect_silences(audio, runner=lambda *a, **k: FakeCompleted(stderr))
    assert result == [(4.012, 4.361), (11.6, 11.94)]


def test_detect_silences_ignores_unterminated_final_silence(tmp_path: Path) -> None:
    """Ses sessizlikle biterse ffmpeg kapanış satırını yazmayabiliyor."""
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"fake")
    stderr = "silence_start: 4.0\nsilence_end: 4.5\nsilence_start: 40.0\n"
    result = detect_silences(audio, runner=lambda *a, **k: FakeCompleted(stderr))
    assert result == [(4.0, 4.5)]


def test_detect_silences_requires_existing_file(tmp_path: Path) -> None:
    with pytest.raises(AlignmentError):
        detect_silences(tmp_path / "yok.mp3")


# --------------------------------------------------------------------- tahmin


def test_estimate_boundaries_splits_proportionally() -> None:
    storyboard = storyboard_with(["abcd", "abcd", "abcd"])
    boundaries = estimate_boundaries(storyboard.scenes, 30.0)
    assert boundaries == pytest.approx([10.0, 20.0], abs=0.01)


def test_estimate_boundaries_gives_sentence_breaks_extra_time() -> None:
    """Aynı uzunlukta ama daha çok cümleli sahne daha uzun sürer."""
    equal = estimate_boundaries(storyboard_with(["abcdefgh", "abcdefgh"]).scenes, 20.0)
    dotted = estimate_boundaries(storyboard_with(["ab. cd. ef.", "abcdefgh"]).scenes, 20.0)
    assert dotted[0] > equal[0]


# ------------------------------------------------------------------- oturtma


def test_snap_uses_silence_end_not_middle() -> None:
    """Sahne sınırı, sonraki konuşmanın BAŞLADIĞI andır."""
    snapped = snap_to_silences([10.0], [(9.5, 10.4)])
    assert snapped == [(10.4, True)]


def test_snap_keeps_boundaries_strictly_increasing() -> None:
    """İki sınırın aynı duraklamaya oturması sıfır süreli sahne üretiyordu."""
    snapped = snap_to_silences([10.0, 10.2], [(9.8, 10.1), (19.8, 20.1)])
    times = [value for value, _ in snapped]
    assert times[0] < times[1]


def test_snap_falls_back_to_estimate_when_no_silence_is_close() -> None:
    snapped = snap_to_silences([10.0], [(40.0, 41.0)], window=2.0)
    assert snapped == [(10.0, False)]


def test_snap_without_silences_returns_estimates() -> None:
    assert snap_to_silences([5.0, 9.0], []) == [(5.0, False), (9.0, False)]


# ------------------------------------------------------------------ hizalama


def test_align_produces_contiguous_boundaries(tmp_path: Path) -> None:
    """Sahneler arasında boşluk kalmamalı: N'in sonu N+1'in başlangıcıdır."""
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"fake")
    storyboard = storyboard_with(["Birinci sahne.", "İkinci sahne.", "Üçüncü sahne."])
    result = align_narration(
        audio,
        storyboard,
        method="silence",
        total_duration=30.0,
        silences=[(9.7, 10.1), (19.6, 20.2)],
    )
    assert [b.start for b in result.boundaries] == [0.0, 10.1, 20.2]
    assert [b.end for b in result.boundaries] == [10.1, 20.2, 30.0]
    assert sum(b.duration for b in result.boundaries) == pytest.approx(30.0, abs=0.01)


def test_align_rejects_unmeasurable_audio(tmp_path: Path) -> None:
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"fake")
    with pytest.raises(AlignmentError):
        align_narration(audio, storyboard_with(["Tek sahne."]), total_duration=0.0)


def test_align_rejects_unknown_method(tmp_path: Path) -> None:
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"fake")
    with pytest.raises(AlignmentError):
        align_narration(
            audio, storyboard_with(["a", "b"]), method="sihir", total_duration=10.0
        )


def test_align_warns_when_no_silence_found(tmp_path: Path) -> None:
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"fake")
    result = align_narration(
        audio,
        storyboard_with(["Birinci sahne.", "İkinci sahne."]),
        method="silence",
        total_duration=20.0,
        silences=[],
    )
    assert result.warnings
    assert result.boundaries[0].snapped is False


def test_single_scene_gets_whole_audio(tmp_path: Path) -> None:
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"fake")
    result = align_narration(
        audio, storyboard_with(["Tek sahne."]), method="silence", total_duration=12.5
    )
    assert len(result.boundaries) == 1
    assert result.boundaries[0].duration == pytest.approx(12.5)


# ------------------------------------------------------------- projeye yazma


def test_apply_external_narration_writes_timeline_and_srt(tmp_path: Path, monkeypatch) -> None:
    manager = TabloProjectManager.create(name="dis-ses", subject="test")
    storyboard = storyboard_with(["Birinci sahne.", "İkinci sahne.", "Üçüncü sahne."])
    manager.save_storyboard(storyboard)

    source = tmp_path / "elevenlabs.mp3"
    source.write_bytes(b"fake")

    import tablo.audio.external_audio as module

    def fake_import(src: Path, audio_dir: Path, **_: object) -> Path:
        audio_dir.mkdir(parents=True, exist_ok=True)
        target = audio_dir / "narration.mp3"
        target.write_bytes(b"fake")
        return target

    monkeypatch.setattr(module, "import_narration", fake_import)
    monkeypatch.setattr(module, "probe_audio_duration", lambda _p: 30.0)
    monkeypatch.setattr(module, "detect_silences", lambda _p, **_k: [(9.7, 10.1), (19.6, 20.2)])

    timeline = module.apply_external_narration(
        storyboard, manager, source, method="silence"
    )

    assert timeline.total_duration == pytest.approx(30.0)
    assert manager.project.stage == "audio_done"
    assert [s.start_time for s in storyboard.scenes] == [0.0, 10.1, 20.2]
    assert (manager.root / "subtitles" / "subtitles.srt").exists()

    saved = manager.load_timeline()
    assert [item["scene_id"] for item in saved["scenes"]] == [
        "scene_001",
        "scene_002",
        "scene_003",
    ]
    # Dış ses tek dosyadır; sahne başına ayrı mp3 beklenmemeli.
    assert len({item["audio_file"] for item in saved["scenes"]}) == 1
