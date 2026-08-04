"""Aday tablo arama orkestrasyonu.

Akış: sağlayıcılardan ham aday topla -> tekilleştir -> lisans ve çözünürlük
filtresi uygula -> puanla -> CandidateSearchResult döndür.

Bir sağlayıcı çökerse diğerleri çalışmaya devam eder; hata `errors` alanına
yazılır ve UI'da gösterilir.
"""

from __future__ import annotations

import json
import random
import re
from typing import Optional

from tablo.config import load_config
from tablo.models import ArtworkCandidate, CandidateSearchResult, slugify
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


def used_topic_slugs() -> set[str]:
    """Daha önce üretilmiş projelerin slug'ları.

    `TabloProjectManager` import edilmiyor: proje klasörünü okumak yeterli ve
    bu modülü ses/render katmanlarına bağlamamak daha temiz.
    """
    projects_dir = load_config().paths.projects_dir
    try:
        return {path.name for path in projects_dir.iterdir() if path.is_dir()}
    except (OSError, AttributeError):  # klasör yoksa "hiç üretilmemiş" demektir
        return set()


def used_artwork_ids(exclude_slug: str = "") -> set[str]:
    """Daha önce videosu üretilmiş eserlerin kimlikleri.

    Asıl özgünlük ölçütü konu değil ESERDİR: iki farklı sorgu aynı tabloyu
    bulabilir ("judith beheading holofernes" ve "biblical judgement scene"
    ikisi de aynı Artemisia'ya çıkabilir). Konu süzgeci bunu yakalayamaz.

    `exclude_slug` verilen proje sayılmaz; bir projeyi baştan üretirken kendi
    eserinin "kullanılmış" görünmesi gerekmiyor.
    """
    projects_dir = load_config().paths.projects_dir
    used: set[str] = set()
    try:
        files = sorted(projects_dir.glob("*/project.json"))
    except (OSError, AttributeError):
        return used
    for path in files:
        if exclude_slug and path.parent.name == exclude_slug:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # bozuk proje dosyası üretimi durdurmamalı
            continue
        artwork = data.get("selected_artwork") or {}
        source_id = artwork.get("source_id")
        if source_id:
            used.add(str(source_id))
    return used


def _topic_is_used(topic: str, used_slugs: set[str]) -> bool:
    """Konu daha önce üretilmiş mi?

    Birebir eşleşme yetmiyor: `judith beheading holofernes betrayal` konusunun
    slug'ı, mevcut `judith-beheading-holofernes` projesinden farklı. Biri
    diğerinin öneki ise aynı konu sayılır.
    """
    slug = slugify(topic)
    return any(
        slug == used or slug.startswith(f"{used}-") or used.startswith(f"{slug}-")
        for used in used_slugs
    )


def pick_auto_topic(seed: Optional[int] = None, *, avoid_used: bool = True) -> str:
    """Kullanıcı konu girmediğinde anlatılmaya değer bir tema seçer.

    Daha önce kullanılmış konular elenir. Düz `random.choice` aynı konuyu
    tekrar seçebiliyordu; proje slug'ı `slugify(konu)` olduğu için sistem
    sessizce `judith-beheading-holofernes-2` üretip aynı tabloyu ikinci kez
    anlatıyordu.

    Hepsi kullanılmışsa liste tükenmiş demektir; o durumda tekrar izin verilir
    (üretimi tamamen durdurmak daha kötü bir davranış olurdu).
    """
    topics = list(load_config().auto_topics)
    if not topics:
        raise ValueError("auto_topics listesi boş; config.toml'a konu ekleyin")

    if avoid_used:
        used = used_topic_slugs()
        fresh = [topic for topic in topics if not _topic_is_used(topic, used)]
        if fresh:
            topics = fresh

    return random.Random(seed).choice(topics)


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
