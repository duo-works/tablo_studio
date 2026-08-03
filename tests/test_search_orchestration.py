"""Arama orkestrasyonu testleri: tekilleştirme, hata dayanıklılığı, sıralama."""

from __future__ import annotations

import pytest

from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.research import artwork_search
from tablo.research.artwork_search import search_candidates

PD = LicenseInfo(is_public_domain=True, license_name="CC0 1.0 (Public Domain)", evidence="test")


def cand(source_id, title="The Battle of Waterloo", artist="David", provider="met", width=3000, height=3500, tags=None):
    return ArtworkCandidate(
        source_id=source_id,
        provider=provider,
        object_id=source_id.split(":")[1],
        title=title,
        artist=artist,
        tags=tags or ["battle", "soldiers", "crowd"],
        image=ImageInfo(url="https://example.com/a.jpg", width=width, height=height),
        license=PD,
    )


class FakeProvider:
    """Ağa çıkmadan sağlayıcı davranışını taklit eder."""

    def __init__(self, provider_id, candidates=None, raises=None):
        self.id = provider_id
        self._candidates = candidates or []
        self._raises = raises

    def search(self, query, limit):
        if self._raises:
            raise self._raises
        return list(self._candidates), {"provider": self.id, "parsed": len(self._candidates), "errors": []}


@pytest.fixture
def fake_registry(monkeypatch):
    registry = {}

    def fake_get_provider(provider_id):
        if provider_id not in registry:
            raise ValueError(f"Bilinmeyen sağlayıcı: {provider_id}")
        return registry[provider_id]

    monkeypatch.setattr(artwork_search, "get_provider", fake_get_provider)
    return registry


def test_duplicate_source_id_removed(fake_registry):
    fake_registry["met"] = FakeProvider("met", [cand("met:1"), cand("met:1")])
    result = search_candidates("battle", providers=["met"])
    assert len(result.candidates) == 1


def test_same_artwork_across_museums_deduped(fake_registry):
    """Aynı eser iki müzede kayıtlıysa bir kez gösterilmeli."""
    fake_registry["met"] = FakeProvider("met", [cand("met:1", title="The Battle", artist="David")])
    fake_registry["artic"] = FakeProvider(
        "artic", [cand("artic:9", title="the  battle!", artist="David", provider="artic")]
    )
    result = search_candidates("battle", providers=["met", "artic"])
    assert len(result.candidates) == 1


def test_low_resolution_filtered_into_rejected(fake_registry):
    fake_registry["met"] = FakeProvider(
        "met",
        [cand("met:1", title="The Battle"), cand("met:2", title="Küçük Eser", width=400, height=400)],
    )
    result = search_candidates("battle", providers=["met"])
    assert [c.source_id for c in result.candidates] == ["met:1"]
    assert [c.source_id for c in result.rejected] == ["met:2"]
    assert result.rejected[0].rejected_reasons


def test_dedupe_keeps_highest_resolution_copy(fake_registry):
    """Aynı eserin düşük çözünürlüklü kopyası, kullanılabilir kopyayı elememeli."""
    fake_registry["met"] = FakeProvider("met", [cand("met:1", width=500, height=600)])
    fake_registry["artic"] = FakeProvider(
        "artic", [cand("artic:9", provider="artic", width=4000, height=5000)]
    )
    result = search_candidates("battle", providers=["met", "artic"])
    assert [c.source_id for c in result.candidates] == ["artic:9"]
    assert result.rejected == []


def test_provider_failure_does_not_break_others(fake_registry):
    """Bir müze API'si çökerse diğerinden aday gelmeye devam etmeli."""
    fake_registry["met"] = FakeProvider("met", raises=RuntimeError("Met kapalı"))
    fake_registry["artic"] = FakeProvider("artic", [cand("artic:1", provider="artic")])
    result = search_candidates("battle", providers=["met", "artic"])
    assert len(result.candidates) == 1
    assert any("Met kapalı" in e for e in result.errors)


def test_unknown_provider_reported_not_raised(fake_registry):
    fake_registry["met"] = FakeProvider("met", [cand("met:1")])
    result = search_candidates("battle", providers=["met", "hayali_muze"])
    assert len(result.candidates) == 1
    assert any("hayali_muze" in e for e in result.errors)


def test_empty_query_triggers_auto_topic(fake_registry):
    fake_registry["met"] = FakeProvider("met", [cand("met:1")])
    result = search_candidates("", providers=["met"])
    assert result.auto_topic is True
    assert result.query  # otomatik konu seçilmiş olmalı


def test_top_returns_only_eligible_sorted(fake_registry):
    fake_registry["met"] = FakeProvider(
        "met",
        [
            cand("met:1", title="Portrait of a Man", tags=["portrait"]),
            cand("met:2", title="The Battle of the Gladiators", tags=["battle", "gladiator", "crowd", "roman", "arena"]),
        ],
    )
    result = search_candidates("battle", providers=["met"])
    top = result.top(5)
    assert top[0].source_id == "met:2"
    assert all(c.is_eligible for c in top)


def test_top_limits_to_requested_count(fake_registry):
    fake_registry["met"] = FakeProvider("met", [cand(f"met:{i}", title=f"Battle {i}") for i in range(1, 11)])
    result = search_candidates("battle", providers=["met"])
    assert len(result.candidates) == 10
    assert len(result.top(5)) == 5
