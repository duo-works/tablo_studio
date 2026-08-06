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

from tablo.audio.loudness import normalize_file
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


# 1080 px genişlikte, 90 px yan boşlukla, 56 px Arial Bold ile bir satıra
# rahat sığan karakter sayısı. Daha uzunu ekranın kenarına dayanıyor.
MAX_CAPTION_LINE_CHARS = 32
MAX_CAPTION_LINES = 2
MAX_CAPTION_CHARS = MAX_CAPTION_LINE_CHARS * MAX_CAPTION_LINES

# Bundan kısa bir altyazı okunamadan kayboluyor; parçası olduğu bloğa katılır.
MIN_CAPTION_SECONDS = 0.9

# Cümle sonu: noktalama + boşluk. Rakamdan sonra gelen nokta cümleyi BİTİRMEZ —
# "17. yüzyıl" ve "1838. yıl" gibi sıra sayıları altyazıyı "17." / "yüzyıl" diye
# ikiye bölüyordu.
_SENTENCE_END = re.compile(r"(?<![0-9])[.!?…]+(?=\s|$)")
_CLAUSE_SPLIT = re.compile(r"[^,;:]+(?:[,;:]+|$)")


def _split_sentences(text: str) -> list[str]:
    sentences: list[str] = []
    cursor = 0
    for match in _SENTENCE_END.finditer(text):
        piece = text[cursor : match.end()].strip()
        if piece:
            sentences.append(piece)
        cursor = match.end()
    tail = text[cursor:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _chunk_by_words(text: str, limit: int) -> list[str]:
    """Uzun bir parçayı kelime sınırından, parçaları DENGELİ tutarak böler.

    Düz açgözlü bölme son parçayı yetim bırakıyordu ("…tuvale" + "aktardı.");
    ekranda tek kelimelik, yarım saniyelik bir altyazı olarak görünüyordu. Önce
    kaç parça gerektiği hesaplanır, sonra hedef uzunluk o sayıya bölünür.
    """
    words = text.split()
    if not words:
        return []
    parts_needed = max(1, -(-len(text) // limit))
    longest_word = max(len(word) for word in words)
    target = max(-(-len(text) // parts_needed), longest_word)

    def greedy(width: int) -> list[str]:
        chunks, current = [], ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if current and len(candidate) > width:
                chunks.append(current)
                current = word
            else:
                current = candidate
        if current:
            chunks.append(current)
        return chunks

    # Geniş satır daima daha az parça verir. Bu yüzden en dengeli sonuç, gereken
    # parça sayısına ulaşan EN DAR genişliktir. Doğrudan `limit` ile bölmek son
    # parçayı yetim bırakıyordu ("…tuvale" + "aktardı."); doğrudan ortalama ile
    # bölmek ise kelime sınırları yüzünden fazladan parça üretiyordu.
    for width in range(target, limit + 1):
        chunks = greedy(width)
        if len(chunks) <= parts_needed:
            return chunks
    return greedy(limit)


def _wraps_within_limit(text: str) -> bool:
    return len(_chunk_by_words(text, MAX_CAPTION_LINE_CHARS)) <= MAX_CAPTION_LINES


def _enforce_wrap(units: list[str]) -> list[str]:
    """İki satıra sığmayan parçaları böler.

    Karakter sayısı sınırın altında olsa bile kelime sınırları yüzünden satırlar
    dolmayabiliyor: 63 karakterlik bir cümle 32'lik satırlara üç satır olarak
    yerleşiyordu. Bu yüzden ölçüt karakter sayısı değil, gerçek sarma sonucu.
    """
    result: list[str] = []
    for unit in units:
        if _wraps_within_limit(unit):
            result.append(unit)
            continue
        limit = MAX_CAPTION_CHARS
        pieces = [unit]
        while limit > MAX_CAPTION_LINE_CHARS and not all(
            _wraps_within_limit(piece) for piece in pieces
        ):
            limit -= 4
            pieces = _chunk_by_words(unit, limit)
        result.extend(pieces)
    return result


def split_caption_units(text: str, limit: int = MAX_CAPTION_CHARS) -> list[str]:
    """Sahne anlatımını ekrana sığan altyazı parçalarına böler.

    Sahne başına TEK altyazı bloğu üretmek 10+ saniyelik sahnelerde ekranın alt
    yarısını kaplayan 5-6 satırlık bir metin duvarı bırakıyordu: tablo
    görünmüyor, izleyici okumaya çalışırken görüntüyü kaçırıyordu.

    Bölme sırası anlamı korumak üzere kademeli: önce cümle, sığmazsa cümle içi
    (virgül/noktalı virgül), o da sığmazsa kelime. Böylece kesme noktaları
    okurken doğal duraklamalara denk geliyor.
    """
    stripped = " ".join(text.split())
    if not stripped:
        return []

    units: list[str] = []
    for sentence in _split_sentences(stripped):
        if len(sentence) <= limit:
            units.append(sentence)
            continue
        # Cümle uzun: cümle içi parçaları sığdığı kadar birleştirerek topla.
        buffer = ""
        for clause_match in _CLAUSE_SPLIT.finditer(sentence):
            clause = clause_match.group().strip()
            if not clause:
                continue
            candidate = f"{buffer} {clause}".strip()
            if buffer and len(candidate) > limit:
                units.append(buffer)
                buffer = clause
            else:
                buffer = candidate
            while len(buffer) > limit:
                # `limit` geçilir, ortalama değil: dengelemeyi `_chunk_by_words`
                # kendi içinde yapıyor. Ortalamayı doğrudan geçmek gereğinden
                # fazla parça üretip son parçayı tek kelime bırakıyordu.
                pieces = _chunk_by_words(buffer, limit)
                units.extend(pieces[:-1])
                buffer = pieces[-1]
        if buffer:
            units.append(buffer)
    return _enforce_wrap(units)


def _wrap_caption(text: str, max_chars: int = MAX_CAPTION_LINE_CHARS) -> str:
    """Parçayı satırlara sarar.

    Metin asla kırpılmaz: eski `lines[:2]` kırpması taşan kısmı tek uzun satır
    olarak bırakıyor ve ekranın dışına taşırıyordu. Parçalar `_enforce_wrap`
    sayesinde zaten iki satıra sığacak uzunlukta geliyor.
    """
    return "\n".join(_chunk_by_words(text, max_chars))


def _merge_short_units(units: list[str], span: float) -> list[str]:
    """Ekranda okunamayacak kadar kısa kalacak parçaları komşusuna katar.

    Yalnızca ÖNCEKİNE katmak yetmiyordu: sahnenin ilk parçası ("Turner,") 0.5
    saniyelik yetim bir altyazı olarak kalıyordu. Bu yüzden ileri birleştirme de
    denenir. Ölçüt karakter sayısı değil gerçek sarma sonucu — 64 karakterlik
    bir birleşim kelime sınırları yüzünden üç satıra taşabiliyor.
    """
    merged = list(units)
    while len(merged) > 1:
        total = sum(len(unit) for unit in merged)
        index = next(
            (
                i
                for i, unit in enumerate(merged)
                if span * len(unit) / total < MIN_CAPTION_SECONDS
            ),
            None,
        )
        if index is None:
            break

        options: list[tuple[int, str]] = []
        if index > 0:
            options.append((index - 1, f"{merged[index - 1]} {merged[index]}"))
        if index < len(merged) - 1:
            options.append((index, f"{merged[index]} {merged[index + 1]}"))
        usable = [pair for pair in options if _wraps_within_limit(pair[1])]
        if not usable:
            # Birleştirmek altyazıyı taşırırdı; kısa kalması daha az kötü.
            break
        at, text = min(usable, key=lambda pair: len(pair[1]))
        merged[at : at + 2] = [text]
    return merged


def scene_caption_cues(scene) -> list[tuple[float, float, str]]:
    """Bir sahnenin altyazı parçalarını sahne süresine yayar.

    Süre karakter sayısıyla orantılı dağıtılır; sahnenin başlangıç ve bitişi
    değişmez, yani ses-görüntü hizası etkilenmez.
    """
    if scene.start_time is None or scene.end_time is None:
        raise ValueError(f"{scene.scene_id}: timeline henüz oluşturulmamış")

    units = split_caption_units(scene.narration)
    span = max(scene.end_time - scene.start_time, 0.0)
    if not units or span <= 0:
        return [(scene.start_time, scene.end_time, _wrap_caption(scene.narration))]

    merged = _merge_short_units(units, span)
    total_chars = sum(len(unit) for unit in merged)

    cues: list[tuple[float, float, str]] = []
    elapsed = scene.start_time
    for index, unit in enumerate(merged):
        # Son parça sahnenin bitişine kilitlenir; yuvarlama artığı birikmesin.
        end = (
            scene.end_time
            if index == len(merged) - 1
            else elapsed + span * len(unit) / total_chars
        )
        cues.append((_round_time(elapsed), _round_time(end), _wrap_caption(unit)))
        elapsed = end
    return cues


def generate_scene_srt(storyboard: Storyboard) -> str:
    blocks: list[str] = []
    counter = 0
    for scene in sorted(storyboard.scenes, key=lambda s: s.order):
        for start, end, text in scene_caption_cues(scene):
            counter += 1
            blocks.append(
                "\n".join(
                    [
                        str(counter),
                        f"{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}",
                        text,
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
        # Gürlük normalizasyonu birleştirmeden SONRA, süre ölçümünden ÖNCE.
        # Sonra olmasının sebebi: sahne sahne normalize etmek her sahneye farklı
        # kazanç uygular ve seviye sahneler arasında zıplar. Süre ölçümünden önce
        # olmasının sebebi: dosya yeniden kodlanıyor: loudnorm süreyi korur ama
        # ölçümün nihai dosyadan yapılması güvenceyi elde tutar.
        if not normalize_file(narration_file):
            warnings.append(
                "Gürlük normalizasyonu uygulanamadı; ses YouTube hedefinden kısık kalabilir."
            )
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
