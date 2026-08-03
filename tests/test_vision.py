"""Bölge tespiti, yedek mekanizma ve sahne eşleştirme testleri."""

from __future__ import annotations

import json

import pytest

from tablo.research_models import Scene, SourcePack, Storyboard
from tablo.vision.base import VisionNotAvailableError
from tablo.vision.ollama_vision import OllamaVisionProvider, parse_regions
from tablo.vision.region_detector import (
    RegionDetector,
    build_heuristic_regions,
    sanitize_region_set,
)
from tablo.vision.scene_matcher import (
    match_scenes,
    match_scenes_to_regions,
    score_match,
    set_scene_motion,
    set_scene_region,
)
from tablo.vision_models import BBox, Region, RegionSet

IMAGE = (3000, 2400)


# ============================ cevap ayrıştırma ==============================


def test_parse_regions_from_valid_json():
    raw = json.dumps({
        "regions": [
            {"id": "region_01", "label": "yerde yatan figür",
             "bbox": {"x": 0.5, "y": 0.6, "width": 0.3, "height": 0.3},
             "confidence": 0.9, "visible_details": ["kaldırılmış el"]},
        ]
    })
    regions, warnings = parse_regions(raw)
    assert len(regions) == 1
    assert regions[0].label == "yerde yatan figür"
    assert regions[0].visible_details == ["kaldırılmış el"]
    assert warnings == []


def test_parse_regions_assigns_missing_ids():
    raw = json.dumps({"regions": [
        {"label": "a", "bbox": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2}},
        {"label": "b", "bbox": {"x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}},
    ]})
    regions, _ = parse_regions(raw)
    assert [r.id for r in regions] == ["region_01", "region_02"]


def test_parse_regions_rescales_thousand_scale_coordinates():
    """Görme modelleri sık sık 0-1000 ölçeğinde koordinat döndürüyor."""
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "x",
         "bbox": {"x": 520, "y": 580, "width": 380, "height": 340}},
    ]})
    regions, _ = parse_regions(raw)
    assert abs(regions[0].bbox.x - 0.52) < 1e-9
    assert abs(regions[0].bbox.width - 0.38) < 1e-9
    assert any("normalize edildi" in a for a in regions[0].adjustments)


def test_parse_regions_rescales_percent_scale_coordinates():
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "x",
         "bbox": {"x": 52, "y": 58, "width": 38, "height": 34}},
    ]})
    regions, _ = parse_regions(raw)
    assert abs(regions[0].bbox.x - 0.52) < 1e-9


def test_parse_regions_skips_entries_without_bbox():
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "kutusuz"},
        {"id": "region_02", "label": "iyi", "bbox": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2}},
    ]})
    regions, warnings = parse_regions(raw)
    assert [r.id for r in regions] == ["region_02"]
    assert any("bbox yok" in w for w in warnings)


def test_parse_regions_handles_prose_around_json():
    raw = 'İşte bölgeler:\n{"regions": [{"id": "region_01", "label": "a", "bbox": {"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.3}}]}\nUmarım yardımcı olur.'
    regions, _ = parse_regions(raw)
    assert len(regions) == 1


def test_parse_regions_salvages_truncated_response():
    """Gerçek olay: model 12 bölge yazarken çıktı sınırına takılıp JSON'u yarıda
    bıraktı ve sağlam 2 bölge de çöpe gitti."""
    truncated = """{
  "regions": [
    {"id": "region_01", "label": "balıkçı teknesi",
     "bbox": {"x": 0.28, "y": 0.17, "width": 0.43, "height": 0.65},
     "confidence": 0.9, "visible_details": ["yelken", "dalga"]},
    {"id": "region_02", "label": "buharlı gemi",
     "bbox": {"x": 0.05, "y": 0.10, "width": 0.20, "height": 0.18},
     "confidence": 0.8},
    {"id": "region_03", "label": "yarim kalan",
     "bbox": {"x": 0.5, "y": 0.5, "width": 0.2, "hei"""

    regions, warnings = parse_regions(truncated)
    assert [r.id for r in regions] == ["region_01", "region_02"]
    assert any("yarıda kesilmişti" in w for w in warnings)


def test_salvage_ignores_wrapper_object():
    """Sarmalayıcı {"regions": [...]} nesnesi bölge sanılmamalı."""
    from tablo.vision.ollama_vision import salvage_region_objects

    raw = '{"regions": [{"id": "r1", "bbox": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2}}]}'
    salvaged = salvage_region_objects(raw)
    assert len(salvaged) == 1
    assert salvaged[0]["id"] == "r1"


def test_salvage_handles_braces_inside_labels():
    raw = ('{"id": "r1", "label": "süslü } parantez", '
           '"bbox": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2}}')
    from tablo.vision.ollama_vision import salvage_region_objects

    salvaged = salvage_region_objects(raw)
    assert len(salvaged) == 1
    assert salvaged[0]["label"] == "süslü } parantez"


def test_parse_regions_rejects_copied_template():
    """Gerçek olay: model görüntüye bakmak yerine prompt örneğini kopyalıyordu."""
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "[bu bölgede ne gördüysen kısa Türkçe adı]",
         "description": "[bölgenin resmin neresinde olduğu]",
         "bbox": {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0},
         "confidence": 0.0,
         "visible_details": ["[gördüğün somut ayrıntı]"]},
        {"id": "region_02", "label": "yerde yatan gladyatör",
         "bbox": {"x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}},
    ]})
    regions, warnings = parse_regions(raw)
    assert [r.id for r in regions] == ["region_02"]
    assert any("şablonu kopyalanmış" in w for w in warnings)


def test_parse_regions_rejects_verbatim_example_coordinates():
    """Örnek koordinatların birebir dönmesi, modelin bakmadığının kanıtı."""
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "farklı etiket",
         "bbox": {"x": 0.14, "y": 0.21, "width": 0.29, "height": 0.52}},
        {"id": "region_02", "label": "gerçek gözlem",
         "bbox": {"x": 0.33, "y": 0.44, "width": 0.25, "height": 0.30}},
    ]})
    regions, warnings = parse_regions(raw)
    assert [r.id for r in regions] == ["region_02"]
    assert any("şablonu kopyalanmış" in w for w in warnings)


def test_parse_regions_rejects_example_labels():
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "Woman Standing by the Window",
         "bbox": {"x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}},
    ]})
    regions, warnings = parse_regions(raw)
    assert regions == []


def test_slightly_out_of_range_values_are_clamped_not_rescaled():
    """1.206 farklı bir ölçek değil, taşmış normalize koordinattır.

    100'e bölmek bölgeyi 0.012'ye indirip yok ediyordu.
    """
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "taşan bölge",
         "bbox": {"x": 1.06, "y": 0.18, "width": 0.30, "height": 0.40}},
    ]})
    regions, _ = parse_regions(raw)
    assert len(regions) == 1
    box = regions[0].bbox
    # 100'e bölünmüş olsaydı genişlik 0.003 olurdu.
    assert box.width > 0.2
    assert 0.0 <= box.x <= 1.0


def test_thousand_scale_still_rescaled():
    """Gerçek 0-1000 ölçeği hâlâ tanınmalı."""
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "x",
         "bbox": {"x": 520, "y": 580, "width": 380, "height": 340}},
    ]})
    regions, _ = parse_regions(raw)
    assert abs(regions[0].bbox.x - 0.52) < 1e-9


def test_parse_regions_rejects_zero_sized_bbox():
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "gerçek etiket",
         "bbox": {"x": 0.1, "y": 0.1, "width": 0.0, "height": 0.0}},
    ]})
    regions, warnings = parse_regions(raw)
    assert regions == []
    assert any("şablonu kopyalanmış" in w for w in warnings)


def test_parse_regions_keeps_labels_with_single_bracket():
    """Normal metinde geçen tek köşeli parantez şablon sanılmamalı."""
    raw = json.dumps({"regions": [
        {"id": "region_01", "label": "figür [ön planda",
         "bbox": {"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.3}},
    ]})
    regions, _ = parse_regions(raw)
    assert len(regions) == 1


def test_parse_regions_raises_on_garbage():
    with pytest.raises(ValueError, match="geçerli JSON"):
        parse_regions("burada json yok")


def test_parse_regions_raises_without_regions_key():
    with pytest.raises(ValueError, match="'regions' listesi"):
        parse_regions('{"baska": []}')


# =========================== bbox doğrulama =================================


def test_sanitize_region_set_fixes_overflow():
    region_set = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="taşan", bbox=BBox(x=0.9, y=0.9, width=0.5, height=0.5)),
    ])
    cleaned = sanitize_region_set(region_set, *IMAGE)
    box = cleaned.regions[0].bbox
    assert box.x + box.width <= 1.0001
    assert cleaned.regions[0].adjustments


def test_sanitize_region_set_drops_overlapping_regions():
    """Neredeyse aynı yeri gösteren bölgeler kameraya çeşitlilik katmaz."""
    region_set = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="a", bbox=BBox(x=0.40, y=0.40, width=0.2, height=0.2)),
        Region(id="region_02", label="b", bbox=BBox(x=0.41, y=0.41, width=0.2, height=0.2)),
        Region(id="region_03", label="c", bbox=BBox(x=0.05, y=0.05, width=0.2, height=0.2)),
    ])
    cleaned = sanitize_region_set(region_set, *IMAGE)
    assert [r.id for r in cleaned.regions] == ["region_01", "region_03"]
    assert any("çakışıyor" in w for w in cleaned.warnings)


def test_sanitize_drops_degenerate_slivers():
    """Gerçek olay: model kenarda 0.04×0.45'lik bir şerit üretti."""
    region_set = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="normal", bbox=BBox(x=0.1, y=0.1, width=0.3, height=0.3)),
        Region(id="region_02", label="şerit", bbox=BBox(x=0.96, y=0.45, width=0.04, height=0.45)),
    ])
    cleaned = sanitize_region_set(region_set, *IMAGE)
    assert [r.id for r in cleaned.regions] == ["region_01"]
    assert any("fazla ince" in w for w in cleaned.warnings)


def test_sanitize_drops_extremely_elongated_regions():
    region_set = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="uzun", bbox=BBox(x=0.0, y=0.4, width=0.95, height=0.10)),
    ])
    cleaned = sanitize_region_set(region_set, *IMAGE)
    assert cleaned.regions == []
    assert any("uzun/dar" in w for w in cleaned.warnings)


def test_sanitize_renames_far_apart_repeated_labels():
    """Uzak konumda tekrarlanan etiket FARKLI bir figürdür; atılmak yerine
    yeniden adlandırılır. Eski davranış Wtewael koşusunda 12 bölgenin 8'ini
    eritmişti ('uçan adam' 4 kez, hepsi başka figür)."""
    region_set = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="yolculuk gemisi",
               bbox=BBox(x=0.10, y=0.10, width=0.20, height=0.20)),
        Region(id="region_02", label="Yolculuk Gemisi",
               bbox=BBox(x=0.60, y=0.60, width=0.20, height=0.20)),
        Region(id="region_03", label="öndeki tekne",
               bbox=BBox(x=0.30, y=0.70, width=0.20, height=0.20)),
    ])
    cleaned = sanitize_region_set(region_set, *IMAGE)
    assert [r.id for r in cleaned.regions] == ["region_01", "region_02", "region_03"]
    assert cleaned.regions[1].label == "Yolculuk Gemisi (2)"
    assert any("yeniden adlandırıldı" in a for a in cleaned.regions[1].adjustments)


def test_sanitize_drops_near_duplicate_labels():
    """Yakın konumda aynı etiket gerçek bir kopyadır ve elenir."""
    region_set = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="uçan adam",
               bbox=BBox(x=0.10, y=0.10, width=0.20, height=0.20)),
        Region(id="region_02", label="uçan adam",
               bbox=BBox(x=0.18, y=0.18, width=0.20, height=0.20)),
    ])
    cleaned = sanitize_region_set(region_set, *IMAGE)
    assert [r.id for r in cleaned.regions] == ["region_01"]
    assert any("yakın konumda tekrarlanıyor" in w for w in cleaned.warnings)


def test_sanitize_keeps_unlabeled_regions():
    """Etiketi boş bölgeler etiket tekrarı sanılıp elenmemeli."""
    region_set = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="", bbox=BBox(x=0.10, y=0.10, width=0.20, height=0.20)),
        Region(id="region_02", label="", bbox=BBox(x=0.60, y=0.60, width=0.20, height=0.20)),
    ])
    cleaned = sanitize_region_set(region_set, *IMAGE)
    assert len(cleaned.regions) == 2


def test_sanitize_records_image_dimensions():
    cleaned = sanitize_region_set(RegionSet(artwork_id="met:1"), *IMAGE)
    assert (cleaned.image_width, cleaned.image_height) == IMAGE


# ============================ yedek mekanizma ===============================


class FakeProvider:
    id = "sahte"

    def __init__(self, region_set=None, error=None, available=True):
        self._region_set = region_set
        self._error = error
        self._available = available

    def is_available(self):
        return self._available, "hazır" if self._available else "kurulu değil"

    def detect_regions(self, image_path, artwork_context):
        if self._error:
            raise self._error
        return self._region_set


def test_detector_falls_back_when_vision_unavailable():
    """MD şartı: Ollama yoksa uygulama ÇÖKMEZ."""
    detector = RegionDetector(
        provider=FakeProvider(error=VisionNotAvailableError("Ollama kurulu değil"))
    )
    result = detector.detect(None, *IMAGE, {"artwork_id": "met:1"})

    assert result.method == "heuristic"
    assert len(result.regions) >= 7
    assert any("Ollama kurulu değil" in w for w in result.warnings)


def test_detector_falls_back_on_broken_response():
    detector = RegionDetector(provider=FakeProvider(error=ValueError("JSON bozuk")))
    result = detector.detect(None, *IMAGE, {"artwork_id": "met:1"})
    assert result.method == "heuristic"


def test_detector_reraises_when_fallback_disabled(monkeypatch):
    from tablo import config as config_module

    cfg = config_module.load_config()
    monkeypatch.setattr(cfg.vision, "allow_fallback", False)
    detector = RegionDetector(provider=FakeProvider(error=VisionNotAvailableError("yok")))
    with pytest.raises(VisionNotAvailableError):
        detector.detect(None, *IMAGE, {"artwork_id": "met:1"})


def test_detector_tops_up_when_model_finds_too_few():
    """Kabul kriteri 8: en az 7 bölge bulunabilmeli."""
    thin = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="tek bölge",
               bbox=BBox(x=0.4, y=0.4, width=0.2, height=0.2), method="ollama"),
    ])
    detector = RegionDetector(provider=FakeProvider(region_set=thin))
    result = detector.detect(None, *IMAGE, {"artwork_id": "met:1"})

    assert len(result.regions) >= 7
    assert any("bölgeden az buldu" in w for w in result.warnings)
    # Modelin bulduğu gerçek bölge korunmalı.
    assert result.regions[0].id == "region_01"
    assert result.regions[0].method == "ollama"


def test_detector_keeps_model_regions_when_enough():
    rich = RegionSet(artwork_id="met:1", regions=[
        Region(id=f"region_{i:02d}", label=f"bölge {i}",
               bbox=BBox(x=(i % 3) * 0.33, y=(i // 3) * 0.30, width=0.25, height=0.25))
        for i in range(1, 9)
    ])
    detector = RegionDetector(provider=FakeProvider(region_set=rich))
    result = detector.detect(None, *IMAGE, {"artwork_id": "met:1"})
    assert all(r.method == "ollama" for r in result.regions)


def test_heuristic_regions_are_all_valid():
    region_set = sanitize_region_set(build_heuristic_regions("met:1"), *IMAGE)
    assert len(region_set.regions) >= 7
    for region in region_set.regions:
        assert region.bbox.x + region.bbox.width <= 1.0001
        assert region.bbox.y + region.bbox.height <= 1.0001
        assert region.method == "heuristic"


def test_detector_status_never_raises():
    class Exploding:
        id = "patlayan"

        def is_available(self):
            raise RuntimeError("beklenmedik")

        def detect_regions(self, *a, **kw):
            raise RuntimeError

    status = RegionDetector(provider=Exploding()).status()
    assert status["available"] is False
    assert "beklenmedik" in status["message"]


# =========================== sahne eşleştirme ===============================


def make_region_set() -> RegionSet:
    return sanitize_region_set(
        RegionSet(artwork_id="met:1", regions=[
            Region(id="region_01", label="balıkçı teknesi",
                   description="kalabalık tekne dalgalar üzerinde",
                   bbox=BBox(x=0.30, y=0.40, width=0.30, height=0.30)),
            Region(id="region_02", label="buharlı gemi",
                   description="arka planda duman püskürten gemi",
                   bbox=BBox(x=0.05, y=0.10, width=0.25, height=0.20)),
            Region(id="region_03", label="direkteki beyaz bayrak",
                   description="teknenin direğinde imza",
                   bbox=BBox(x=0.60, y=0.05, width=0.20, height=0.20)),
        ]),
        *IMAGE,
    )


def make_storyboard(narrations: list[str]) -> Storyboard:
    return Storyboard(
        title="Test", artwork_id="met:1",
        scenes=[
            Scene(scene_id=f"scene_{i:03d}", order=i, narration=text, visual_target=text)
            for i, text in enumerate(narrations, start=1)
        ],
    )


def test_score_match_finds_shared_words():
    assert score_match("buharlı gemi ilerliyor", "arka planda buharlı gemi") > 0
    assert score_match("tamamen alakasız", "buharlı gemi") == 0.0
    assert score_match("", "buharlı gemi") == 0.0


def test_score_match_ignores_stopwords():
    """'bir', 'bu' gibi kelimeler sahte eşleşme üretmemeli."""
    assert score_match("bir bu şu ve ile", "bir bu şu ve ile") == 0.0


def test_scenes_matched_to_semantically_closest_region():
    storyboard = make_storyboard([
        "Arka planda buharlı gemi yol alıyor",
        "Direkteki beyaz bayrakta imza var",
        "Kalabalık balıkçı teknesi dalgalarla boğuşuyor",
    ])
    regions = make_region_set()
    match_scenes_to_regions(storyboard, regions)
    assert storyboard.scenes[0].region_id == "region_02"
    assert storyboard.scenes[1].region_id == "region_03"
    assert storyboard.scenes[2].region_id == "region_01"


def test_matching_fills_camera_crops():
    storyboard = make_storyboard(["Buharlı gemi", "Beyaz bayrak"])
    regions = make_region_set()
    match_scenes_to_regions(storyboard, regions)
    for scene in storyboard.scenes:
        assert scene.camera.start_crop is not None
        assert scene.camera.end_crop is not None


def test_unmatched_scenes_are_distributed_not_stuck():
    """Eşleşme yoksa kamera tek yere kilitlenmemeli."""
    storyboard = make_storyboard(["alakasız metin", "yine alakasız", "hâlâ alakasız"])
    regions = make_region_set()
    warnings = match_scenes_to_regions(storyboard, regions)
    assigned = [s.region_id for s in storyboard.scenes]
    assert len(set(assigned)) > 1
    assert len(warnings) == 3


def test_consecutive_scenes_avoid_same_region():
    storyboard = make_storyboard(["Buharlı gemi görünüyor", "Buharlı gemi yaklaşıyor"])
    regions = make_region_set()
    match_scenes_to_regions(storyboard, regions)
    assert storyboard.scenes[0].region_id != storyboard.scenes[1].region_id


def test_matching_without_regions_reports_error():
    storyboard = make_storyboard(["bir sahne"])
    empty = RegionSet(artwork_id="met:1", image_width=3000, image_height=2400)
    warnings = match_scenes_to_regions(storyboard, empty)
    assert any("Bölge bulunamadı" in w for w in warnings)


def test_matching_without_image_size_reports_error():
    storyboard = make_storyboard(["bir sahne"])
    regions = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="a", bbox=BBox(x=0.1, y=0.1, width=0.2, height=0.2))
    ])
    warnings = match_scenes_to_regions(storyboard, regions)
    assert any("Görsel boyutu bilinmiyor" in w for w in warnings)


# ========================== LLM eşleştirme ==================================


class FakeMatchAdapter:
    """MPT LLM adaptörünü taklit eder."""

    provider_name = "sahte"

    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.prompts = []

    def complete_json(self, prompt, retries=2):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.payload


def test_llm_matcher_applies_assignments_and_turkish_labels():
    storyboard = make_storyboard(["Buharlı gemi ilerliyor", "Bayrak dalgalanıyor", "Tekne"])
    regions = make_region_set()
    adapter = FakeMatchAdapter({
        "assignments": [
            {"scene_id": "scene_001", "region_id": "region_02"},
            {"scene_id": "scene_002", "region_id": "region_03"},
            {"scene_id": "scene_003", "region_id": "region_01"},
        ],
        "region_labels": {"region_02": "arka plandaki buharlı gemi"},
    })

    warnings = match_scenes(storyboard, regions, adapter=adapter)

    assert warnings == []
    assert [s.region_id for s in storyboard.scenes] == ["region_02", "region_03", "region_01"]
    # Kadrajlar hesaplanmış olmalı.
    for scene in storyboard.scenes:
        assert scene.camera.start_crop is not None
        assert scene.camera.end_crop is not None
    # Türkçe etiket uygulanmış ve arayüz etiketi onu göstermeli.
    region = regions.get("region_02")
    assert region.label_tr == "arka plandaki buharlı gemi"
    assert region.display_label == "arka plandaki buharlı gemi"
    # Prompt hem sahneleri hem bölgeleri içermeli.
    assert "scene_001" in adapter.prompts[0]
    assert "region_02" in adapter.prompts[0]


def test_llm_matcher_recovers_from_invalid_region_id():
    """Tek geçersiz atama tüm eşleştirmeyi düşürmemeli."""
    storyboard = make_storyboard(["Buharlı gemi görünüyor", "Bayrak"])
    regions = make_region_set()
    adapter = FakeMatchAdapter({
        "assignments": [
            {"scene_id": "scene_001", "region_id": "region_99"},  # yok
            {"scene_id": "scene_002", "region_id": "region_03"},
        ],
    })

    warnings = match_scenes(storyboard, regions, adapter=adapter)

    assert storyboard.scenes[0].region_id in {"region_01", "region_02", "region_03"}
    assert storyboard.scenes[1].region_id == "region_03"
    assert any("geçersiz bölge" in w for w in warnings)


def test_llm_matcher_falls_back_to_tokens_on_failure():
    """LLM çökerse kelime örtüşmesi devreye girmeli, eşleştirme yine olmalı."""
    storyboard = make_storyboard(["Buharlı gemi görünüyor"])
    regions = make_region_set()
    adapter = FakeMatchAdapter(error=RuntimeError("API kapalı"))

    warnings = match_scenes(storyboard, regions, adapter=adapter)

    assert any("kelime eşleşmesine düşüldü" in w for w in warnings)
    # Token katmanı "buharlı gemi" bölgesini bulabilmeli.
    assert storyboard.scenes[0].region_id == "region_02"
    assert storyboard.scenes[0].camera.start_crop is not None


def test_llm_matcher_rejects_payload_without_assignments():
    storyboard = make_storyboard(["bir sahne"])
    regions = make_region_set()
    adapter = FakeMatchAdapter({"yanlis": []})

    warnings = match_scenes(storyboard, regions, adapter=adapter)
    # Yedek katmana düşer ve yine bir bölge atanır.
    assert any("kelime eşleşmesine düşüldü" in w for w in warnings)
    assert storyboard.scenes[0].region_id is not None


def test_match_scenes_guards_empty_region_set():
    storyboard = make_storyboard(["bir sahne"])
    empty = RegionSet(artwork_id="met:1", image_width=3000, image_height=2400)
    warnings = match_scenes(storyboard, empty, adapter=FakeMatchAdapter({}))
    assert any("Bölge bulunamadı" in w for w in warnings)


# ========================= bölge id çakışması ===============================


def test_detector_topup_ids_do_not_collide():
    """Gerçek olay: model region_01 ve region_05 bulunca yedek tamamlama
    `len+1` mantığıyla ikinci bir region_05 üretiyordu; RegionSet.get hep
    ilkini döndürdüğü için sahneler yanlış bölgeye bağlanabiliyordu."""
    thin = RegionSet(artwork_id="met:1", regions=[
        Region(id="region_01", label="first figure",
               bbox=BBox(x=0.05, y=0.05, width=0.25, height=0.25), method="ollama"),
        Region(id="region_05", label="second figure",
               bbox=BBox(x=0.65, y=0.65, width=0.25, height=0.25), method="ollama"),
    ])
    detector = RegionDetector(provider=FakeProvider(region_set=thin))
    result = detector.detect(None, *IMAGE, {"artwork_id": "met:1"})

    ids = [r.id for r in result.regions]
    assert len(ids) == len(set(ids)), f"id çakışması: {ids}"
    # Model bölgeleri korunmalı, yeni id'ler 06'dan başlamalı.
    assert "region_01" in ids and "region_05" in ids
    assert all(int(i.split("_")[1]) >= 6 for i in ids if i not in {"region_01", "region_05"})


# ======================== kullanıcı düzenlemesi =============================


def test_user_can_override_scene_region():
    """Kullanıcı her sahnenin bölgesini elle değiştirebilmeli (MD şartı)."""
    storyboard = make_storyboard(["Buharlı gemi"])
    regions = make_region_set()
    match_scenes_to_regions(storyboard, regions)

    set_scene_region(storyboard, "scene_001", regions, "region_03")
    assert storyboard.scenes[0].region_id == "region_03"
    # Kadrajlar yeni bölgeye göre yeniden hesaplanmalı.
    expected = regions.get("region_03").bbox.center
    crop = storyboard.scenes[0].camera.end_crop
    assert abs((crop.x + crop.width / 2) - expected[0]) < 0.15


def test_changing_motion_recomputes_crops():
    storyboard = make_storyboard(["Buharlı gemi"])
    regions = make_region_set()
    match_scenes_to_regions(storyboard, regions)
    before = storyboard.scenes[0].camera.start_crop.width

    set_scene_motion(storyboard, "scene_001", regions, "zoom_in")
    assert storyboard.scenes[0].camera.motion == "zoom_in"
    assert storyboard.scenes[0].camera.start_crop.width != before


def test_override_rejects_unknown_ids():
    storyboard = make_storyboard(["a"])
    regions = make_region_set()
    with pytest.raises(ValueError, match="Sahne bulunamadı"):
        set_scene_region(storyboard, "yok", regions, "region_01")
    with pytest.raises(ValueError, match="Bölge bulunamadı"):
        set_scene_region(storyboard, "scene_001", regions, "region_99")


def test_motion_change_requires_region_first():
    storyboard = make_storyboard(["a"])
    regions = make_region_set()
    with pytest.raises(ValueError, match="önce bir bölge atanmalı"):
        set_scene_motion(storyboard, "scene_001", regions, "zoom_in")
