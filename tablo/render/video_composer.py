"""Aşama 5: sahne MP4'lerini final akışa hazırlama/birleştirme."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe


OUTPUT_SIZE = (1080, 1920)

# Birleştirme ve final adımında kabul edilen süre sapması. Sahne birleştirme
# `-c copy` ile yapıldığı için sapma normalde milisaniye mertebesinde kalır;
# 0.5 sn gerçek bir kaybı yakalar, kare yuvarlamasına takılmaz.
DURATION_TOLERANCE = 0.5

# Final videodaki anlatım sesinin AAC bit hızı. Gerekçe compose_final_video'da.
AUDIO_BITRATE = "192k"

_DURATION_LINE = re.compile(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)")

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

# Altyazının alt kenardan yüksekliği (piksel, 1920'lik karede).
# 230 çok alçaktı: YouTube Shorts arayüzü kadrajın altına başlık, kanal adı ve
# açıklama satırını bindiriyor; sağ kenarda da beğeni/yorum düğmeleri var. Bu
# katman ~290 px'e kadar çıkabiliyor, yani altyazının bir kısmı arayüzün altında
# kalıyordu. 420 px (karenin %22'si) bu bandın üstünde kalır ve altyazı hâlâ alt
# üçlükte durur — yüz hizasına çıkmaz.
SUBTITLE_MARGIN_V = 420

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


def _ffprobe_exe(ffmpeg: str) -> str | None:
    """ffprobe'u önce ffmpeg'in yanında, sonra PATH'te arar.

    imageio_ffmpeg yalnızca ffmpeg ikilisini indirir; ffprobe kardeş dosya
    olarak GELMEZ. Bu yüzden ffprobe'un varlığına güvenilemez ve süre ölçümünün
    ffmpeg'e düşen bir yedeği olmak zorunda.
    """
    sibling = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
    if sibling.is_file():
        return str(sibling)
    return shutil.which("ffprobe")


def probe_duration(path: Path, *, ffmpeg: str | None = None) -> float:
    """Medya dosyasının süresini döndürür; dosya OKUNAMIYORSA hata fırlatır.

    Varlık ve boyut kontrolü yetmiyor: yarıda kesilen bir render megabaytlarca
    veri yazar ama `moov` atom'unu yazmaz. Böyle bir dosya `exists()` ve
    `st_size > 0` testlerini geçer, ffmpeg concat ise onu sessizce atlayıp
    KISA bir video üretir (2026-08-04'te 9 sahnelik video 3 sahneye düşüp
    yayınlandı). Tek güvenilir kontrol dosyayı gerçekten açmaktır.
    """
    ffmpeg = ffmpeg or get_ffmpeg_exe()
    probe = _ffprobe_exe(ffmpeg)
    if probe:
        completed = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            text=True, capture_output=True, timeout=60,
        )
        value = completed.stdout.strip()
        if completed.returncode == 0 and value not in ("", "N/A"):
            return float(value)
        raise RuntimeError(
            f"Medya dosyası okunamadı: {path} — {completed.stderr.strip() or 'süre alınamadı'}"
        )

    # ffprobe yok: ffmpeg dosyayı açıp süreyi stderr'e yazar. Bozuk kapsayıcıda
    # "moov atom not found" verip sıfırdan farklı kodla çıkar.
    completed = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path), "-f", "null", "-"],
        text=True, capture_output=True, timeout=300,
    )
    match = _DURATION_LINE.search(completed.stderr or "")
    if completed.returncode == 0 and match:
        hours, minutes, seconds = match.groups()
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    raise RuntimeError(
        f"Medya dosyası okunamadı: {path} — {(completed.stderr or '').strip()[-300:]}"
    )


def _concat_line(path: Path) -> str:
    return "file '" + path.resolve().as_posix().replace("'", "'\\''") + "'"


def concatenate_scene_videos(scene_files: list[Path], output_file: Path, *, ffmpeg: str | None = None) -> Path:
    if not scene_files:
        raise ValueError("Birleştirilecek sahne videosu yok")
    ffmpeg = ffmpeg or get_ffmpeg_exe()

    # Her sahne gerçekten açılarak doğrulanır. Bozuk bir sahne burada patlamazsa
    # hata sessizce videonun kısalmasına dönüşür ve fark edilmesi çok zorlaşır.
    expected = 0.0
    for path in scene_files:
        if not path.exists() or path.stat().st_size == 0:
            raise FileNotFoundError(f"Sahne videosu yok veya boş: {path}")
        expected += probe_duration(path, ffmpeg=ffmpeg)

    output_file.parent.mkdir(parents=True, exist_ok=True)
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

    # concat demuxer bir girdide takılırsa o ana kadar yazdığını KAYDEDİP ÇIKIŞ
    # KODU 0 döndürebiliyor. Dönüş kodu bu yüzden tek başına yeterli kanıt değil;
    # sonucun beklenen uzunlukta olduğu ayrıca ölçülür.
    actual = probe_duration(output_file, ffmpeg=ffmpeg)
    if actual < expected - DURATION_TOLERANCE:
        raise RuntimeError(
            f"Birleştirilen video eksik: {actual:.2f} sn üretildi, {expected:.2f} sn bekleniyordu "
            f"({len(scene_files)} sahne). Sahne dosyalarından biri eksik yazılmış olabilir."
        )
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

    # `-shortest` kısa olana göre keser. Görüntü sesten kısaysa bu, ANLATIMIN
    # SESSİZCE KIRPILMASI demektir — kodlamaya hiç başlamadan durmak gerekir.
    video_duration = probe_duration(video_path, ffmpeg=ffmpeg)
    audio_duration = probe_duration(audio_path, ffmpeg=ffmpeg)
    if video_duration < audio_duration - DURATION_TOLERANCE:
        raise RuntimeError(
            f"Görüntü sesten kısa: video {video_duration:.2f} sn, ses {audio_duration:.2f} sn. "
            f"`-shortest` anlatımın {audio_duration - video_duration:.2f} sn'sini keserdi."
        )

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
        # Bit hızı verilmezse ffmpeg mono anlatım için ~71 kbps seçiyor. O
        # kadar kaba kuantalama hem tıslamalarda duyulur bozulma yapıyor hem de
        # dalga biçimi hatasıyla örnekler-arası tepeyi ~2.5 dB yukarı itip
        # loudnorm'un bıraktığı tavan payını yiyor (ölçüldü: mp3 -2.4 dBTP →
        # aac +0.1 dBTP, yani KIRPMA). 192k bu payı geri veriyor ve 36 sn'lik
        # anlatımda dosyaya yalnızca ~0.9 MB ekliyor.
        "-b:a",
        AUDIO_BITRATE,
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

    final_duration = probe_duration(output_file, ffmpeg=ffmpeg)
    if final_duration < audio_duration - DURATION_TOLERANCE:
        raise RuntimeError(
            f"Final video eksik: {final_duration:.2f} sn üretildi, ses {audio_duration:.2f} sn. "
            "Anlatımın tamamı videoya girmemiş."
        )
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
