from __future__ import annotations

from pathlib import Path

from tablo.audio.timeline_builder import (
    SceneAudioResult,
    build_scene_timeline,
    format_srt_timestamp,
    generate_scene_srt,
    synthesize_storyboard_audio,
)
from tablo.research_models import Scene, Storyboard


class FakeVoiceAdapter:
    def __init__(self) -> None:
        self.calls = []

    def synthesize(self, text: str, voice_name: str, voice_rate: float, output_file: Path) -> SceneAudioResult:
        self.calls.append((text, voice_name, voice_rate, output_file.name))
        output_file.write_bytes(b"fake-mp3")
        return SceneAudioResult(
            scene_id=output_file.stem,
            audio_file=output_file,
            duration=1.25 if "Birinci" in text else 2.0,
            sub_maker=None,
        )


def sample_storyboard() -> Storyboard:
    return Storyboard(
        title="Test Tablo",
        artwork_id="met:1",
        target_duration_seconds=45,
        scenes=[
            Scene(
                scene_id="scene_001",
                order=1,
                narration="Birinci sahne anlatımı.",
                claim_type="visual_observation",
                region_id="region_01",
            ),
            Scene(
                scene_id="scene_002",
                order=2,
                narration="İkinci sahne biraz daha uzun anlatım.",
                claim_type="visual_observation",
                region_id="region_02",
            ),
        ],
    )


def test_scene_timeline_uses_real_audio_durations_and_gap() -> None:
    storyboard = sample_storyboard()
    audio = [
        SceneAudioResult("scene_001", Path("scene_001.mp3"), 1.25),
        SceneAudioResult("scene_002", Path("scene_002.mp3"), 2.0),
    ]

    timeline = build_scene_timeline(storyboard, audio, gap_seconds=0.15)

    assert timeline.total_duration == 3.4
    assert storyboard.scenes[0].audio_duration == 1.25
    assert storyboard.scenes[0].start_time == 0.0
    assert storyboard.scenes[0].end_time == 1.25
    assert storyboard.scenes[1].start_time == 1.4
    assert storyboard.scenes[1].end_time == 3.4


def test_synthesize_storyboard_audio_writes_per_scene_files_and_narration(tmp_path: Path) -> None:
    storyboard = sample_storyboard()
    adapter = FakeVoiceAdapter()

    timeline = synthesize_storyboard_audio(
        storyboard,
        tmp_path,
        adapter=adapter,
        voice_name="tr-TR-AhmetNeural-Male",
        voice_rate=1.05,
        gap_seconds=0.1,
        concatenate=False,
    )

    assert [call[3] for call in adapter.calls] == ["scene_001.mp3", "scene_002.mp3"]
    assert (tmp_path / "scene_001.mp3").exists()
    assert (tmp_path / "scene_002.mp3").exists()
    assert timeline.narration_file == tmp_path / "narration.mp3"
    assert timeline.scenes[0].duration == 1.25
    assert timeline.total_duration == 3.35
    # Storyboard.total_duration intentionally reports pure spoken time; the
    # render timeline carries inter-scene gaps.
    assert storyboard.total_duration == 3.25


def test_scene_based_srt_uses_storyboard_timeline_and_turkish_text() -> None:
    storyboard = sample_storyboard()
    build_scene_timeline(
        storyboard,
        [
            SceneAudioResult("scene_001", Path("scene_001.mp3"), 1.25),
            SceneAudioResult("scene_002", Path("scene_002.mp3"), 2.0),
        ],
        gap_seconds=0.15,
    )

    srt = generate_scene_srt(storyboard)

    assert "00:00:00,000 --> 00:00:01,250" in srt
    assert "Birinci sahne anlatımı." in srt
    assert "00:00:01,400 --> 00:00:03,400" in srt
    # Altyazı satırlara sarılıyor; metnin kendisi bozulmadan geçmeli.
    assert "İkinci sahne biraz daha uzun anlatım." in srt.replace("\n", " ")


def test_srt_timestamp_rounds_to_milliseconds() -> None:
    assert format_srt_timestamp(65.4326) == "00:01:05,433"


def test_timeline_derives_the_real_gap_from_the_concatenated_narration(
    tmp_path: Path, monkeypatch
) -> None:
    """Sahne arası sessizliğin gerçek uzunluğu istenenden farklı çıkıyor.

    İstenen değere göre timeline kurulursa altyazılar ve sahne videoları
    çalınacak narration.mp3'ten kayar; bu yüzden boşluk dosyanın kendisinden
    türetilir (toplam - konuşma).
    """
    import tablo.audio.timeline_builder as module

    storyboard = sample_storyboard()
    monkeypatch.setattr(module, "concatenate_scene_audio", lambda *a, **k: k.get("narration_file"))
    # 1.25 + 2.0 konuşma + 0.12 gerçek boşluk = 3.37
    monkeypatch.setattr(module, "probe_audio_duration", lambda path, **k: 3.37)
    # Bu test boşluk türetmeyi ölçüyor, gürlüğü değil. Sahte ses dosyası gerçek
    # loudnorm'dan geçemeyeceği için normalizasyon da sahteleniyor.
    monkeypatch.setattr(module, "normalize_file", lambda *a, **k: True)

    timeline = synthesize_storyboard_audio(
        storyboard,
        tmp_path,
        adapter=FakeVoiceAdapter(),
        voice_name="tr-TR-AhmetNeural-Male",
        gap_seconds=0.15,
        concatenate=True,
    )

    assert storyboard.scenes[1].start_time == 1.37
    assert timeline.total_duration == 3.37
    assert timeline.warnings == []


def test_implausible_measurement_falls_back_to_the_requested_gap(
    tmp_path: Path, monkeypatch
) -> None:
    import tablo.audio.timeline_builder as module

    storyboard = sample_storyboard()
    monkeypatch.setattr(module, "concatenate_scene_audio", lambda *a, **k: k.get("narration_file"))
    # Konuşmadan bile kısa: ölçüm hatalı, istenen boşluğa dönülmeli.
    monkeypatch.setattr(module, "probe_audio_duration", lambda path, **k: 1.0)
    monkeypatch.setattr(module, "normalize_file", lambda *a, **k: True)

    timeline = synthesize_storyboard_audio(
        storyboard,
        tmp_path,
        adapter=FakeVoiceAdapter(),
        voice_name="tr-TR-AhmetNeural-Male",
        gap_seconds=0.15,
        concatenate=True,
    )

    assert storyboard.scenes[1].start_time == 1.4
    assert timeline.warnings and "kayma" in timeline.warnings[0]


def test_probe_audio_duration_parses_ffmpeg_output(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from tablo.audio.timeline_builder import probe_audio_duration

    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"x")
    fake = SimpleNamespace(stderr="  Duration: 00:01:05.43, start: 0.000000\n", stdout="")

    assert probe_audio_duration(audio, runner=lambda *a, **k: fake) == 65.43


def test_probe_audio_duration_returns_zero_for_missing_file(tmp_path: Path) -> None:
    from tablo.audio.timeline_builder import probe_audio_duration

    assert probe_audio_duration(tmp_path / "yok.mp3") == 0.0
