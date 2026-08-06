"""Anlatım sesinin gürlük normalizasyonu — tek kaynak.

Hem dış ses yolu (`external_audio.import_narration`) hem TTS yolu
(`timeline_builder.synthesize_storyboard_audio`) buradan geçer. Ayrı ayrı
uygulansaydı biri düzeltilip diğeri unutulurdu: nitekim loudnorm önce yalnızca
dış ses yoluna eklendi, ElevenLabs TTS yolu eklenince ses -24.5 LUFS'a düştü.

Neden gerekli: YouTube yüklenen sesi -14 LUFS'a göre değerlendirir; bundan
YÜKSEK olanı kısar, ALÇAK olanı olduğu gibi bırakır. Normalize edilmeyen
anlatım yayında kısık duyulur.

Normalizasyon süreyi DEĞİŞTİRMEZ; sahne süreleri ve hizalama bozulmaz.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe

LOUDNESS_TARGET_LUFS = -14.0

# Tavan -3.0: ses iki kez kayıplı kodlanıyor (burada mp3, final videoda aac) ve
# her kodlama örnekler-arası tepeyi yukarı itiyor. -1.5 hedefiyle üretilen dosya
# mp3'te -0.7, aac'den sonra +0.1 dBTP ölçülmüştü — yani KIRPIYORDU.
LOUDNESS_TRUE_PEAK_DB = -3.0


def loudnorm_filter(measured: dict[str, str] | None = None) -> str:
    """loudnorm filtre ifadesi. `measured` verilirse ikinci geçiş (doğrusal)."""
    flt = f"loudnorm=I={LOUDNESS_TARGET_LUFS}:TP={LOUDNESS_TRUE_PEAK_DB}:LRA=11"
    if measured:
        flt += (
            f":measured_I={measured['input_i']}"
            f":measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}"
            f":measured_thresh={measured['input_thresh']}"
            f":offset={measured['target_offset']}"
            ":linear=true"
        )
    return flt


def measure(source: Path, *, prefilter: str = "", runner=subprocess.run) -> dict[str, str] | None:
    """loudnorm birinci geçişi. Ölçüm alınamazsa None (tek geçişe düşülür).

    Tek geçişli loudnorm gürlüğü akış ilerledikçe TAHMİN eder ve hedefi kaçırır
    (ölçüldü: -14 istenirken -16.6 çıktı). Önce ölçüp sonra uygulamak tutturur.

    `prefilter` verilirse ölçüm ondan SONRA yapılır: kırpma gibi bir işlem
    entegre gürlüğü değiştirir, ölçümün son hâli görmesi gerekir.
    """
    zincir = f"{prefilter}," if prefilter else ""
    completed = runner(
        [
            get_ffmpeg_exe(), "-hide_banner", "-nostats", "-i", str(source),
            "-af", f"{zincir}{loudnorm_filter()}:print_format=json",
            "-f", "null", "-",
        ],
        text=True, capture_output=True, timeout=300,
    )
    if getattr(completed, "returncode", 0):
        return None
    stderr = getattr(completed, "stderr", "") or ""
    start, end = stderr.rfind("{"), stderr.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(stderr[start : end + 1])
    except (ValueError, TypeError):
        return None
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(k in data for k in keys):
        return None
    # Sessiz/bozuk girdide loudnorm "-inf" döner; ölçüm kullanılamaz.
    if any(str(data[k]).lstrip("-").startswith("inf") for k in keys):
        return None
    return {k: str(data[k]) for k in keys}


def normalize_file(path: Path, *, runner=subprocess.run) -> bool:
    """Dosyayı yerinde normalize eder. Döndürdüğü değer: uygulandı mı.

    Başarısızlık sessizce yutulur ve dosya DOKUNULMADAN kalır — kısık ses,
    bozuk ses dosyasından iyidir.
    """
    if not path.is_file() or path.stat().st_size == 0:
        return False
    olculen = measure(path, runner=runner)
    gecici = path.with_name(path.stem + "_norm" + path.suffix)
    completed = runner(
        [
            get_ffmpeg_exe(), "-y", "-i", str(path),
            "-af", loudnorm_filter(olculen),
            "-c:a", "libmp3lame", "-q:a", "2",
            str(gecici),
        ],
        text=True, capture_output=True, timeout=300,
    )
    if getattr(completed, "returncode", 0) or not gecici.is_file() or gecici.stat().st_size == 0:
        gecici.unlink(missing_ok=True)
        return False
    gecici.replace(path)
    return True
