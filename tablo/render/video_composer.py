"""Aşama 5: sahne MP4'lerini final akışa hazırlama/birleştirme."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe


OUTPUT_SIZE = (1080, 1920)

# SRT'de çözünürlük bilgisi yoktur. libass böyle bir dosyayı 384x288'lik varsayılan
# sanal tuvale kurup video boyutuna ölçekler: FontSize=14 ekranda ~93 px'e,
# MarginV=160 ise alttan ~1066 px'e çıkıyor ve altyazı karenin ORTASINA, figürün
# yüzünün üstüne oturuyordu. Filtreye `original_size` vermek de bunu düzeltmedi.
# Bu yüzden altyazı, PlayRes'i açıkça yazılmış bir ASS dosyasına çevriliyor:
# ölçüler artık gerçek piksel ve konum donanımdan/sürümden bağımsız.
ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Tablo,Arial,{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},2,2,{margin_h},{margin_h},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

SUBTITLE_FONT_SIZE = 56
SUBTITLE_OUTLINE = 4
SUBTITLE_MARGIN_H = 90
SUBTITLE_MARGIN_V = 230

_SRT_TIME = re.compile(
    r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})"
)


def _ass_timestamp(seconds: float) -> str:
    """ASS zaman biçimi: H:MM:SS.cc (santisaniye)."""
    centis = int(round(max(seconds, 0.0) * 100))
    hours, rem = divmod(centis, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{cs:02d}"


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    """SRT içeriğini (başlangıç, bitiş, metin) üçlülerine ayırır."""
    blocks: list[tuple[float, float, str]] = []
    for raw in re.split(r"\n\s*\n", text.strip()):
        lines = [line for line in raw.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        time_index = next((i for i, line in enumerate(lines) if _SRT_TIME.search(line)), None)
        if time_index is None:
            continue
        parts = [int(value) for value in _SRT_TIME.search(lines[time_index]).groups()]
        start = parts[0] * 3600 + parts[1] * 60 + parts[2] + parts[3] / 1000
        end = parts[4] * 3600 + parts[5] * 60 + parts[6] + parts[7] / 1000
        body = [line.strip() for line in lines[time_index + 1 :]]
        if body:
            blocks.append((start, end, "\\N".join(body)))
    return blocks


def srt_to_ass(srt_text: str, size: tuple[int, int] = OUTPUT_SIZE) -> str:
    width, height = size
    header = ASS_HEADER.format(
        width=width,
        height=height,
        font_size=SUBTITLE_FONT_SIZE,
        outline=SUBTITLE_OUTLINE,
        margin_h=SUBTITLE_MARGIN_H,
        margin_v=SUBTITLE_MARGIN_V,
    )
    events = [
        f"Dialogue: 0,{_ass_timestamp(start)},{_ass_timestamp(end)},Tablo,,0,0,0,,{text}"
        for start, end, text in parse_srt(srt_text)
    ]
    return header + "\n".join(events) + "\n"


def _concat_line(path: Path) -> str:
    return "file '" + path.resolve().as_posix().replace("'", "'\\''") + "'"


def concatenate_scene_videos(scene_files: list[Path], output_file: Path, *, ffmpeg: str | None = None) -> Path:
    if not scene_files:
        raise ValueError("Birleştirilecek sahne videosu yok")
    for path in scene_files:
        if not path.exists() or path.stat().st_size == 0:
            raise FileNotFoundError(f"Sahne videosu yok veya boş: {path}")

    output_file.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = ffmpeg or get_ffmpeg_exe()
    concat_file = output_file.parent / "scene_concat.txt"
    concat_file.write_text("\n".join(_concat_line(path) for path in scene_files) + "\n", encoding="utf-8")
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-c",
        "copy",
        str(output_file),
    ]
    completed = subprocess.run(cmd, text=True, capture_output=True, timeout=300)
    if completed.returncode:
        raise RuntimeError(f"Sahne videoları birleştirilemedi: {completed.stderr or completed.stdout}")
    return output_file


def compose_final_video(
    video_path: Path,
    audio_path: Path,
    subtitle_path: Path | None,
    output_file: Path,
    *,
    ffmpeg: str | None = None,
) -> Path:
    """Add narration audio and burn scene SRT captions into the combined video.

    This is the local ffmpeg path used when the UI does not yet have a complete
    MPT VideoParams object. The MPTVideoAdapter below remains available for the
    MPT-native BGM/subtitle composer path.
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Video bulunamadı: {video_path}")
    if not audio_path.exists():
        raise FileNotFoundError(f"Ses bulunamadı: {audio_path}")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = ffmpeg or get_ffmpeg_exe()

    vf_args: list[str] = []
    # Altyazı gömülmüyorsa görüntüyü yeniden kodlamanın anlamı yok; kopyalamak
    # hem çok daha hızlı hem de sahne render kalitesini bozmaz.
    video_codec = ["-c:v", "copy"]
    if subtitle_path and subtitle_path.exists():
        video_codec = ["-c:v", "libx264"]
        # Avoid Windows/unicode path escaping problems by writing the subtitle
        # next to the output and running ffmpeg from that directory.
        local_ass = output_file.parent / "final_subtitles.ass"
        local_ass.write_text(
            srt_to_ass(subtitle_path.read_text(encoding="utf-8")), encoding="utf-8"
        )
        vf_args = ["-vf", "ass=final_subtitles.ass"]

    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(video_path.resolve()),
        "-i",
        str(audio_path.resolve()),
        *vf_args,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        *video_codec,
        "-c:a",
        "aac",
        "-shortest",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_file.resolve()),
    ]
    completed = subprocess.run(cmd, text=True, capture_output=True, timeout=600, cwd=output_file.parent)
    if completed.returncode:
        raise RuntimeError(f"Final video üretilemedi: {completed.stderr or completed.stdout}")
    return output_file


class MPTVideoAdapter:
    """MPT final video fonksiyonuna kontrollü köprü.

    Bu adapter, tablo sahneleri zaten render edildikten sonra MPT'nin altyazı/BGM
    kompozisyon fonksiyonunu kullanır. Eğer MPT import edilemezse çağıran taraf
    açık hata alır; sessiz fallback yapılmaz.
    """

    def __init__(self) -> None:
        self._video = None

    def _load(self):
        if self._video is not None:
            return self._video
        from tablo.mpt_bridge import import_mpt

        self._video = import_mpt("app.services.video")
        if not hasattr(self._video, "generate_video"):
            raise RuntimeError("MPT app.services.video.generate_video bulunamadı")
        return self._video

    def generate_final_video(self, video_path: Path, audio_path: Path, subtitle_path: Path, output_file: Path, params) -> Path:
        video = self._load()
        output_file.parent.mkdir(parents=True, exist_ok=True)
        ok = video.generate_video(
            video_path=str(video_path),
            audio_path=str(audio_path),
            subtitle_path=str(subtitle_path),
            output_file=str(output_file),
            params=params,
        )
        if not output_file.exists() or output_file.stat().st_size == 0:
            raise RuntimeError(f"MPT final video üretmedi: {output_file} (bgm_ok={ok})")
        return output_file
