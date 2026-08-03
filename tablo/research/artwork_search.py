"""Aday tablo arama orkestrasyonu.

Akış: sağlayıcılardan ham aday topla -> tekilleştir -> lisans ve çözünürlük
filtresi uygula -> puanla -> CandidateSearchResult döndür.

Bir sağlayıcı çökerse diğerleri çalışmaya devam eder; hata `errors` alanına
yazılır ve UI'da gösterilir.
"""

from __future__ import annotations

import random
import re
from typing import Optional

from tablo.config import load_config
from tablo.models import ArtworkCandidate, CandidateSearchResult
from tablo.providers.artic import ArticProvider
from tablo.providers.base import ArtworkProvider, apply_eligibility
from tablo.providers.met_museum import MetMuseumProvider
from tablo.research.artwork_ranker import rank_candidates

PROVIDER_REGISTRY: dict[str, type[ArtworkProvider]] = {
    MetMuseumProvider.id: MetMuseumProvider,
    ArticProvider.id: ArticProvider,
}


def get_provider(provider_id: str) -> ArtworkProvider:
    try:
        return PROVIDER_REGISTRY[provider_id]()
    except KeyError:
        raise ValueError(f"Bilinmeyen sağlayıcı: {provider_id}") from None


def pick_auto_topic(seed: Optional[int] = None) -> str:
    """Kullanıcı konu girmediğinde anlatılmaya değer bir tema seçer."""
    topics = load_config().auto_topics
    rng = random.Random(seed)
    return rng.choice(topics)


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def _dedupe(candidates: list[ArtworkCandidate]) -> list[ArtworkCandidate]:
    """Aynı eser iki müzede farklı kayıtla çıkabilir; başlık+ressam ile eler.

    Kopyalardan HER ZAMAN en yüksek çözünürlüklü olan tutulur. Aksi hâlde
    listede önce gelen düşük çözünürlüklü kopya, uygunluk filtresinde elenip
    aynı eserin kullanılabilir sürümünü de beraberinde götürürdü.
    """
    seen_ids: set[str] = set()
    work_index: dict[tuple[str, str], int] = {}
    unique: list[ArtworkCandidate] = []

    for candidate in candidates:
        if candidate.source_id in seen_ids:
            continue
        seen_ids.add(candidate.source_id)

        work_key = (_normalize_title(candidate.title), _normalize_title(candidate.artist))
        if not work_key[0]:
            # Başlıksız kayıtta eser eşleştirmesi güvenilir değil; olduğu gibi tut.
            unique.append(candidate)
            continue

        existing_index = work_index.get(work_key)
        if existing_index is None:
            work_index[work_key] = len(unique)
            unique.append(candidate)
        elif candidate.image.megapixels > unique[existing_index].image.megapixels:
            unique[existing_index] = candidate

    return unique


def search_candidates(
    query: str = "",
    providers: Optional[list[str]] = None,
    per_provider: Optional[int] = None,
) -> CandidateSearchResult:
    """Aday tabloları bulur, filtreler ve puanlar."""
    cfg = load_config().search
    providers = providers or cfg.providers
    per_provider = per_provider or cfg.per_provider_fetch

    auto_topic = not query.strip()
    effective_query = query.strip() or pick_auto_topic()

    result = CandidateSearchResult(
        query=effective_query,
        auto_topic=auto_topic,
        providers_used=list(providers),
    )

    raw: list[ArtworkCandidate] = []
    for provider_id in providers:
        try:
            provider = get_provider(provider_id)
        except ValueError as exc:
            result.errors.append(str(exc))
            continue
        try:
            found, stats = provider.search(effective_query, per_provider)
        except Exception as exc:  # noqa: BLE001 - bir sağlayıcı diğerlerini düşürmemeli
            result.errors.append(f"{provider_id}: {type(exc).__name__}: {exc}")
            result.provider_stats[provider_id] = {"provider": provider_id, "errors": [str(exc)]}
            continue
        result.provider_stats[provider_id] = stats
        result.errors.extend(stats.get("errors", []))
        raw.extend(found)

    unique = _dedupe(raw)
    accepted, rejected = apply_eligibility(unique)

    result.candidates = rank_candidates(accepted, effective_query)
    result.rejected = rejected
    return result
