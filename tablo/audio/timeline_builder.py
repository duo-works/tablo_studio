"""Aşama 4: sahne sahne ses üretimi, timeline ve SRT.

Tablo Modu seslendirmeyi tek parça üretmez. Her sahne ayrı TTS dosyası alır;
böylece görsel kadraj süreleri gerçek ses uzunluğuna göre kilitlenir.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from imageio_ffmpeg import get_ffmpeg_exe

from tablo.research_models import Storyboard


@dataclass
class SceneAudioResult:
    scene_id: str
    audio_file: Path
    duration: float
    sub_maker: Any = None


@dataclass
class Timeline:
    scenes: list[SceneAudioResult]
    narration_file: Path
    subtitle_file: Path | None = None
    total_duration: float = 0.0
    warnings: list[str] = field(default_factory=list)


class VoiceAdapter(Protocol):
    def synthesize(
        self,
        text: str,
        voice_name: str,
        voice_rate: float,
        output_file: Path,
    ) -> SceneAudioResult:
        ...


def _round_time(value: float) -> float:
    return round(max(value, 0.0), 3)


def build_scene_timeline(
    storyboard: Storyboard,
    audio_results: list[SceneAudioResult],
    *,
    gap_seconds: float = 0.15,
) -> Timeline:
    """Write real audio durations back into the storyboard scenes."""
    ordered_scenes = sorted(storyboard.scenes, key=lambda scene: scene.order)
    if len(ordered_scenes) != len(audio_results):
        raise ValueError(
            f"Ses sonucu sayısı sahne sayısıyla eşleşmiyor: "
            f"{len(audio_results)} != {len(ordered_scenes)}"
        )

    elapsed = 0.0
    by_scene: dict[str, SceneAudioResult] = {item.scene_id: item for item in audio_results}
    for index, scene in enumerate(ordered_scenes):
        result = by_scene.get(scene.scene_id) or audio_results[index]
        if result.duration <= 0:
            raise ValueError(f"{scene.scene_id}: ses süresi sıfır veya negatif")
        start = elapsed
        end = start + result.duration
        scene.audio_duration = _round_time(result.duration)
        scene.start_time = _round_time(start)
        scene.end_time = _round_time(end)
        elapsed = end + max(gap_seconds, 0.0)

    total = ordered_scenes[-1].end_time if ordered_scenes else 0.0
    return Timeline(
        scenes=audio_results,
        narration_file=Path("narration.mp3"),
        total_duration=_round_time(total or 0.0),
    )


def format_srt_timestamp(seconds: float) -> str:
    milliseconds_total = int(round(max(seconds, 0.0) * 1000))
    hours, remainder = divmod(milliseconds_total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _wrap_caption(text: str, max_chars: int = 42) -> str:
    words = text.split()
    if not words:
        return ""
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_chars and len(lines) < 1:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return "\n".join(lines[:2])


def generate_scene_srt(storyboard: Storyboard) -> str:
    blocks: list[str] = []
    for index, scene in enumerate(sorted(storyboard.scenes, key=lambda s: s.order), 1):
        if scene.start_time is None or scene.end_time is None:
            raise ValueError(f"{scene.scene_id}: timeline henüz oluşturulmamış")
        blocks.append(
            "\n".join(
                [
                    str(index),
                    f"{format_srt_timestamp(scene.start_time)} --> "
                    f"{format_srt_timestamp(scene.end_time)}",
                    _wrap_caption(scene.narration),
                ]
            )
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def write_scene_srt(storyboard: Storyboard, subtitle_file: Path) -> Path:
    subtitle_file.parent.mkdir(parents=True, exist_ok=True)
    subtitle_file.write_text(generate_scene_srt(storyboard), encoding="utf-8")
    return subtitle_file


def probe_audio_duration(path: Path, runner=subprocess.run) -> float:
    """Ses dosyasının ffmpeg'e göre gerçek uzunluğu (sn). Ölçülemezse 0.0."""
    if not path.exists():
        return 0.0
    try:
        completed = runner(
            [get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
            text=True,
            capture_output=True,
            timeout=60,
        )
    except Exception:  # noqa: BLE001 - ölçüm başarısızsa çağıran varsayılana döner
        return 0.0
    output = f"{getattr(completed, 'stderr', '') or ''}{getattr(completed, 'stdout', '') or ''}"
    match = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)", output)
    if not match:
        return 0.0
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def concatenate_scene_audio(
    audio_results: list[SceneAudioResult],
    narration_file: Path,
    *,
    gap_seconds: float = 0.15,
    runner=subprocess.run,
) -> Path:
    """Concatenate scene mp3 files using ffmpeg.

    The gap is represented as a tiny generated silence file only when needed.
    Keeping this in ffmpeg avoids adding a new audio dependency.
    """
    if not audio_results:
        raise ValueError("Birleştirilecek sahne sesi yok")
    narration_file.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = get_ffmpeg_exe()
    work_dir = narration_file.parent
    concat_file = work_dir / "audio_concat.txt"
    silence_file = work_dir / "silence_gap.mp3"

    if gap_seconds > 0 and len(audio_results) > 1:
        silence = runner(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=mono",
                "-t",
                f"{gap_seconds:.3f}",
                "-q:a",
                "9",
                "-acodec",
                "libmp3lame",
                str(silence_file),
            ],
            text=True,
            capture_output=True,
            timeout=60,
        )
        # Sessizlik üretilemezse concat listesi olmayan bir dosyaya işaret eder;
        # hata mesajı "dosya bulunamadı" olarak çıkıp gerçek nedeni gizliyordu.
        if getattr(silence, "returncode", 0):
            raise RuntimeError(
                "Sahneler arası sessizlik üretilemedi: "
                f"{getattr(silence, 'stderr', '') or getattr(silence, 'stdout', '')}"
            )

    lines: list[str] = []
    for index, result in enumerate(audio_results):
        lines.append(f"file '{result.audio_file.resolve().as_posix()}'")
        if gap_seconds > 0 and index < len(audio_results) - 1:
            lines.append(f"file '{silence_file.resolve().as_posix()}'")
    concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    completed = runner(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(narration_file),
        ],
        text=True,
        capture_output=True,
        timeout=300,
    )
    if completed.returncode:
        raise RuntimeError(
            "Sahne sesleri birleştirilemedi: "
            f"{getattr(completed, 'stderr', '') or getattr(completed, 'stdout', '')}"
        )
    return narration_file


def synthesize_storyboard_audio(
    storyboard: Storyboard,
    audio_dir: Path,
    *,
    adapter: VoiceAdapter,
    voice_name: str,
    voice_rate: float = 1.0,
    gap_seconds: float = 0.15,
    concatenate: bool = True,
) -> Timeline:
    audio_dir.mkdir(parents=True, exist_ok=True)
    results: list[SceneAudioResult] = []
    for scene in sorted(storyboard.scenes, key=lambda item: item.order):
        output_file = audio_dir / f"{scene.scene_id}.mp3"
        result = adapter.synthesize(
            scene.narration,
            voice_name=voice_name,
            voice_rate=voice_rate,
            output_file=output_file,
        )
        # Adapter implementations may not know the scene id; make it canonical.
        result.scene_id = scene.scene_id
        result.audio_file = output_file
        results.append(result)

    narration_file = audio_dir / "narration.mp3"
    warnings: list[str] = []
    effective_gap = gap_seconds
    real_total = 0.0

    if concatenate:
        concatenate_scene_audio(results, narration_file, gap_seconds=gap_seconds)
        # Sahneler arası sessizliğin GERÇEK uzunluğu istenen değerden farklı
        # çıkıyor (mp3 kare boyutu + encoder dolgusu). İstenen değere göre
        # timeline kurulursa altyazı ve sahne videoları narration.mp3'ten kayar.
        # En güvenilir kaynak çalınacak dosyanın kendisi: boşluk, toplam süreden
        # konuşma süresi çıkarılarak türetilir.
        real_total = probe_audio_duration(narration_file)
        effective_gap = _derive_gap(real_total, results, gap_seconds)

    timeline = build_scene_timeline(storyboard, results, gap_seconds=effective_gap)
    timeline.narration_file = narration_file
    timeline.subtitle_file = audio_dir.parent / "subtitles" / "subtitles.srt"

    if real_total > 0 and abs(real_total - timeline.total_duration) > 0.3:
        warnings.append(
            f"narration.mp3 gerçek süresi {real_total:.2f} sn, timeline "
            f"{timeline.total_duration:.2f} sn; videoda "
            f"{real_total - timeline.total_duration:+.2f} sn kayma olabilir."
        )
    timeline.warnings = warnings
    write_scene_srt(storyboard, timeline.subtitle_file)
    return timeline


def _derive_gap(
    narration_duration: float, results: list[SceneAudioResult], requested_gap: float
) -> float:
    """Birleştirilmiş sesten sahne arası gerçek boşluğu çıkarır."""
    if narration_duration <= 0 or len(results) < 2:
        return requested_gap
    spoken = sum(item.duration for item in results)
    derived = (narration_duration - spoken) / (len(results) - 1)
    # Saçma bir değer (negatif ya da istenenin çok üstü) ölçüm hatasıdır.
    if derived < 0 or derived > max(requested_gap * 3, requested_gap + 0.5):
        return requested_gap
    return round(derived, 3)
