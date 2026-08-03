"""Storyboard üretimi ve doğrulama testleri."""

from __future__ import annotations

import pytest

from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.research_models import Crop, Fact, Scene, Source, SourcePack, Storyboard
from tablo.script.prompt_builder import build_storyboard_prompt, format_facts_block
from tablo.script.storyboard_generator import (
    StoryboardError,
    StoryboardGenerator,
    parse_storyboard,
)
from tablo.script.validators import estimate_duration, validate_storyboard

PD = LicenseInfo(is_public_domain=True, license_name="CC0 1.0 (Public Domain)", evidence="t")


def make_candidate() -> ArtworkCandidate:
    return ArtworkCandidate(
        source_id="met:12345", provider="met", object_id="12345",
        title="Pollice Verso", artist="Gérôme", date_text="1872",
        museum="The Met", image=ImageInfo(url="https://x/y.jpg", width=3000, height=3500),
        license=PD,
    )


def make_pack() -> SourcePack:
    return SourcePack(
        artwork_id="met:12345",
        sources=[
            Source(source_id="met:12345", type="museum_api", excerpt="müze kaydı"),
            Source(source_id="wikipedia:Pollice_Verso", type="wikipedia", excerpt="wiki metni"),
        ],
    )


def make_scene(order: int, narration: str = "", **kw) -> Scene:
    return Scene(
        scene_id=f"scene_{order:03d}",
        order=order,
        narration=narration or f"Bu {order}. sahnenin anlatım metnidir ve yeterince uzundur.",
        **kw,
    )


def make_storyboard(scene_count: int = 9, duration: int = 60, **kw) -> Storyboard:
    return Storyboard(
        title="Test",
        artwork_id="met:12345",
        target_duration_seconds=duration,
        scenes=[make_scene(i) for i in range(1, scene_count + 1)],
        **kw,
    )


# ============================== Crop modeli =================================


def test_crop_accepts_valid_normalized_values():
    crop = Crop(x=0.1, y=0.2, width=0.5, height=0.6)
    assert crop.x == 0.1


@pytest.mark.parametrize(
    "kwargs,message",
    [
        ({"x": -0.1, "y": 0.0, "width": 0.5, "height": 0.5}, "0-1 aralığında"),
        ({"x": 0.0, "y": 1.5, "width": 0.5, "height": 0.5}, "0-1 aralığında"),
        ({"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.5}, "sıfırdan büyük"),
        ({"x": 0.7, "y": 0.0, "width": 0.5, "height": 0.5}, "dışına taşıyor"),
        ({"x": 0.0, "y": 0.8, "width": 0.5, "height": 0.5}, "dışına taşıyor"),
    ],
)
def test_crop_rejects_invalid_values(kwargs, message):
    with pytest.raises(ValueError, match=message):
        Crop(**kwargs)


# =============================== Sahne ======================================


def test_scene_with_historical_claim_requires_evidence():
    with pytest.raises(ValueError, match="kaynaksız olamaz"):
        Scene(scene_id="scene_001", order=1, narration="1872'de yapıldı", claim_type="fact")


def test_visual_scene_needs_only_region():
    scene = Scene(scene_id="scene_001", order=1, narration="Yerde bir figür var",
                  claim_type="visual_observation", region_id="region_03")
    assert scene.evidence_ids == []
    assert scene.region_id == "region_03"


def test_scene_rejects_empty_narration():
    with pytest.raises(ValueError, match="boş olamaz"):
        Scene(scene_id="scene_001", order=1, narration="   ")


def test_camera_defaults_to_start_crop_to_end_crop():
    assert make_scene(1).camera.motion == "start_crop_to_end_crop"


# ============================ Doğrulama =====================================


def test_valid_storyboard_passes():
    errors, _ = validate_storyboard(make_storyboard(), make_pack())
    assert errors == []


def test_too_few_scenes_is_error():
    errors, _ = validate_storyboard(make_storyboard(scene_count=4), make_pack())
    assert any("Sahne sayısı yetersiz" in e for e in errors)


def test_too_many_scenes_is_warning_not_error():
    errors, warnings = validate_storyboard(make_storyboard(scene_count=15), make_pack())
    assert not any("Sahne sayısı" in e for e in errors)
    assert any("Sahne sayısı fazla" in w for w in warnings)


def test_duplicate_narration_is_error():
    board = make_storyboard(scene_count=8)
    board.scenes[2].narration = board.scenes[1].narration
    errors, _ = validate_storyboard(board, make_pack())
    assert any("tekrar ediyor" in e for e in errors)


def test_unknown_evidence_id_is_error():
    board = make_storyboard()
    board.scenes[0].claim_type = "fact"
    board.scenes[0].evidence_ids = ["uydurma:1"]
    errors, _ = validate_storyboard(board, make_pack())
    assert any("Bilinmeyen kaynak kimliği" in e for e in errors)


def test_known_evidence_id_passes():
    board = make_storyboard()
    board.scenes[0].claim_type = "fact"
    board.scenes[0].evidence_ids = ["wikipedia:Pollice_Verso"]
    errors, _ = validate_storyboard(board, make_pack())
    assert errors == []


def test_broken_order_numbering_is_error():
    board = make_storyboard(scene_count=8)
    board.scenes[3].order = 99
    errors, _ = validate_storyboard(board, make_pack())
    assert any("sıra numaraları" in e for e in errors)


def test_duplicate_scene_ids_is_error():
    board = make_storyboard(scene_count=8)
    board.scenes[2].scene_id = board.scenes[1].scene_id
    errors, _ = validate_storyboard(board, make_pack())
    assert any("scene_id" in e for e in errors)


def test_empty_storyboard_is_error():
    board = Storyboard(title="x", artwork_id="met:1", scenes=[])
    errors, _ = validate_storyboard(board, make_pack())
    assert any("hiç sahne" in e for e in errors)


def test_short_script_warns_about_duration():
    board = make_storyboard(scene_count=7, duration=90)
    for scene in board.scenes:
        scene.narration = "Kısa."
    _, warnings = validate_storyboard(board, make_pack())
    assert any("hedeften kısa" in w for w in warnings)


def test_long_script_warns_about_duration():
    board = make_storyboard(scene_count=8, duration=45)
    for scene in board.scenes:
        scene.narration = "Çok uzun bir anlatım metni. " * 12
    _, warnings = validate_storyboard(board, make_pack())
    assert any("hedeften uzun" in w for w in warnings)


def test_long_opening_scene_warns():
    board = make_storyboard()
    board.scenes[0].narration = "Bu açılış cümlesi gereğinden çok daha uzun yazılmıştır. " * 3
    _, warnings = validate_storyboard(board, make_pack())
    assert any("İlk sahne uzun" in w for w in warnings)


def test_estimate_duration():
    assert estimate_duration("a" * 140) == 10.0
    assert estimate_duration("") == 0.0


# ========================= Cevap ayrıştırma =================================


def test_parse_storyboard_assigns_missing_ids_and_orders():
    payload = {
        "title": "Başparmakların Ardındaki Gerçek",
        "scenes": [
            {"narration": "Bu adam birazdan ölecek."},
            {"narration": "Ama kaderini o belirlemiyor."},
        ],
    }
    board, warnings = parse_storyboard(payload, make_candidate(), 60)
    assert board.title == "Başparmakların Ardındaki Gerçek"
    assert [s.scene_id for s in board.scenes] == ["scene_001", "scene_002"]
    assert [s.order for s in board.scenes] == [1, 2]
    assert warnings == []


def test_parse_storyboard_renumbers_after_dropping_broken_scene():
    """Bozuk sahne atılınca sıra numaralarında boşluk kalmamalı."""
    payload = {
        "scenes": [
            {"narration": "birinci"},
            {"narration": "kaynaksız iddia", "claim_type": "fact", "evidence_ids": []},
            {"narration": "üçüncü"},
        ]
    }
    board, warnings = parse_storyboard(payload, make_candidate(), 60)
    assert [s.order for s in board.scenes] == [1, 2]
    assert [s.narration for s in board.scenes] == ["birinci", "üçüncü"]
    assert len(warnings) == 1


def test_parse_storyboard_raises_without_scenes():
    with pytest.raises(StoryboardError, match="'scenes' listesi"):
        parse_storyboard({"title": "x"}, make_candidate(), 60)


def test_parse_storyboard_raises_when_all_scenes_broken():
    payload = {"scenes": [{"narration": ""}, {"narration": "   "}]}
    with pytest.raises(StoryboardError, match="Hiçbir sahne"):
        parse_storyboard(payload, make_candidate(), 60)


def test_full_script_joins_scenes_in_order():
    board = Storyboard(title="x", artwork_id="met:1", scenes=[
        make_scene(2, "ikinci"), make_scene(1, "birinci"), make_scene(3, "üçüncü"),
    ])
    assert board.full_script == "birinci\nikinci\nüçüncü"


def test_total_duration_none_until_audio_measured():
    board = make_storyboard()
    assert board.total_duration is None
    for scene in board.scenes:
        scene.audio_duration = 5.0
    assert board.total_duration == 45.0


# =============================== Prompt =====================================


def test_storyboard_prompt_includes_facts_and_valid_ids():
    facts = [Fact(id="fact_001", claim_type="fact", text="1872 yapımı",
                  evidence_ids=["met:12345"])]
    prompt = build_storyboard_prompt(make_candidate(), facts, make_pack(), 60)
    assert "fact_001" in prompt
    assert '"met:12345"' in prompt
    assert "60 saniyelik" in prompt
    # "fact" hâlâ kaynak istiyor...
    assert "evidence_ids ZORUNLU" in prompt


def test_storyboard_prompt_allows_legends_and_asks_for_a_storyteller_tone() -> None:
    """Anlatım kuru bilgi aktarımı değil, hikâye olmalı; efsane/rivayet serbest
    ama "Rivayete göre" gibi bir ifadeyle yumuşatılmalı."""
    prompt = build_storyboard_prompt(make_candidate(), [], make_pack(), 60)

    assert "hikâye" in prompt.lower() or "hikaye" in prompt.lower()
    assert "legend" in prompt
    assert "Rivayete göre" in prompt
    assert "Kaynak GEREKMEZ" in prompt
    # Eski katı kural kalkmalı: model kendi bilgisinden efsane getirebilmeli.
    assert "Kendi hafızandan bilgi ekleme" not in prompt


def test_legend_scene_needs_no_source_but_must_be_hedged() -> None:
    """Efsane serbest; tek şart düz iddia kılığına girmemesi."""
    board = make_storyboard()
    board.scenes[2] = make_scene(
        3,
        "Ressamın bu tabloyu bir gecede bitirdiği söylenir.",
        claim_type="legend",
    )

    errors, warnings = validate_storyboard(board, make_pack())

    assert errors == []
    assert not any("scene_003" in w for w in warnings)


def test_unhedged_legend_is_warned_not_rejected() -> None:
    board = make_storyboard()
    board.scenes[2] = make_scene(
        3,
        "Ressam bu tabloyu tam olarak bir gecede bitirdi ve ertesi sabah öldü.",
        claim_type="legend",
    )

    errors, warnings = validate_storyboard(board, make_pack())

    # Üretimi durdurmaz; onarım turunda LLM ifadeyi yumuşatsın diye uyarır.
    assert errors == []
    assert any("scene_003" in w and "yumuşatılmamış" in w for w in warnings)


@pytest.mark.parametrize(
    "metin",
    [
        "Rivayete göre model, ressamın komşusuymuş.",
        "Anlatılanlara göre tablo üç kez çalınmış.",
        "Kimilerine göre buradaki yüz ressamın kendisi.",
        "Bu sahnenin gerçekte yaşandığı iddia edilir.",
        "Efsane şöyle der: boya hâlâ ıslakken sergilendi.",
    ],
)
def test_common_turkish_hedges_are_recognised(metin: str) -> None:
    from tablo.research_models import has_legend_marker

    assert has_legend_marker(metin)


def test_plain_assertion_is_not_treated_as_hedged() -> None:
    from tablo.research_models import has_legend_marker

    assert not has_legend_marker("Tablo 1872 yılında Paris'te tamamlandı.")


def test_prompt_scales_scene_count_with_duration():
    facts = []
    pack = make_pack()
    short = build_storyboard_prompt(make_candidate(), facts, pack, 45)
    long = build_storyboard_prompt(make_candidate(), facts, pack, 90)
    assert "7 sahne" in short or "6 sahne" in short
    assert "11 sahne" in long or "12 sahne" in long


def test_format_facts_block_marks_disputed():
    facts = [Fact(id="f1", claim_type="fact", text="Yaygın inanışa göre x",
                  evidence_ids=["met:12345"], disputed=True)]
    assert "[TARTIŞMALI]" in format_facts_block(facts)
    assert format_facts_block([]) == "(doğrulanmış bilgi yok)"


# ======================= Üretici (sahte LLM ile) ============================


class FakeAdapter:
    provider_name = "sahte"

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.prompts = []

    def complete_json(self, prompt, retries=2):
        self.prompts.append(prompt)
        return self.payloads.pop(0)


def valid_payload(scene_count=9):
    return {
        "title": "Test Videosu",
        "scenes": [
            {"scene_id": f"scene_{i:03d}", "order": i,
             "narration": f"Bu {i}. sahnenin anlatımıdır ve yeterince uzun bir cümledir.",
             "claim_type": "visual_observation"}
            for i in range(1, scene_count + 1)
        ],
    }


def test_generator_returns_validated_storyboard():
    generator = StoryboardGenerator(adapter=FakeAdapter([valid_payload()]))
    board, warnings = generator.generate(make_candidate(), [], make_pack(), 60)
    assert len(board.scenes) == 9
    assert board.llm_provider == "sahte"


def test_generator_retries_with_error_feedback():
    """Doğrulama hatası modele geri bildirilmeli."""
    adapter = FakeAdapter([valid_payload(scene_count=3), valid_payload(scene_count=9)])
    generator = StoryboardGenerator(adapter=adapter)
    board, _ = generator.generate(make_candidate(), [], make_pack(), 60)
    assert len(board.scenes) == 9
    assert "ÖNCEKİ CEVABINDA ŞU HATALAR VARDI" in adapter.prompts[1]
    assert "Sahne sayısı yetersiz" in adapter.prompts[1]


def test_generator_raises_after_failed_repair():
    adapter = FakeAdapter([valid_payload(scene_count=3), valid_payload(scene_count=3)])
    generator = StoryboardGenerator(adapter=adapter)
    with pytest.raises(StoryboardError, match="doğrulamadan geçemedi"):
        generator.generate(make_candidate(), [], make_pack(), 60)
