"""Dışarıda üretilmiş tek parça anlatımı sahnelere böler.

ElevenLabs gibi bir servisten gelen ses tek dosyadır; pipeline ise sahne başına
süre bilmek zorundadır (kamera hareketi o süreye kilitlenir). Bu modül tek
narration.mp3'ün içinde sahne sınırlarının nerede olduğunu bulur.

Bu bir **konuşma tanıma** işi değil: metin zaten elimizde. Yapılan iş, bilinen
metnin bilinen sesteki karşılığını yerleştirmek — yani hizalama. İki yöntem var:

- ``silence`` (varsayılan): karakter sayısına göre tahmin edilen sınırlar,
  ffmpeg'in bulduğu gerçek duraklamalara oturtulur. Saniyeler sürer, ek
  bağımlılık istemez. Sahne sonları cümle sonu olduğu için duraklama hep vardır.
- ``whisper``: faster-whisper kelime zaman damgaları üretir, metin bu kelimelere
  hizalanır. Daha kesin, ama model indirmesi ve dakikalar süren CPU işi ister.

Her iki yöntemde de sınırlar **bitişiktir** — sahne N'in bittiği an sahne N+1'in
başladığı andır. TTS yolundaki "sahne arası boşluk" kavramı burada yoktur:
boşluk zaten sesin içinde, ve onu ölçmeye çalışmak yerine sınırı boşluğun
ortasına koymak videoyla sesin birbirinden kaymasını yapısal olarak imkânsız
kılar.
"""

from __future__ import annotations

import difflib
import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from imageio_ffmpeg import get_ffmpeg_exe

from tablo.audio.loudness import loudnorm_filter, measure as measure_loudness
from tablo.audio.timeline_builder import (
    SceneAudioResult,
    Timeline,
    probe_audio_duration,
    write_scene_srt,
)
from tablo.research_models import Scene, Storyboard

# Bir duraklamanın "sahne sonu olabilir" sayılması için gereken en kısa süre.
# ElevenLabs cümle sonuna ~0.35-0.6 sn, paragraf sonuna daha uzun boşluk koyar.
MIN_SILENCE_SECONDS = 0.28

# Tahmini sınırın kaç saniye uzağındaki duraklamaya kadar oturtma yapılır.
# Bundan uzaktaki bir duraklama muhtemelen sahne sonu değil, cümle içi nefestir.
DEFAULT_SNAP_WINDOW = 2.0

# Gürlük hedefleri ve loudnorm mantığı tek yerde: tablo/audio/loudness.py
# (TTS yolu da aynı modülü kullanıyor).


class AlignmentError(RuntimeError):
    """Ses ile metin eşleştirilemedi."""


@dataclass
class SceneBoundary:
    scene_id: str
    start: float
    end: float
    # Sınır gerçek bir duraklamaya mı oturdu, yoksa tahminde mi kaldı?
    snapped: bool = False
    # Tahminden sapma (sn). Büyük değerler metin/ses uyuşmazlığına işaret eder.
    drift: float = 0.0

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)


@dataclass
class AlignmentResult:
    boundaries: list[SceneBoundary]
    total_duration: float
    method: str
    warnings: list[str] = field(default_factory=list)

    def as_audio_results(self, narration_file: Path) -> list[SceneAudioResult]:
        """timeline_builder'ın beklediği sözleşmeye çevirir.

        Sahne başına ayrı dosya yok; hepsi aynı narration.mp3'ü işaret eder.
        Pipeline'ın ihtiyacı olan tek şey süre.
        """
        return [
            SceneAudioResult(
                scene_id=item.scene_id,
                audio_file=narration_file,
                duration=item.duration,
            )
            for item in self.boundaries
        ]


# --------------------------------------------------------------------- ffmpeg


def detect_silences(
    audio_file: Path,
    *,
    noise_db: float = -32.0,
    min_duration: float = MIN_SILENCE_SECONDS,
    runner=subprocess.run,
) -> list[tuple[float, float]]:
    """ffmpeg `silencedetect` ile duraklama aralıklarını döndürür.

    Eşik -32 dB: ElevenLabs çıktısında "sessizlik" tam sıfır değildir, hafif bir
    oda tonu bırakır. -50 dB gibi katı bir eşik hiçbir duraklama bulamıyordu.
    """
    if not audio_file.exists():
        raise AlignmentError(f"Ses dosyası bulunamadı: {audio_file}")
    completed = runner(
        [
            get_ffmpeg_exe(),
            "-hide_banner",
            "-nostats",
            "-i",
            str(audio_file),
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_duration:.3f}",
            "-f",
            "null",
            "-",
        ],
        text=True,
        capture_output=True,
        timeout=300,
    )
    output = f"{getattr(completed, 'stderr', '') or ''}{getattr(completed, 'stdout', '') or ''}"

    silences: list[tuple[float, float]] = []
    pending_start: float | None = None
    for match in re.finditer(
        r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)", output
    ):
        kind, value = match.group(1), float(match.group(2))
        if kind == "start":
            pending_start = value
        elif pending_start is not None:
            if value > pending_start:
                silences.append((max(pending_start, 0.0), value))
            pending_start = None
    return silences


# ------------------------------------------------------------------- tahminler


def _speech_weight(text: str) -> float:
    """Bir sahnenin konuşma süresine katkısı.

    Karakter sayısı iyi bir yaklaşım, ama noktalama duraklama üretir: nokta ve
    üç nokta sonrası sessizlik metinde yer kaplamaz, seste kaplar. Bu yüzden
    cümle sonu işaretleri ek ağırlık alır — yoksa çok cümleli kısa sahneler
    sistematik olarak eksik tahmin ediliyordu.
    """
    stripped = text.strip()
    if not stripped:
        return 0.0
    letters = len(re.sub(r"\s+", " ", stripped))
    sentence_breaks = len(re.findall(r"[.!?…:;]", stripped))
    return letters + sentence_breaks * 12.0


def estimate_boundaries(scenes: Sequence[Scene], total_duration: float) -> list[float]:
    """Sahne sonlarının kabaca nerede olduğu (son sahnenin sonu hariç)."""
    weights = [_speech_weight(scene.narration) for scene in scenes]
    total_weight = sum(weights)
    if total_weight <= 0:
        raise AlignmentError("Sahne anlatımları boş; sınır tahmini yapılamaz")
    boundaries: list[float] = []
    elapsed = 0.0
    for weight in weights[:-1]:
        elapsed += weight
        boundaries.append(round(total_duration * elapsed / total_weight, 3))
    return boundaries


# Uzun duraklama tercih bonusunun ağırlığı ve üst sınırı (sn cinsinden ceza
# indirimi). Sahne sonundaki duraklama cümle içi nefesten belirgin uzundur;
# yalnızca "tahmine en yakın" bakmak cümle içi bir nefese oturmayı seçebiliyor.
SILENCE_PREFERENCE = 1.0
SILENCE_PREFERENCE_CAP = 1.0


def snap_to_silences(
    estimates: Sequence[float],
    silences: Sequence[tuple[float, float]],
    *,
    window: float = DEFAULT_SNAP_WINDOW,
) -> list[tuple[float, bool]]:
    """Tahmini sınırları gerçek duraklamalara oturtur.

    Sınır duraklamanın ORTASI değil BİTİŞİ alınır: sahne sınırı, sonraki sahnenin
    konuşmasının başladığı andır. Ortayı almak her sınırı sistematik olarak öne
    kaydırıyordu (ölçülen sapma −0.2 … −0.5 sn, ve bu hata her sahnede aynı yöne
    birikiyordu).

    Basit "her sınır için en yakınını seç" yaklaşımı iki sınırı aynı duraklamaya
    gönderebiliyor ve sıralamayı bozabiliyordu (sahne süresi negatif çıkıyordu).
    Bu yüzden atama, artan sıra kısıtı altında toplam maliyeti en aza indiren bir
    dinamik programlamayla yapılır.
    """
    candidates = [
        (end, min(end - start, SILENCE_PREFERENCE_CAP)) for start, end in silences
    ]
    if not candidates or not estimates:
        return [(value, False) for value in estimates]

    def penalty(cand_index: int, bound_index: int) -> float:
        moment, length = candidates[cand_index]
        return abs(moment - estimates[bound_index]) - SILENCE_PREFERENCE * length

    n_bounds, n_cands = len(estimates), len(candidates)
    infinity = float("inf")
    # cost[i][j] = ilk i+1 sınır, sonuncusu j'inci adaya atandığında en az maliyet
    cost = [[infinity] * n_cands for _ in range(n_bounds)]
    parent = [[-1] * n_cands for _ in range(n_bounds)]

    for j in range(n_cands):
        cost[0][j] = penalty(j, 0)
    for i in range(1, n_bounds):
        best_prev, best_index = infinity, -1
        for j in range(n_cands):
            # j'den önceki en iyi seçim; adaylar sıralı olduğu için akan minimum
            if j > 0 and cost[i - 1][j - 1] < best_prev:
                best_prev, best_index = cost[i - 1][j - 1], j - 1
            if best_index >= 0:
                cost[i][j] = best_prev + penalty(j, i)
                parent[i][j] = best_index

    end_index = min(range(n_cands), key=lambda j: cost[n_bounds - 1][j])
    if cost[n_bounds - 1][end_index] == infinity:
        return [(value, False) for value in estimates]

    chosen: list[int] = [0] * n_bounds
    index = end_index
    for i in range(n_bounds - 1, -1, -1):
        chosen[i] = index
        index = parent[i][index]

    snapped: list[tuple[float, bool]] = []
    for i, cand_index in enumerate(chosen):
        moment = candidates[cand_index][0]
        if abs(moment - estimates[i]) <= window:
            snapped.append((round(moment, 3), True))
        else:
            # Pencere dışındaki aday sahne sonu değil; tahmin daha güvenilir.
            snapped.append((estimates[i], False))
    return snapped


# --------------------------------------------------------------------- whisper


def _normalize_word(word: str) -> str:
    folded = unicodedata.normalize("NFKC", word).casefold()
    return re.sub(r"[\W_]+", "", folded, flags=re.UNICODE)


def _transcribe_words(
    audio_file: Path, *, model_size: str, language: str
) -> list[tuple[str, float]]:
    """(kelime, başlangıç) listesi. faster-whisper yoksa AlignmentError."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:  # pragma: no cover - ortama bağlı
        raise AlignmentError(
            "faster-whisper kurulu değil; `--hizalama sessizlik` kullanın"
        ) from exc

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _info = model.transcribe(
        str(audio_file), language=language or None, word_timestamps=True
    )
    words: list[tuple[str, float]] = []
    for segment in segments:
        for word in getattr(segment, "words", None) or []:
            token = _normalize_word(word.word)
            if token:
                words.append((token, float(word.start)))
    if not words:
        raise AlignmentError("Whisper ses içinde hiç kelime bulamadı")
    return words


def _boundaries_from_words(
    scenes: Sequence[Scene], words: Sequence[tuple[str, float]]
) -> list[float]:
    """Bilinen metni tanınan kelimelere hizalayıp sahne başlangıçlarını bulur."""
    script_tokens: list[str] = []
    scene_start_index: list[int] = []
    for scene in scenes:
        scene_start_index.append(len(script_tokens))
        script_tokens.extend(
            token for token in (_normalize_word(w) for w in scene.narration.split()) if token
        )

    heard = [token for token, _ in words]
    matcher = difflib.SequenceMatcher(a=script_tokens, b=heard, autojunk=False)
    # script konumu -> duyulan konum
    mapping: dict[int, int] = {}
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            mapping[block.a + offset] = block.b + offset

    boundaries: list[float] = []
    for start_index in scene_start_index[1:]:
        heard_index = _nearest_mapped(mapping, start_index, len(script_tokens))
        if heard_index is None:
            raise AlignmentError("Metin ile ses yeterince örtüşmedi")
        boundaries.append(round(words[heard_index][1], 3))
    return boundaries


def _nearest_mapped(mapping: dict[int, int], target: int, limit: int) -> int | None:
    """Sahne başı kelimesi tanınmamış olabilir; en yakın tanınana kayar."""
    for offset in range(0, limit):
        for index in (target + offset, target - offset):
            if 0 <= index < limit and index in mapping:
                return mapping[index]
    return None


# ------------------------------------------------------------------ genel akış


def align_narration(
    narration_file: Path,
    storyboard: Storyboard,
    *,
    method: str = "auto",
    whisper_model: str = "small",
    snap_window: float = DEFAULT_SNAP_WINDOW,
    total_duration: float | None = None,
    silences: Iterable[tuple[float, float]] | None = None,
) -> AlignmentResult:
    """Tek parça anlatımı sahne sınırlarına böler.

    ``auto`` önce whisper dener, olmazsa sessizliğe düşer. Varsayılanın whisper
    olmasının sebebi ölçüm: aynı üç projede sessizlik yöntemi en kötü sınırda
    1.81 sn sapıyor (ortalama 0.39), whisper 0.21 sn (ortalama 0.10). Bedeli 74
    sn'lik ses için ~36 sn CPU — render süresinin yanında ihmal edilebilir.
    """
    scenes = sorted(storyboard.scenes, key=lambda item: item.order)
    if not scenes:
        raise AlignmentError("Storyboard'da sahne yok")

    duration = total_duration if total_duration is not None else probe_audio_duration(narration_file)
    if duration <= 0:
        raise AlignmentError(f"Ses süresi ölçülemedi: {narration_file}")

    warnings: list[str] = []
    estimates = estimate_boundaries(scenes, duration)

    if method not in ("auto", "whisper", "silence"):
        raise AlignmentError(f"Bilinmeyen hizalama yöntemi: {method}")

    def by_silence() -> tuple[list[float], list[bool]]:
        found = list(silences) if silences is not None else detect_silences(narration_file)
        if not found:
            warnings.append(
                "Seste hiç duraklama bulunamadı; sahne sınırları yalnızca metin "
                "uzunluğundan tahmin edildi. Kayma olabilir."
            )
        snapped = snap_to_silences(estimates, found, window=snap_window)
        return [value for value, _ in snapped], [ok for _, ok in snapped]

    if len(scenes) == 1:
        cuts: list[float] = []
        flags: list[bool] = []
        used_method = method
    elif method in ("auto", "whisper"):
        try:
            cuts = _boundaries_from_words(
                scenes,
                _transcribe_words(
                    narration_file,
                    model_size=whisper_model,
                    language=storyboard.language,
                ),
            )
            flags = [True] * len(cuts)
            used_method = "whisper"
        except AlignmentError:
            # `whisper` açıkça istendiyse hata kullanıcıya gitmeli; `auto` ise
            # sessizce daha kaba ama çalışan yönteme düşmek doğru davranış.
            if method == "whisper":
                raise
            warnings.append(
                "Whisper kullanılamadı; sahne sınırları duraklamalardan bulundu "
                "(bir sınırda ~1-2 sn kayma olabilir)."
            )
            cuts, flags = by_silence()
            used_method = "silence"
    else:
        cuts, flags = by_silence()
        used_method = "silence"

    boundaries: list[SceneBoundary] = []
    previous = 0.0
    for index, scene in enumerate(scenes):
        end = duration if index == len(scenes) - 1 else cuts[index]
        if end <= previous:
            raise AlignmentError(
                f"{scene.scene_id}: hizalama sıfır veya negatif süre üretti "
                f"({previous:.2f} → {end:.2f}). Ses metinle uyuşmuyor olabilir."
            )
        drift = 0.0 if index == len(scenes) - 1 else round(cuts[index] - estimates[index], 3)
        boundaries.append(
            SceneBoundary(
                scene_id=scene.scene_id,
                start=round(previous, 3),
                end=round(end, 3),
                snapped=bool(index < len(flags) and flags[index]),
                drift=drift,
            )
        )
        previous = end

    unsnapped = [item.scene_id for item in boundaries[:-1] if not item.snapped]
    if used_method == "silence" and unsnapped:
        warnings.append(
            f"{len(unsnapped)} sahne sınırı duraklamaya oturmadı "
            f"({', '.join(unsnapped)}); bu sahnelerde ±0.5 sn kayma olabilir."
        )

    return AlignmentResult(
        boundaries=boundaries,
        total_duration=round(duration, 3),
        method=used_method,
        warnings=warnings,
    )


# ------------------------------------------------------------ projeye uygulama


# ElevenLabs çıktısında baştaki-sondaki ölü sessizlik videoyu kaydırır.
_TRIM_CHAIN = (
    "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB:"
    "detection=peak,areverse,"
    "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB:"
    "detection=peak,areverse"
)


def import_narration(source: Path, audio_dir: Path, *, runner=subprocess.run) -> Path:
    """Dışarıdan gelen sesi `audio/narration.mp3` olarak standartlaştırır.

    Kaynak wav/m4a/ogg olabilir; ayrıca ElevenLabs çıktısında baştaki-sondaki
    ölü sessizlik videoyu kaydırdığı için kırpılır. Yeniden kodlama pahalı
    değil ve süre ölçümünü tek bir formata indirdiği için hizalamayı
    öngörülebilir kılıyor.

    Ses ayrıca YouTube'un hedefi olan -14 LUFS'a normalize edilir. ElevenLabs
    çıktısı çok daha sessiz geliyor (ölçülen: -27.7 LUFS, -4.6 dBTP) ve YouTube
    yüksek sesi kısar ama ALÇAK SESİ YÜKSELTMEZ — normalize edilmezse video
    yayında kısık duyulur. Normalizasyon süreyi değiştirmez, hizalama bozulmaz.

    Sıra önemli: loudnorm kırpmadan SONRA gelir. Önce gelseydi ~13 dB'lik boost
    baştaki oda tonunu -45 dB eşiğinin üstüne çıkarır ve ölü sessizlik
    kırpılmadan kalırdı.
    """
    if not source.exists():
        raise AlignmentError(f"Ses dosyası bulunamadı: {source}")
    audio_dir.mkdir(parents=True, exist_ok=True)
    target = audio_dir / "narration.mp3"

    measured = measure_loudness(source, prefilter=_TRIM_CHAIN, runner=runner)
    completed = runner(
        [
            get_ffmpeg_exe(),
            "-y",
            "-i",
            str(source),
            "-af",
            f"{_TRIM_CHAIN},{loudnorm_filter(measured)}",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(target),
        ],
        text=True,
        capture_output=True,
        timeout=300,
    )
    if getattr(completed, "returncode", 0):
        raise AlignmentError(
            "Ses dosyası narration.mp3'e çevrilemedi: "
            f"{getattr(completed, 'stderr', '') or getattr(completed, 'stdout', '')}"
        )
    return target


def apply_external_narration(
    storyboard: Storyboard,
    manager,
    source_audio: Path,
    *,
    method: str = "auto",
    whisper_model: str = "small",
) -> Timeline:
    """Dış sesi projeye yazar: storyboard süreleri + timeline.json + SRT.

    TTS yolundaki `synthesize_storyboard_audio` ile aynı sözleşmeyi döndürür,
    böylece render ve kompozisyon adımları hiçbir şey bilmek zorunda kalmaz.
    """
    audio_dir = manager.root / "audio"
    narration = import_narration(source_audio, audio_dir)
    alignment = align_narration(
        narration, storyboard, method=method, whisper_model=whisper_model
    )

    by_id = {item.scene_id: item for item in alignment.boundaries}
    for scene in storyboard.scenes:
        boundary = by_id[scene.scene_id]
        scene.start_time = boundary.start
        scene.end_time = boundary.end
        scene.audio_duration = boundary.duration

    subtitle_file = manager.root / "subtitles" / "subtitles.srt"
    write_scene_srt(storyboard, subtitle_file)

    timeline = Timeline(
        scenes=alignment.as_audio_results(narration),
        narration_file=narration,
        subtitle_file=subtitle_file,
        total_duration=alignment.total_duration,
        warnings=alignment.warnings,
    )
    manager.project.voice_name = f"external:{source_audio.name}"
    manager.save_audio_stage(storyboard, timeline)
    return timeline
