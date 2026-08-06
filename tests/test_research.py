"""Araştırma sistemi testleri: kaynak doğrulama, bilgi denetimi, not üretimi."""

from __future__ import annotations

import pytest

from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.research.fact_checker import (
    evidence_coverage,
    filter_valid_facts,
    validate_fact,
)
from tablo.research.research_service import (
    ResearchService,
    build_research_notes,
    build_research_prompt,
    parse_facts,
)
from tablo.research.source_collector import SourceCollector, _title_similarity
from tablo.research_models import Fact, Source, SourcePack

PD = LicenseInfo(is_public_domain=True, license_name="CC0 1.0 (Public Domain)", evidence="test")


def make_candidate() -> ArtworkCandidate:
    return ArtworkCandidate(
        source_id="met:12345",
        provider="met",
        object_id="12345",
        title="Pollice Verso",
        artist="Jean-Léon Gérôme",
        date_text="1872",
        museum="The Metropolitan Museum of Art",
        source_url="https://example.com/art/12345",
        description="Painting",
        tags=["gladiator", "arena", "roman"],
        image=ImageInfo(url="https://example.com/a.jpg", width=3000, height=3500),
        license=PD,
    )


def make_pack() -> SourcePack:
    return SourcePack(
        artwork_id="met:12345",
        sources=[
            Source(source_id="met:12345", type="museum_api", title="Pollice Verso",
                   publisher="The Met", excerpt="Eser: Pollice Verso\nRessam: Gérôme"),
            Source(source_id="wikipedia:Pollice_Verso", type="wikipedia", title="Pollice Verso",
                   publisher="Wikipedia", excerpt="Pollice Verso is an 1872 painting..."),
        ],
    )


# ========================= Kaynak toplama ===================================


def test_title_similarity_rejects_artist_page():
    """Wikipedia sık sık eser yerine ressam sayfası döndürüyor."""
    assert _title_similarity("Pollice Verso", "Pollice Verso (Gérôme)") > 0.6
    assert _title_similarity("Pollice Verso", "Jean-Léon Gérôme") < 0.4
    assert _title_similarity("", "herhangi") == 0.0


def test_title_similarity_not_broken_by_accents():
    """Aksanlı harfler kelimeleri parçalayıp benzerliği düşürmemeli."""
    # "Gérôme" tek kelime sayılmalı, "g r me" olarak üçe bölünmemeli.
    assert _title_similarity("Gérôme", "Gérôme") == 1.0
    assert _title_similarity("Çıplak Maja", "Çıplak Maja") == 1.0
    # Aksanlı ve aksansız yazım farklı kelimelerdir; bu beklenen davranış.
    assert _title_similarity("Pollice Verso", "Pollice Verso") == 1.0


def test_wikipedia_queries_go_from_broad_to_narrow():
    """Tam ressam adı eklemek aramayı fazla daraltıp eseri kaçırıyordu."""
    queries = SourceCollector.build_search_queries(make_candidate())
    assert queries[0] == "Pollice Verso", "İlk sorgu yalnız başlık olmalı"
    assert "Pollice Verso Gérôme" in queries, "Soyadıyla arama da denenmeli"
    # Turner örneğinde tam ad ("Joseph Mallord William Turner") sonuç vermiyordu.
    assert len(queries) >= 2


def test_wikipedia_queries_skip_surname_already_in_title():
    candidate = make_candidate()
    candidate.title = "Portrait by Gérôme"
    candidate.artist = "Jean-Léon Gérôme"
    queries = SourceCollector.build_search_queries(candidate)
    assert queries.count("Portrait by Gérôme Gérôme") == 0


def test_wikipedia_queries_empty_without_title():
    candidate = make_candidate()
    candidate.title = ""
    assert SourceCollector.build_search_queries(candidate) == []


def test_museum_source_always_created():
    pack = SourcePack(artwork_id="met:12345")
    source = SourceCollector()._museum_source(make_candidate())
    assert source.source_id == "met:12345"
    assert source.type == "museum_api"
    assert "Pollice Verso" in source.excerpt
    assert "Gérôme" in source.excerpt
    assert source.is_usable


def test_source_pack_usable_filters_empty_excerpts():
    pack = SourcePack(
        artwork_id="x",
        sources=[
            Source(source_id="a:1", type="wikipedia", excerpt="dolu"),
            Source(source_id="b:2", type="wikidata", excerpt="   "),
        ],
    )
    assert [s.source_id for s in pack.usable] == ["a:1"]
    assert pack.get("a:1") is not None
    assert pack.get("yok") is None


# ======================== Bilgi doğrulama ===================================


def test_fact_requires_evidence_when_type_is_fact():
    with pytest.raises(ValueError, match="kaynaksız olamaz"):
        Fact(id="fact_001", claim_type="fact", text="1872'de yapıldı", evidence_ids=[])


def test_visual_observation_needs_no_evidence():
    fact = Fact(id="fact_001", claim_type="visual_observation", text="Yerde bir figür yatıyor")
    assert fact.evidence_ids == []


def test_unknown_evidence_id_rejected():
    """LLM kaynak kimliği uydurabiliyor; pakete karşı denetlenmeli."""
    pack = make_pack()
    fact = Fact(id="fact_001", claim_type="fact", text="x", evidence_ids=["uydurma:999"])
    problems = validate_fact(fact, pack)
    assert any("Bilinmeyen kaynak kimliği" in p for p in problems)


def test_disputed_fact_must_be_hedged():
    pack = make_pack()
    blunt = Fact(id="fact_001", claim_type="fact", text="Başparmak aşağı ölüm demekti",
                 evidence_ids=["met:12345"], disputed=True)
    problems = validate_fact(blunt, pack)
    assert any("kesin gerçek gibi" in p for p in problems)

    hedged = Fact(id="fact_002", claim_type="fact",
                  text="Yaygın inanışa göre başparmak aşağı ölüm demekti",
                  evidence_ids=["met:12345"], disputed=True)
    assert validate_fact(hedged, pack) == []


def test_interpretation_cannot_be_high_confidence():
    pack = make_pack()
    fact = Fact(id="fact_001", claim_type="interpretation",
                text="Ressam şiddeti eleştiriyor", confidence="high")
    assert any("high" in p for p in validate_fact(fact, pack))


def test_filter_valid_facts_drops_and_reports():
    pack = make_pack()
    good = Fact(id="fact_001", claim_type="fact", text="1872 yapımı", evidence_ids=["met:12345"])
    bad = Fact(id="fact_002", claim_type="fact", text="x", evidence_ids=["hayali:1"])
    accepted, warnings = filter_valid_facts([good, bad], pack)
    assert [f.id for f in accepted] == ["fact_001"]
    assert any("fact_002 elendi" in w for w in warnings)


def test_evidence_coverage_counts_usage():
    pack = make_pack()
    facts = [
        Fact(id="f1", claim_type="fact", text="a", evidence_ids=["met:12345"]),
        Fact(id="f2", claim_type="fact", text="b", evidence_ids=["met:12345", "wikipedia:Pollice_Verso"]),
    ]
    coverage = evidence_coverage(facts, pack)
    assert coverage["met:12345"] == 2
    assert coverage["wikipedia:Pollice_Verso"] == 1


# ======================== LLM cevabı ayrıştırma ==============================


def test_parse_facts_from_dict():
    facts, warnings = parse_facts({
        "facts": [
            {"id": "fact_001", "claim_type": "visual_observation", "text": "Bir figür"},
            {"claim_type": "fact", "text": "1872", "evidence_ids": ["met:1"]},
        ]
    })
    assert len(facts) == 2
    assert facts[1].id == "fact_002"  # id yoksa otomatik atanır
    assert warnings == []


def test_parse_facts_accepts_bare_list():
    facts, _ = parse_facts([{"claim_type": "visual_observation", "text": "Bir figür"}])
    assert len(facts) == 1


def test_parse_facts_isolates_broken_entries():
    """Tek bozuk kayıt tüm araştırmayı düşürmemeli."""
    facts, warnings = parse_facts({
        "facts": [
            {"id": "ok", "claim_type": "visual_observation", "text": "geçerli"},
            {"id": "bozuk", "claim_type": "fact", "text": "kaynaksız", "evidence_ids": []},
            "bu bir sözlük değil",
        ]
    })
    assert [f.id for f in facts] == ["ok"]
    assert len(warnings) == 2


def test_parse_facts_raises_without_facts_key():
    with pytest.raises(ValueError, match="'facts' listesi"):
        parse_facts({"baska": []})


# =========================== Prompt ve notlar ================================


@pytest.mark.parametrize(
    "language,uydurma_yasagi,kaynak_basligi",
    [
        ("tr", "Kendi hafızandan", "KAYNAK [met:12345]"),
        ("en", "your own memory", "SOURCE [met:12345]"),
    ],
)
def test_research_prompt_lists_only_real_source_ids(
    language, uydurma_yasagi, kaynak_basligi
):
    """Kaynak kimlikleri ve "uydurma" yasağı her iki dilde de prompt'ta olmalı.

    Dil parametreli: varsayılan İngilizceye geçince Türkçe ifade arayan tek
    satırlık bir assert testi düşürmüştü. Asıl güvence dile bağlı değil —
    modele SADECE gerçek kimlikler verilmesi ve hafızadan bilgi eklemesinin
    yasaklanması.
    """
    prompt = build_research_prompt(make_candidate(), make_pack(), language=language)
    assert '"met:12345"' in prompt
    assert '"wikipedia:Pollice_Verso"' in prompt
    assert uydurma_yasagi in prompt
    assert kaynak_basligi in prompt


def test_research_notes_are_readable_markdown():
    pack = make_pack()
    facts = [
        Fact(id="fact_001", claim_type="fact", text="1872 yapımı", evidence_ids=["met:12345"]),
        Fact(id="fact_002", claim_type="visual_observation", text="Yerde bir figür var"),
        Fact(id="fact_003", claim_type="interpretation", text="Şiddet eleştirisi olabilir",
             confidence="low"),
    ]
    notes = build_research_notes(make_candidate(), pack, facts, ["fact_009 elendi: kaynaksız"])

    assert notes.startswith("# Pollice Verso")
    assert "## Kaynaklar" in notes
    assert "## Doğrulanmış bilgiler" in notes
    assert "## Görsel gözlemler" in notes
    assert "## Yorumlar" in notes
    assert "## Elenen bilgiler" in notes
    assert "`met:12345`" in notes


def test_research_notes_marks_disputed_facts():
    pack = make_pack()
    facts = [Fact(id="fact_001", claim_type="fact",
                  text="Yaygın inanışa göre böyleydi", evidence_ids=["met:12345"], disputed=True)]
    notes = build_research_notes(make_candidate(), pack, facts, [])
    assert "tartışmalı" in notes


# ====================== Servis (sahte LLM ile) ==============================


class FakeAdapter:
    provider_name = "sahte"

    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    def complete_json(self, prompt, retries=2):
        self.prompts.append(prompt)
        return self.payload


class FakeCollector:
    def __init__(self, pack):
        self.pack = pack

    def collect(self, candidate):
        return self.pack


def test_research_service_produces_validated_result():
    pack = make_pack()
    adapter = FakeAdapter({
        "facts": [
            {"id": "fact_001", "claim_type": "fact", "text": "1872 yapımı",
             "evidence_ids": ["met:12345"], "confidence": "high"},
            {"id": "fact_002", "claim_type": "fact", "text": "uydurma kaynak",
             "evidence_ids": ["hayali:1"]},
        ]
    })
    service = ResearchService(adapter=adapter, collector=FakeCollector(pack))
    returned_pack, result = service.research(make_candidate())

    assert returned_pack is pack
    assert [f.id for f in result.facts] == ["fact_001"]
    assert any("fact_002 elendi" in w for w in result.warnings)
    assert result.llm_provider == "sahte"
    assert result.notes.startswith("# Pollice Verso")


def test_research_service_refuses_without_sources():
    empty = SourcePack(artwork_id="met:1")
    service = ResearchService(adapter=FakeAdapter({}), collector=FakeCollector(empty))
    with pytest.raises(ValueError, match="kullanılabilir kaynak bulunamadı"):
        service.research(make_candidate())
