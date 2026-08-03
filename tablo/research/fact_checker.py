"""Bilgi doğrulama.

MD şartları:
- Kaynak bulunamayan ayrıntı senaryoya girmez.
- Tarihsel iddia (claim_type='fact') kaynaksız olamaz.
- evidence_ids gerçekten toplanmış kaynaklara işaret etmeli (LLM kaynak uyduramaz).
- Tartışmalı bilgi kesin gerçek gibi sunulamaz; hedge ifadesiyle verilir.
"""

from __future__ import annotations

from tablo.research_models import HEDGE_PHRASES, Fact, SourcePack


class FactValidationError(ValueError):
    """Bilgi doğrulamadan geçemedi."""


def validate_fact(fact: Fact, pack: SourcePack) -> list[str]:
    """Tek bilgi için sorunları döner. Boş liste = geçerli."""
    problems: list[str] = []

    if fact.claim_type == "fact" and not fact.evidence_ids:
        problems.append("Tarihsel iddia kaynaksız")

    # LLM olmayan kaynak kimliği uydurabiliyor; toplanan pakete karşı denetle.
    unknown = [sid for sid in fact.evidence_ids if sid not in pack.source_ids]
    if unknown:
        problems.append(f"Bilinmeyen kaynak kimliği: {', '.join(unknown)}")

    if fact.disputed and not fact.is_hedged:
        problems.append(
            "Tartışmalı bilgi kesin gerçek gibi yazılmış; "
            f"şu ifadelerden biriyle başlamalı: {', '.join(HEDGE_PHRASES)}"
        )

    if fact.claim_type == "interpretation" and fact.confidence == "high":
        problems.append("Yorum 'high' güvenle işaretlenemez")

    return problems


def filter_valid_facts(facts: list[Fact], pack: SourcePack) -> tuple[list[Fact], list[str]]:
    """(kabul edilen bilgiler, uyarılar) döner.

    Geçersiz bilgi senaryoya SOKULMAZ; atılma nedeni uyarı olarak saklanır.
    """
    accepted: list[Fact] = []
    warnings: list[str] = []

    for fact in facts:
        problems = validate_fact(fact, pack)
        if problems:
            warnings.append(f"{fact.id} elendi: {'; '.join(problems)}")
            continue
        accepted.append(fact)

    return accepted, warnings


def evidence_coverage(facts: list[Fact], pack: SourcePack) -> dict[str, int]:
    """Hangi kaynağın kaç bilgiye dayanak olduğu — research_notes.md için."""
    coverage = {source.source_id: 0 for source in pack.sources}
    for fact in facts:
        for source_id in fact.evidence_ids:
            if source_id in coverage:
                coverage[source_id] += 1
    return coverage
