"""Sağlayıcı ayrıştırma ve filtreleme testleri.

Bu testler AĞA ÇIKMAZ; gerçek API cevaplarından alınmış sabit örnekleri
kullanır. Canlı API testi ayrıca tests/test_live_search.py içindedir.
"""

from __future__ import annotations

import pytest

from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.providers.artic import ArticProvider, strip_html
from tablo.providers.base import apply_eligibility, evaluate_eligibility
from tablo.providers.met_museum import MetMuseumProvider

# --- Gerçek Met API cevabından alınmış örnek (objectID 437261) ---------------
MET_SAMPLE = {
    "objectID": 437261,
    "isPublicDomain": True,
    "primaryImage": "https://images.metmuseum.org/CRDImages/ep/original/DT5549.jpg",
    "primaryImageSmall": "https://images.metmuseum.org/CRDImages/ep/web-large/DT5549.jpg",
    "title": "The Penitence of Saint Jerome",
    "artistDisplayName": "Joachim Patinir",
    "objectDate": "ca. 1515",
    "department": "European Paintings",
    "objectURL": "https://www.metmuseum.org/art/collection/search/437261",
    "classification": "Paintings",
    "medium": "Oil on wood",
    "culture": "",
    "creditLine": "Fletcher Fund, 1936",
    "objectName": "Painting, triptych",
    "tags": [
        {"term": "Landscapes"},
        {"term": "Saint Jerome"},
        {"term": "Jesus"},
        {"term": "Baptism of Christ"},
    ],
}

MET_NOT_PD = {**MET_SAMPLE, "objectID": 999001, "isPublicDomain": False}

# --- Gerçek ARTIC API cevabından alınmış örnek (id 29009) -------------------
ARTIC_SAMPLE = {
    "id": 29009,
    "title": "The Gladiator",
    "artist_title": "Domenico Morelli",
    "artist_display": "Domenico Morelli (Italian, 1826–1901)",
    "date_display": "19th century",
    "image_id": "3d73a66a-3cf3-64e0-b98b-e8d7ab1d7f3d",
    "is_public_domain": True,
    "thumbnail": {"width": 1331, "height": 2250, "alt_text": "A work made of oil on panel."},
    "department_title": "Painting and Sculpture of Europe",
    "classification_title": "oil on panel",
    "classification_titles": ["oil on panel", "painting", "european painting"],
    "artwork_type_title": "Painting",
    "medium_display": "Oil on panel",
    "term_titles": ["oil on panel", "warriors", "nineteenth century", "battles"],
    "subject_titles": ["warriors", "sketch", "man", "battles"],
    "style_titles": ["nineteenth century"],
    "description": "<p>A <em>study</em> of a warrior.</p>",
    "place_of_origin": "Italy",
    "credit_line": "Bequest from the Estate of Margaret McLennan Morse",
}

ARTIC_PRINT = {
    **ARTIC_SAMPLE,
    "id": 137059,
    "title": "Three Persons Viewing the Gladiator by Candlelight",
    "artwork_type_title": "Print",
    "classification_title": "mezzotint",
    "classification_titles": ["mezzotint", "print"],
}


def make_candidate(**overrides) -> ArtworkCandidate:
    """Filtre testleri için minimum geçerli aday."""
    base = {
        "source_id": "test:1",
        "provider": "met",
        "object_id": "1",
        "title": "Test",
        "image": ImageInfo(url="https://example.com/a.jpg", width=2000, height=2500),
        "license": LicenseInfo(
            is_public_domain=True, license_name="CC0 1.0 (Public Domain)", evidence="test"
        ),
    }
    base.update(overrides)
    return ArtworkCandidate(**base)


# ============================ Met ayrıştırma ================================


def test_met_response_parsed_into_candidate():
    candidate = MetMuseumProvider().parse_object(MET_SAMPLE)
    assert candidate is not None
    assert candidate.source_id == "met:437261"
    assert candidate.provider == "met"
    assert candidate.title == "The Penitence of Saint Jerome"
    assert candidate.artist == "Joachim Patinir"
    assert candidate.date_text == "ca. 1515"
    assert candidate.image.url.endswith("original/DT5549.jpg")
    assert candidate.image.thumbnail_url.endswith("web-large/DT5549.jpg")
    # Met'in tags alanı sözlük listesidir; düz stringe çevrilmeli.
    assert "Saint Jerome" in candidate.tags
    assert candidate.license.is_public_domain is True
    assert candidate.license.license_name.startswith("CC0")
    assert candidate.license.is_verified is True


def test_met_missing_object_id_returns_none():
    assert MetMuseumProvider().parse_object({"title": "kayıp"}) is None


def test_met_query_param_must_be_last():
    """Met, `q` sonda değilse sorguyu YOK SAYIP jenerik liste döndürüyor.

    Canlı doğrulama: q başta olduğunda 'gladiator' ve 'shipwreck' aramaları
    aynı 37 sonucu veriyordu; q sonda olduğunda sırasıyla 3 ve 14 gerçek sonuç.
    """
    params = MetMuseumProvider.build_search_params("gladiator")
    assert list(params.keys())[-1] == "q", f"q en sonda olmalı, sıra: {list(params)}"
    assert params["q"] == "gladiator"
    assert params["medium"] == "Paintings"

    # Malzeme filtresi kaldırıldığında da kural bozulmamalı.
    without_medium = MetMuseumProvider.build_search_params("gladiator", paintings_only=False)
    assert list(without_medium.keys())[-1] == "q"
    assert "medium" not in without_medium


def test_met_empty_query_gets_default_term():
    params = MetMuseumProvider.build_search_params("")
    assert params["q"] == "painting"
    assert list(params.keys())[-1] == "q"


def test_met_painting_detection():
    provider = MetMuseumProvider()
    assert provider._is_painting(MET_SAMPLE) is True
    assert provider._is_painting({"classification": "Prints", "objectName": "Print"}) is False
    assert provider._is_painting({"classification": "Sculpture"}) is False


# =========================== ARTIC ayrıştırma ===============================


def test_artic_response_parsed_into_candidate():
    candidate = ArticProvider().parse_object(ARTIC_SAMPLE)
    assert candidate is not None
    assert candidate.source_id == "artic:29009"
    assert candidate.title == "The Gladiator"
    assert candidate.artist == "Domenico Morelli"
    # thumbnail.width/height ORİJİNAL görselin boyutudur.
    assert candidate.image.width == 1331
    assert candidate.image.height == 2250
    # IIIF'te keyfi genişlik 403 veriyor; orijinal için full/full kullanılmalı.
    assert candidate.image.url.endswith("/full/full/0/default.jpg")
    assert "3d73a66a" in candidate.image.url
    assert candidate.license.is_verified is True
    # HTML açıklama düz metne çevrilmeli.
    assert candidate.description == "A study of a warrior."
    # Etiketler birleşip tekilleşmeli.
    assert "warriors" in candidate.tags
    assert candidate.tags.count("oil on panel") == 1


def test_artic_filters_non_paintings():
    provider = ArticProvider()
    assert provider._is_painting(ARTIC_SAMPLE) is True
    assert provider._is_painting(ARTIC_PRINT) is False


def test_strip_html():
    assert strip_html("<p>Merhaba <b>d&uuml;nya</b></p>") == "Merhaba dünya"
    assert strip_html("") == ""
    assert strip_html(None) == ""


# ========================= Uygunluk filtreleri ==============================


def test_non_public_domain_is_rejected():
    candidate = MetMuseumProvider().parse_object(MET_NOT_PD)
    candidate.image.width, candidate.image.height = 3000, 3000
    reasons = evaluate_eligibility(candidate)
    assert any("Kamu malı değil" in r for r in reasons)


def test_public_domain_without_license_name_is_rejected():
    candidate = make_candidate(
        license=LicenseInfo(is_public_domain=True, license_name="", evidence="belirsiz")
    )
    reasons = evaluate_eligibility(candidate)
    assert any("Lisans bilgisi doğrulanamadı" in r for r in reasons)


def test_low_resolution_is_rejected():
    candidate = make_candidate(image=ImageInfo(url="https://x/y.jpg", width=800, height=900))
    reasons = evaluate_eligibility(candidate)
    assert any("Çözünürlük yetersiz" in r for r in reasons)


def test_unknown_resolution_is_rejected():
    candidate = make_candidate(image=ImageInfo(url="https://x/y.jpg"))
    reasons = evaluate_eligibility(candidate)
    assert any("çözünürlüğü belirlenemedi" in r for r in reasons)


def test_missing_image_url_is_rejected():
    candidate = make_candidate(image=ImageInfo(url=""))
    reasons = evaluate_eligibility(candidate)
    assert any("görsel adresi yok" in r for r in reasons)


def test_extreme_panorama_is_rejected():
    # 6000x1500 -> oran 4.0, 9:16 kadraja sığdırılamaz.
    candidate = make_candidate(image=ImageInfo(url="https://x/y.jpg", width=6000, height=1500))
    reasons = evaluate_eligibility(candidate)
    assert any("En-boy oranı" in r for r in reasons)


def test_valid_candidate_passes():
    assert evaluate_eligibility(make_candidate()) == []


def test_apply_eligibility_splits_accepted_and_rejected():
    good = make_candidate(source_id="test:good")
    bad = make_candidate(
        source_id="test:bad", image=ImageInfo(url="https://x/y.jpg", width=100, height=100)
    )
    accepted, rejected = apply_eligibility([good, bad])
    assert [c.source_id for c in accepted] == ["test:good"]
    assert [c.source_id for c in rejected] == ["test:bad"]
    assert rejected[0].rejected_reasons  # neden kaydedilmeli
    assert rejected[0].is_eligible is False


@pytest.mark.parametrize(
    "width,height,should_pass",
    [
        (1200, 1700, True),   # her iki eşiği de geçen en küçük tipik boyut (2.04 MP)
        (1199, 3000, False),  # genişlik sınırın altında
        (3000, 1199, False),  # yükseklik sınırın altında
        (4000, 3000, True),
    ],
)
def test_resolution_boundaries(width, height, should_pass):
    candidate = make_candidate(image=ImageInfo(url="https://x/y.jpg", width=width, height=height))
    assert (evaluate_eligibility(candidate) == []) is should_pass


def test_megapixel_gate_rejects_small_square_images():
    """Kenar uzunlukları sınırı geçse bile toplam piksel yetersizse elenir."""
    candidate = make_candidate(image=ImageInfo(url="https://x/y.jpg", width=1200, height=1200))
    reasons = evaluate_eligibility(candidate)
    assert any("Toplam piksel yetersiz" in r for r in reasons)
