from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from tablo.render.scene_renderer import render_scene_video, scene_render_durations
from tablo.render.video_composer import (
    compose_final_video,
    concatenate_scene_videos,
    parse_srt,
    srt_to_ass,
)
from tablo.research_models import Camera, Crop, Scene


def _probe(path: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,codec_name",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


def _make_audio(path: Path, duration: float = 0.6) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100",
            "-t",
            str(duration),
            "-c:a",
            "aac",
            str(path),
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    return path


SAMPLE_SRT = """1
00:00:00,000 --> 00:00:04,485
Kaçması teklif edildi.
Bunun yerine baldıranı seçti.

2
00:00:04,605 --> 00:01:08,920
İkinci altyazı.
"""


def test_parse_srt_reads_times_and_multiline_text() -> None:
    blocks = parse_srt(SAMPLE_SRT)

    assert len(blocks) == 2
    assert blocks[0][0] == 0.0
    assert blocks[0][1] == 4.485
    assert blocks[0][2] == "Kaçması teklif edildi.\\NBunun yerine baldıranı seçti."
    assert blocks[1][0] == 4.605
    assert blocks[1][1] == 68.92


def test_ass_declares_the_real_video_resolution() -> None:
    """SRT'de çözünürlük yok; libass 384x288 varsayıp altyazıyı karenin ortasına,
    figürün yüzünün üstüne dev punto ile basıyordu."""
    ass = srt_to_ass(SAMPLE_SRT, size=(1080, 1920))

    assert "PlayResX: 1080" in ass
    assert "PlayResY: 1920" in ass


def test_ass_event_fields_match_the_declared_format() -> None:
    """Format satırında `Name` alanı eksik kalınca metnin başına virgül sızıyordu
    (ekranda ',Two thousand years...' görünüyordu)."""
    ass = srt_to_ass(SAMPLE_SRT)
    format_line = next(line for line in ass.splitlines() if line.startswith("Format: Layer"))
    dialogue = next(line for line in ass.splitlines() if line.startswith("Dialogue:"))

    field_count = len(format_line.split(":", 1)[1].split(","))
    # Son alan (Text) virgül içerebilir; bu yüzden bölme sınırlanır.
    fields = dialogue.split(":", 1)[1].split(",", field_count - 1)

    assert field_count == 10
    assert len(fields) == 10
    assert fields[-1] == "Kaçması teklif edildi.\\NBunun yerine baldıranı seçti."


def test_ass_timestamps_use_centiseconds() -> None:
    ass = srt_to_ass(SAMPLE_SRT)

    assert "0:00:00.00,0:00:04.49" in ass
    assert "0:00:04.61,0:01:08.92" in ass


def _timed_scene(index: int, duration: float, start: float) -> Scene:
    return Scene(
        scene_id=f"scene_{index:03d}",
        order=index,
        narration="Test.",
        claim_type="visual_observation",
        region_id="region_01",
        audio_duration=duration,
        start_time=start,
        end_time=start + duration,
        camera=Camera(
            start_crop=Crop(x=0.2, y=0.0, width=0.5, height=0.9),
            end_crop=Crop(x=0.25, y=0.0, width=0.5, height=0.9),
        ),
    )


def test_scene_video_durations_absorb_the_gap_between_scenes() -> None:
    """narration.mp3'teki sahne arası sessizlik videoda da yer tutmalı.

    Yoksa görüntü her sahnede boşluk kadar öne kayar, fark birikir ve
    `-shortest` final videoda son anlatımı keser.
    """
    scenes = [
        _timed_scene(1, 1.25, 0.0),
        _timed_scene(2, 2.0, 1.4),  # 0.15 sn boşluk
        _timed_scene(3, 1.5, 3.55),
    ]

    durations = scene_render_durations(scenes)

    assert durations["scene_001"] == 1.4
    assert durations["scene_002"] == 2.15
    # Son sahnede boşluk yok; ses dosyası da sessizlikle bitmiyor.
    assert durations["scene_003"] == 1.5
    assert round(sum(durations.values()), 3) == 5.05


def test_scene_durations_fall_back_to_audio_length_without_timeline() -> None:
    scene = Scene(
        scene_id="scene_001",
        order=1,
        narration="Test.",
        claim_type="visual_observation",
        audio_duration=2.4,
        camera=Camera(
            start_crop=Crop(x=0.2, y=0.0, width=0.5, height=0.9),
            end_crop=Crop(x=0.2, y=0.0, width=0.5, height=0.9),
        ),
    )

    assert scene_render_durations([scene]) == {"scene_001": 2.4}


def test_render_scene_video_honours_duration_override(tmp_path: Path) -> None:
    image = tmp_path / "artwork.jpg"
    Image.new("RGB", (1000, 1000), color=(30, 60, 90)).save(image)
    scene = _timed_scene(1, 0.4, 0.0)

    output = render_scene_video(image, scene, tmp_path / "scene_001.mp4", fps=10, duration=0.8)

    info = _probe(output)
    assert float(info["format"]["duration"]) >= 0.7


def test_render_scene_video_outputs_vertical_h264_mp4(tmp_path: Path) -> None:
    image = tmp_path / "artwork.jpg"
    Image.new("RGB", (1200, 900), color=(120, 80, 40)).save(image)
    scene = Scene(
        scene_id="scene_001",
        order=1,
        narration="Bu bir test sahnesi.",
        claim_type="visual_observation",
        region_id="region_01",
        audio_duration=0.5,
        start_time=0.0,
        end_time=0.5,
        camera=Camera(
            motion="zoom_in",
            start_crop=Crop(x=0.1, y=0.0, width=0.5, height=0.9),
            end_crop=Crop(x=0.2, y=0.1, width=0.4, height=0.7),
        ),
    )

    output = render_scene_video(image, scene, tmp_path / "scene_001.mp4", fps=10)

    assert output.exists() and output.stat().st_size > 0
    info = _probe(output)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert video["width"] == 1080
    assert video["height"] == 1920
    assert video["codec_name"] == "h264"
    assert float(info["format"]["duration"]) >= 0.4


def test_concatenate_scene_videos_preserves_order(tmp_path: Path) -> None:
    image = tmp_path / "artwork.jpg"
    Image.new("RGB", (1000, 1000), color=(20, 40, 80)).save(image)
    files = []
    for idx in range(2):
        scene = Scene(
            scene_id=f"scene_{idx+1:03d}",
            order=idx + 1,
            narration="Test.",
            claim_type="visual_observation",
            region_id="region_01",
            audio_duration=0.4,
            start_time=idx * 0.4,
            end_time=(idx + 1) * 0.4,
            camera=Camera(
                start_crop=Crop(x=0.2, y=0.0, width=0.5, height=0.9),
                end_crop=Crop(x=0.25, y=0.0, width=0.5, height=0.9),
            ),
        )
        files.append(render_scene_video(image, scene, tmp_path / f"{scene.scene_id}.mp4", fps=10))

    output = concatenate_scene_videos(files, tmp_path / "combined.mp4")

    assert output.exists() and output.stat().st_size > 0
    info = _probe(output)
    assert float(info["format"]["duration"]) >= 0.7


def test_compose_final_video_adds_audio_and_optional_subtitles(tmp_path: Path) -> None:
    image = tmp_path / "artwork.jpg"
    Image.new("RGB", (1000, 1000), color=(80, 30, 20)).save(image)
    scene = Scene(
        scene_id="scene_001",
        order=1,
        narration="Test.",
        claim_type="visual_observation",
        region_id="region_01",
        audio_duration=0.6,
        camera=Camera(
            start_crop=Crop(x=0.2, y=0.0, width=0.5, height=0.9),
            end_crop=Crop(x=0.25, y=0.0, width=0.5, height=0.9),
        ),
    )
    video = render_scene_video(image, scene, tmp_path / "scene.mp4", fps=10)
    audio = _make_audio(tmp_path / "narration.m4a", duration=0.6)
    srt = tmp_path / "subtitles.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:00,500\nTest altyazı\n", encoding="utf-8")

    final = compose_final_video(video, audio, srt, tmp_path / "final.mp4")

    info = _probe(final)
    assert any(s["codec_type"] == "audio" for s in info["streams"])
    video_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert video_stream["width"] == 1080
    assert video_stream["height"] == 1920


def test_concatenate_rejects_a_scene_file_that_cannot_be_opened(tmp_path: Path) -> None:
    """Var olan ve boyutu sıfırdan büyük bir dosya SAĞLAM demek değildir.

    2026-08-04: yarıda kesilen bir render 1.3 MB yazmış ama `moov` atom'unu
    yazmamıştı. `exists()` ve `st_size > 0` testlerini geçti, ffmpeg concat onu
    atlayıp 9 sahnelik videoyu 3 sahneye düşürdü ve çıkış kodu 0 döndü. Kısa
    video hiçbir uyarı olmadan YouTube'a yüklendi.
    """
    image = tmp_path / "artwork.jpg"
    Image.new("RGB", (1000, 1000), color=(20, 40, 80)).save(image)
    good = render_scene_video(image, _timed_scene(1, 0.4, 0.0), tmp_path / "scene_001.mp4", fps=10)
    broken = tmp_path / "scene_002.mp4"
    broken.write_bytes(b"\x00" * 4096)

    assert broken.exists() and broken.stat().st_size > 0

    with pytest.raises(RuntimeError, match="okunamadı"):
        concatenate_scene_videos([good, broken], tmp_path / "combined.mp4")


def test_compose_final_video_refuses_to_silently_trim_the_narration(tmp_path: Path) -> None:
    """`-shortest` kısa olana göre keser; görüntü sesten kısaysa anlatım gider.

    Bozuk videoda ses 68 sn, görüntü 16 sn'ydi: anlatımın 52 saniyesi sessizce
    düştü. Bu durum kodlamaya başlamadan hata vermeli.
    """
    image = tmp_path / "artwork.jpg"
    Image.new("RGB", (1000, 1000), color=(80, 30, 20)).save(image)
    video = render_scene_video(image, _timed_scene(1, 0.4, 0.0), tmp_path / "scene.mp4", fps=10)
    audio = _make_audio(tmp_path / "narration.m4a", duration=3.0)

    with pytest.raises(RuntimeError, match="Görüntü sesten kısa"):
        compose_final_video(video, audio, None, tmp_path / "final.mp4")
