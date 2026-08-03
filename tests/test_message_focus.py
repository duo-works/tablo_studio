"""Mesaj taşıyan eserlerin öne çıkması ve künye bilgisinin senaryoya girmemesi."""

from __future__ import annotations

from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.research.artwork_ranker import score_candidate
from tablo.research_models import Fact
from tablo.script.prompt_builder import format_facts_block, is_provenance_fact


def candidate(title: str, description: str = "", tags: list[str] | None = None) -> ArtworkCandidate:
    return ArtworkCandidate(
        source_id="artic:1",
        object_id="1",
        provider="artic",
        title=title,
        artist="Bir Ressam",
        date_text="1620",
        museum="Test Müzesi",
        description=description,
        tags=tags or [],
        image=ImageInfo(url="https://example.invalid/a.jpg", width=3000, height=2400),
        license=LicenseInfo(is_public_domain=True, license_name="CC0"),
    )


# ------------------------------------------------------------------ puanlama


def test_message_bearing_work_outranks_a_mere_event() -> None:
    """Puslu bir deniz manzarası, insanı anlatan bir tabloyla aynı puanı alıyordu."""
    message = candidate(
        "Judith Beheading Holofernes",
        "A scene of betrayal and murder; two figures and a severed head.",
    )
    event = candidate(
        "Shipwreck in a Storm",
        "A seascape showing a storm and a sinking vessel off the coast.",
    )
    assert score_candidate(message).total > score_candidate(event).total


def test_figureless_seascape_is_penalised() -> None:
    seascape = candidate(
        "Marine View of the Coast",
        "A seascape at sunset; a view of the harbour.",
    )
    assert score_candidate(seascape).penalties <= -16.0


def test_crowd_scene_escapes_the_figureless_penalty() -> None:
    """Ceza manzara türüne değil, anlatacak insan bulunmamasına verilmeli."""
    peopled = candidate(
        "Landscape with a Village Feast",
        "A crowd of peasants, a group of figures dancing at a wedding.",
    )
    lonely = candidate("Landscape at Dawn", "A quiet landscape, a view of hills.")
    assert score_candidate(peopled).penalties > score_candidate(lonely).penalties


def test_work_without_any_message_signal_loses_points() -> None:
    plain = candidate("Study of a Vase", "A study of a vase with fruit.")
    assert score_candidate(plain).penalties < 0


# ------------------------------------------------------------- künye bilgisi


def test_acquisition_facts_are_recognised() -> None:
    assert is_provenance_fact("Tablo 1922'de Chicago Sanat Enstitüsü tarafından satın alındı.")
    assert is_provenance_fact("İlk kez 1838'de Londra'da sergilendi.")
    assert is_provenance_fact("The painting was acquired by the museum in 1922.")


def test_meaningful_facts_are_not_mistaken_for_provenance() -> None:
    assert not is_provenance_fact("Judith, Holofernes'in başını keserken resmedilmiştir.")
    assert not is_provenance_fact("Ressam kendi yüzünü kalabalığın içine gizledi.")


def test_provenance_facts_are_kept_out_of_the_prompt() -> None:
    """Prompt'ta yasaklamak yetmiyordu; model önüne konan bilgiyi kullanıyor."""
    facts = [
        Fact(
            id="fact_1",
            text="Tablo 1922'de müze tarafından satın alındı.",
            claim_type="fact",
            evidence_ids=["src_1"],
        ),
        Fact(
            id="fact_2",
            text="Judith, düşman komutanını kendi çadırında öldürür.",
            claim_type="fact",
            evidence_ids=["src_1"],
        ),
    ]
    block = format_facts_block(facts)
    assert "satın alındı" not in block
    assert "kendi çadırında" in block


def test_prompt_keeps_facts_when_all_of_them_look_like_provenance() -> None:
    """Bilgisiz kalmaktansa künye bilgisiyle devam etmek yeğdir."""
    facts = [
        Fact(
            id="fact_1",
            text="Eser 1901'de koleksiyonuna katıldı.",
            claim_type="fact",
            evidence_ids=["src_1"],
        )
    ]
    assert "1901" in format_facts_block(facts)
