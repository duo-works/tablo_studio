"""Storyboard doğrulama.

Bir sahne kaynaksız tarihsel iddia içeriyorsa, süre hedefi tutmuyorsa veya
anlatım tekrar ediyorsa video üretimine geçilmez.
"""

from __future__ import annotations

from tablo.research_models import SourcePack, Storyboard, has_legend_marker

# Türkçe seslendirmede yaklaşık okuma hızı. Aşama 4'te gerçek TTS süreleriyle
# değiştirilecek; burada yalnızca senaryo uzunluğunu hedefe yaklaştırmak için
# kaba bir tahmin olarak kullanılıyor.
CHARS_PER_SECOND = 14.0

MIN_SCENES = 7
MAX_SCENES = 12
# Hedef süreden bu oranda sapma kabul edilir.
DURATION_TOLERANCE = 0.35


def estimate_duration(text: str) -> float:
    """Metnin tahmini seslendirme süresi (saniye)."""
    return round(len(text) / CHARS_PER_SECOND, 2)


def validate_storyboard(
    storyboard: Storyboard, pack: SourcePack | None = None
) -> tuple[list[str], list[str]]:
    """(hatalar, uyarılar) döner. Hata varsa storyboard kullanılamaz."""
    errors: list[str] = []
    warnings: list[str] = []

    if not storyboard.scenes:
        errors.append("Storyboard hiç sahne içermiyor")
        return errors, warnings

    # --- sahne sayısı ---
    count = len(storyboard.scenes)
    if count < MIN_SCENES:
        errors.append(f"Sahne sayısı yetersiz: {count} (en az {MIN_SCENES})")
    elif count > MAX_SCENES:
        warnings.append(f"Sahne sayısı fazla: {count} (önerilen en fazla {MAX_SCENES})")

    # --- sıra numaraları ---
    orders = [s.order for s in storyboard.scenes]
    if sorted(orders) != list(range(1, count + 1)):
        errors.append(f"Sahne sıra numaraları 1..{count} olmalı, gelen: {sorted(orders)}")

    # --- benzersiz kimlikler ---
    scene_ids = [s.scene_id for s in storyboard.scenes]
    if len(set(scene_ids)) != len(scene_ids):
        errors.append("Aynı scene_id birden fazla sahnede kullanılmış")

    # --- kaynaksız tarihsel iddia ---
    for scene in storyboard.scenes:
        if scene.claim_type == "fact" and not scene.evidence_ids:
            errors.append(f"{scene.scene_id}: tarihsel iddia kaynaksız")
        # Efsane/rivayet serbest ama düz iddia kılığına girmemeli. Yumuşatma
        # yoksa cümle "şu kesinlikle böyleydi" gibi okunur; uyarı verilir ki
        # LLM onarım turunda ifadeyi düzeltsin.
        if scene.claim_type == "legend" and not has_legend_marker(scene.narration):
            warnings.append(
                f"{scene.scene_id}: efsane/rivayet sahnesi yumuşatılmamış "
                "(\"Rivayete göre\", \"Anlatılanlara göre\" gibi bir ifade ekleyin)"
            )
        if pack is not None:
            unknown = [e for e in scene.evidence_ids if e not in pack.source_ids]
            if unknown:
                errors.append(
                    f"{scene.scene_id}: Bilinmeyen kaynak kimliği: {', '.join(unknown)}"
                )

    # --- tekrar eden anlatım ---
    narrations = [s.narration.strip().lower() for s in storyboard.scenes]
    duplicates = {n for n in narrations if narrations.count(n) > 1}
    if duplicates:
        errors.append(f"Anlatım metni tekrar ediyor: {len(duplicates)} sahnede")

    # --- süre hedefi ---
    estimated = sum(estimate_duration(s.narration) for s in storyboard.scenes)
    target = storyboard.target_duration_seconds
    lower = target * (1 - DURATION_TOLERANCE)
    upper = target * (1 + DURATION_TOLERANCE)
    if estimated < lower:
        warnings.append(
            f"Senaryo hedeften kısa: ~{estimated:.0f} sn (hedef {target} sn)"
        )
    elif estimated > upper:
        warnings.append(
            f"Senaryo hedeften uzun: ~{estimated:.0f} sn (hedef {target} sn)"
        )

    # --- açılış kancası ---
    first = min(storyboard.scenes, key=lambda s: s.order)
    if estimate_duration(first.narration) > 6.0:
        warnings.append(
            "İlk sahne uzun; ilk 2-3 saniyede merak uyandırması gerekiyor "
            f"(~{estimate_duration(first.narration):.1f} sn)"
        )

    # --- aşırı uzun sahne ---
    for scene in storyboard.scenes:
        seconds = estimate_duration(scene.narration)
        if seconds > 15.0:
            warnings.append(f"{scene.scene_id} çok uzun (~{seconds:.0f} sn), bölmeyi düşünün")

    return errors, warnings
