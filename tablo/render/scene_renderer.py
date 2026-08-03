"""Aşama 5: tek tablo üzerinde kamera hareketiyle sahne MP4 üretimi."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image

from tablo.research_models import Crop, Scene
from tablo.vision.crop_calculator import interpolate_crop

OUTPUT_SIZE = (1080, 1920)


def _scene_duration(scene: Scene) -> float:
    if scene.audio_duration and scene.audio_duration > 0:
        return float(scene.audio_duration)
    if scene.start_time is not None and scene.end_time is not None and scene.end_time > scene.start_time:
        return float(scene.end_time - scene.start_time)
    raise ValueError(f"{scene.scene_id}: sahne süresi yok; önce Aşama 4 timeline oluşturulmalı")


def scene_render_durations(scenes: list[Scene]) -> dict[str, float]:
    """Her sahnenin VİDEO süresi — sesin bittiği an değil, sonrakinin başladığı an.

    narration.mp3 sahneler arasına sessizlik ekler (varsayılan 0.15 sn). Sahne
    videoları yalnızca kendi ses uzunluğu kadar sürerse bu boşluklar videoda
    yoktur: görüntü her sahnede biraz daha sesin önüne geçer ve fark birikir.
    Bu yüzden son sahne dışındaki sahneler bir sonraki sahnenin başlangıcına
    kadar uzatılır; toplam video süresi toplam ses süresine birebir oturur.
    """
    ordered = sorted(scenes, key=lambda item: item.order)
    durations: dict[str, float] = {}
    for index, scene in enumerate(ordered):
        duration = _scene_duration(scene)
        if index + 1 < len(ordered):
            nxt = ordered[index + 1]
            if scene.start_time is not None and nxt.start_time is not None:
                spacing = float(nxt.start_time - scene.start_time)
                if spacing > duration:
                    duration = spacing
        durations[scene.scene_id] = duration
    return durations


def _scene_crops(scene: Scene) -> tuple[Crop, Crop]:
    start = scene.camera.start_crop
    end = scene.camera.end_crop
    if start is None or end is None:
        raise ValueError(f"{scene.scene_id}: start_crop/end_crop eksik")
    return start, end


def _crop_to_pixels(crop: Crop, width: int, height: int) -> tuple[int, int, int, int]:
    left = int(round(crop.x * width))
    top = int(round(crop.y * height))
    right = int(round((crop.x + crop.width) * width))
    bottom = int(round((crop.y + crop.height) * height))
    left = max(0, min(left, width - 1))
    top = max(0, min(top, height - 1))
    right = max(left + 1, min(right, width))
    bottom = max(top + 1, min(bottom, height))
    return left, top, right, bottom


def _render_frame(image: Image.Image, crop: Crop) -> Image.Image:
    box = _crop_to_pixels(crop, image.width, image.height)
    frame = image.crop(box).resize(OUTPUT_SIZE, Image.Resampling.LANCZOS)
    return frame.convert("RGB")


def render_scene_video(
    artwork_file: Path,
    scene: Scene,
    output_file: Path,
    *,
    fps: int = 30,
    ffmpeg: str | None = None,
    duration: float | None = None,
) -> Path:
    """Render one storyboard scene as a silent 1080x1920 H.264 MP4.

    `duration` verilirse sahnenin kendi ses uzunluğu yerine o kullanılır
    (sahneler arası boşluğu videoya taşımak için — bkz. scene_render_durations).
    """
    duration = float(duration) if duration and duration > 0 else _scene_duration(scene)
    start_crop, end_crop = _scene_crops(scene)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = ffmpeg or get_ffmpeg_exe()

    frame_count = max(1, int(round(duration * fps)))
    with Image.open(artwork_file) as source:
        image = source.convert("RGB")
        with tempfile.TemporaryDirectory(prefix=f"{scene.scene_id}_frames_") as tmp:
            frames_dir = Path(tmp)
            for index in range(frame_count):
                t = 0.0 if frame_count == 1 else index / (frame_count - 1)
                crop = interpolate_crop(start_crop, end_crop, t, eased=True)
                frame = _render_frame(image, crop)
                frame.save(frames_dir / f"frame_{index:05d}.jpg", quality=92)

            cmd = [
                ffmpeg,
                "-y",
                "-framerate",
                str(fps),
                "-i",
                str(frames_dir / "frame_%05d.jpg"),
                "-t",
                f"{duration:.3f}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(output_file),
            ]
            completed = subprocess.run(cmd, text=True, capture_output=True, timeout=max(60, int(duration * 6)))
            if completed.returncode:
                raise RuntimeError(f"Sahne render başarısız: {completed.stderr or completed.stdout}")
    return output_file


def render_storyboard_scenes(
    artwork_file: Path,
    scenes: list[Scene],
    scenes_dir: Path,
    *,
    fps: int = 30,
) -> list[Path]:
    scenes_dir.mkdir(parents=True, exist_ok=True)
    durations = scene_render_durations(list(scenes))
    outputs: list[Path] = []
    for scene in sorted(scenes, key=lambda item: item.order):
        outputs.append(
            render_scene_video(
                artwork_file,
                scene,
                scenes_dir / f"{scene.scene_id}.mp4",
                fps=fps,
                duration=durations.get(scene.scene_id),
            )
        )
    return outputs
