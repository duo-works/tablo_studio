"""Kadraj matematiği testleri.

Bu modül videonun görüntü kalitesini belirliyor: yanlış hesap ya önemli
unsuru kadraj dışında bırakır ya da görüntüyü esnetir.
"""

from __future__ import annotations

import pytest

from tablo.vision.crop_calculator import (
    MIN_CROP_WIDTH,
    MIN_REGION_AREA,
    TARGET_ASPECT,
    build_motion_crops,
    crop_aspect_ratio,
    crop_contains_bbox,
    crop_for_bbox,
    crop_to_pixels,
    ease_in_out,
    interpolate_crop,
    sanitize_bbox,
    validate_crop,
)
from tablo.vision_models import BBox

# Yatay ve dikey iki gerçekçi tablo boyutu.
WIDE = (6746, 4422)   # Thomas Birch, Shipwreck near a Rocky Coast
TALL = (1331, 2250)   # Domenico Morelli, The Gladiator
SQUARE = (3000, 3000)


# ============================ bbox temizleme ================================


def test_sanitize_keeps_valid_bbox_untouched():
    bbox = BBox(x=0.2, y=0.3, width=0.4, height=0.4)
    cleaned, notes = sanitize_bbox(bbox)
    assert (cleaned.x, cleaned.y, cleaned.width, cleaned.height) == (0.2, 0.3, 0.4, 0.4)
    assert notes == []


def test_sanitize_clips_overflow():
    """x+width 1'i aşarsa görsel dışına taşar."""
    bbox = BBox(x=0.8, y=0.9, width=0.5, height=0.4)
    cleaned, notes = sanitize_bbox(bbox)
    assert cleaned.x + cleaned.width <= 1.0001
    assert cleaned.y + cleaned.height <= 1.0001
    assert any("taşıyordu" in n for n in notes)


def test_sanitize_expands_tiny_region():
    """Aşırı küçük bölge kadrajda aşırı yakınlaşmaya yol açar."""
    bbox = BBox(x=0.5, y=0.5, width=0.02, height=0.02)
    cleaned, notes = sanitize_bbox(bbox)
    assert cleaned.area >= MIN_REGION_AREA * 0.99
    assert any("çok küçüktü" in n for n in notes)
    # Merkez korunmalı.
    assert abs(cleaned.center[0] - 0.51) < 0.1


def test_sanitize_keeps_expanded_region_inside_image():
    """Kenardaki küçük bölge genişletilirken dışarı taşmamalı."""
    bbox = BBox(x=0.97, y=0.97, width=0.02, height=0.02)
    cleaned, _ = sanitize_bbox(bbox)
    assert cleaned.x >= 0.0 and cleaned.y >= 0.0
    assert cleaned.x + cleaned.width <= 1.0001
    assert cleaned.y + cleaned.height <= 1.0001


# =========================== 9:16 kadraj ====================================


@pytest.mark.parametrize("size", [WIDE, TALL, SQUARE], ids=["yatay", "dikey", "kare"])
def test_crop_is_always_nine_sixteen_in_pixel_space(size):
    """Normalize uzayda değil PİKSEL uzayında 9:16 olmalı."""
    width, height = size
    bbox = BBox(x=0.3, y=0.3, width=0.3, height=0.3)
    crop = crop_for_bbox(bbox, width, height)
    ratio = crop_aspect_ratio(crop, width, height)
    assert abs(ratio - TARGET_ASPECT) < 0.01, f"{size} için oran {ratio}"


@pytest.mark.parametrize("size", [WIDE, TALL, SQUARE], ids=["yatay", "dikey", "kare"])
def test_crop_never_leaves_image(size):
    width, height = size
    for x, y in [(0.0, 0.0), (0.9, 0.9), (0.5, 0.0), (0.0, 0.5)]:
        bbox = BBox(x=x, y=y, width=0.1, height=0.1)
        crop = crop_for_bbox(bbox, width, height)
        assert crop.x >= -1e-6
        assert crop.y >= -1e-6
        assert crop.x + crop.width <= 1.0001, f"({x},{y}) sağdan taştı"
        assert crop.y + crop.height <= 1.0001, f"({x},{y}) alttan taştı"


def test_crop_contains_the_region_of_interest():
    """Önemli unsur kadraj dışında kalmamalı (MD şartı)."""
    width, height = WIDE
    bbox = BBox(x=0.40, y=0.35, width=0.20, height=0.25)
    crop = crop_for_bbox(bbox, width, height)
    assert crop_contains_bbox(crop, bbox)


def test_wide_region_on_wide_image_still_contains_bbox_horizontally():
    """Geniş bir bölge 9:16'ya sığmıyorsa kadraj yine de merkezi tutmalı."""
    width, height = WIDE
    bbox = BBox(x=0.05, y=0.40, width=0.90, height=0.20)
    crop = crop_for_bbox(bbox, width, height)
    # 9:16 kadraj bu kadar geniş bir alanı yatayda alamaz; merkez korunmalı.
    assert abs(crop.x + crop.width / 2 - 0.5) < 0.02
    assert abs(crop_aspect_ratio(crop, width, height) - TARGET_ASPECT) < 0.01


def test_zoom_widens_crop():
    width, height = SQUARE
    bbox = BBox(x=0.4, y=0.4, width=0.2, height=0.2)
    tight = crop_for_bbox(bbox, width, height, zoom=1.0)
    wide = crop_for_bbox(bbox, width, height, zoom=1.5)
    assert wide.width > tight.width
    assert abs(crop_aspect_ratio(wide, width, height) - TARGET_ASPECT) < 0.01


def test_crop_cannot_exceed_image_even_with_large_zoom():
    width, height = SQUARE
    bbox = BBox(x=0.1, y=0.1, width=0.8, height=0.8)
    crop = crop_for_bbox(bbox, width, height, zoom=5.0)
    assert crop.width <= 1.0001 and crop.height <= 1.0001
    # Oran hâlâ korunmalı — esnetme YOK.
    assert abs(crop_aspect_ratio(crop, width, height) - TARGET_ASPECT) < 0.01


def test_full_height_crop_survives_float_rounding():
    """Kadraj görselin tamamını kaplayınca 1.0000000000000002 üretiliyordu."""
    width, height = 3200, 2000
    crop = crop_for_bbox(BBox(x=0.0, y=0.0, width=1.0, height=1.0), width, height)
    assert crop.height <= 1.0
    assert crop.width <= 1.0
    assert crop.x + crop.width <= 1.0001
    assert crop.y + crop.height <= 1.0001


@pytest.mark.parametrize("size", [WIDE, TALL, SQUARE, (3200, 2000), (1000, 1000)])
def test_whole_image_bbox_never_overflows(size):
    crop = crop_for_bbox(BBox(x=0.0, y=0.0, width=1.0, height=1.0), *size)
    assert validate_crop(crop, *size) == []


def test_zero_image_size_raises():
    with pytest.raises(ValueError):
        crop_for_bbox(BBox(x=0, y=0, width=1, height=1), 0, 100)


# ========================= kamera hareketleri ===============================


@pytest.mark.parametrize(
    "motion",
    ["static", "zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down",
     "start_crop_to_end_crop", "subtle_ken_burns"],
)
def test_every_motion_produces_valid_crops(motion):
    width, height = WIDE
    bbox = BBox(x=0.35, y=0.35, width=0.25, height=0.25)
    start, end = build_motion_crops(bbox, width, height, motion)
    for crop in (start, end):
        assert validate_crop(crop, width, height) == [], f"{motion}: {validate_crop(crop, width, height)}"


def test_static_motion_has_identical_crops():
    start, end = build_motion_crops(BBox(x=0.3, y=0.3, width=0.3, height=0.3), *SQUARE, "static")
    assert start.model_dump() == end.model_dump()


def test_zoom_in_starts_wide_ends_tight():
    start, end = build_motion_crops(BBox(x=0.35, y=0.35, width=0.2, height=0.2), *SQUARE, "zoom_in")
    assert start.width > end.width


def test_zoom_out_starts_tight_ends_wide():
    start, end = build_motion_crops(BBox(x=0.35, y=0.35, width=0.2, height=0.2), *SQUARE, "zoom_out")
    assert end.width > start.width


def test_pan_keeps_crop_size_constant():
    """Kaydırmada kadraj boyutu değişmemeli, yalnızca konum."""
    start, end = build_motion_crops(BBox(x=0.4, y=0.4, width=0.2, height=0.2), *SQUARE, "pan_right")
    assert abs(start.width - end.width) < 1e-9
    assert abs(start.height - end.height) < 1e-9
    assert end.x >= start.x


def test_pan_left_moves_leftwards():
    start, end = build_motion_crops(BBox(x=0.4, y=0.4, width=0.2, height=0.2), *SQUARE, "pan_left")
    assert end.x <= start.x


def test_unknown_motion_falls_back_to_default():
    default = build_motion_crops(BBox(x=0.4, y=0.4, width=0.2, height=0.2), *SQUARE,
                                 "start_crop_to_end_crop")
    unknown = build_motion_crops(BBox(x=0.4, y=0.4, width=0.2, height=0.2), *SQUARE, "hayali_hareket")
    assert unknown[0].model_dump() == default[0].model_dump()


# =========================== ease-in-out ====================================


def test_ease_in_out_endpoints():
    assert ease_in_out(0.0) == 0.0
    assert ease_in_out(1.0) == 1.0
    assert abs(ease_in_out(0.5) - 0.5) < 1e-9


def test_ease_in_out_is_monotonic():
    values = [ease_in_out(i / 20) for i in range(21)]
    assert values == sorted(values)


def test_ease_in_out_is_slow_at_edges():
    """Başta ve sonda yavaş, ortada hızlı — ani sıçrama olmamalı."""
    start_speed = ease_in_out(0.1) - ease_in_out(0.0)
    mid_speed = ease_in_out(0.55) - ease_in_out(0.45)
    end_speed = ease_in_out(1.0) - ease_in_out(0.9)
    assert mid_speed > start_speed
    assert mid_speed > end_speed


def test_ease_in_out_clamps_out_of_range():
    assert ease_in_out(-1.0) == 0.0
    assert ease_in_out(2.0) == 1.0


# ========================== ara kare üretimi ================================


def test_interpolate_endpoints_match_inputs():
    start, end = build_motion_crops(BBox(x=0.3, y=0.3, width=0.3, height=0.3), *SQUARE, "zoom_in")
    first = interpolate_crop(start, end, 0.0)
    last = interpolate_crop(start, end, 1.0)
    assert abs(first.x - start.x) < 1e-9
    assert abs(last.x - end.x) < 1e-9


def test_interpolated_frames_stay_valid():
    width, height = WIDE
    start, end = build_motion_crops(BBox(x=0.3, y=0.3, width=0.3, height=0.3), width, height,
                                    "start_crop_to_end_crop")
    for step in range(11):
        frame = interpolate_crop(start, end, step / 10)
        assert frame.x >= -1e-6 and frame.y >= -1e-6
        assert frame.x + frame.width <= 1.0001
        assert frame.y + frame.height <= 1.0001


def test_eased_and_linear_differ_in_the_middle():
    start, end = build_motion_crops(BBox(x=0.3, y=0.3, width=0.3, height=0.3), *SQUARE, "zoom_in")
    eased = interpolate_crop(start, end, 0.25, eased=True)
    linear = interpolate_crop(start, end, 0.25, eased=False)
    assert abs(eased.width - linear.width) > 1e-6


# ============================ piksele çevirme ===============================


def test_crop_to_pixels_within_bounds():
    width, height = WIDE
    crop = crop_for_bbox(BBox(x=0.9, y=0.9, width=0.09, height=0.09), width, height)
    left, top, right, bottom = crop_to_pixels(crop, width, height)
    assert 0 <= left < right <= width
    assert 0 <= top < bottom <= height


def test_crop_to_pixels_never_empty():
    """Yuvarlama sıfır genişlikli kutu üretmemeli."""
    crop = crop_for_bbox(BBox(x=0.0, y=0.0, width=0.02, height=0.02), 100, 100)
    left, top, right, bottom = crop_to_pixels(crop, 100, 100)
    assert right > left and bottom > top


# ============================== doğrulama ===================================


def test_validate_crop_accepts_generated_crop():
    width, height = TALL
    crop = crop_for_bbox(BBox(x=0.2, y=0.2, width=0.4, height=0.4), width, height)
    assert validate_crop(crop, width, height) == []


def test_validate_crop_rejects_wrong_aspect():
    from tablo.research_models import Crop

    bad = Crop(x=0.1, y=0.1, width=0.8, height=0.2)
    problems = validate_crop(bad, 3000, 3000)
    assert any("9:16 değil" in p for p in problems)


def test_validate_crop_rejects_too_narrow():
    from tablo.research_models import Crop

    # 3000x3000 görselde 9:16 oranını tutan ama aşırı dar kadraj.
    narrow = Crop(x=0.1, y=0.1, width=0.05, height=0.05 * 16 / 9)
    problems = validate_crop(narrow, 3000, 3000)
    assert any("çok dar" in p for p in problems)


# ==================== kamera hareketi çöküşü (regresyon) ====================

# Turner: 3000x2318, yani belirgin biçimde YATAY. 9:16 kadraj burada tam
# yüksekliği kaplar, dolayısıyla "daha geniş" bir kadraj mümkün değildir.
LANDSCAPE = (3000, 2318)

# Sahnelerin çoğu bu ölçekte, yani 9:16 kadrajın tamamen içine sığmayacak kadar
# geniş bölgelerdi.
WIDE_REGION = BBox(x=0.45, y=0.35, width=0.55, height=0.65)


@pytest.mark.parametrize(
    "motion",
    ["zoom_in", "zoom_out", "start_crop_to_end_crop", "subtle_ken_burns"],
)
def test_zoom_on_wide_region_of_landscape_actually_moves(motion):
    """Geniş bölgede zoom sessizce statiğe dönüşüyordu.

    `crop_for_bbox` bbox'ı içermek zorunda olduğu ve yatay tabloda 9:16 kadraj
    zaten en geniş görünüm olduğu için başlangıç ve bitiş kadrajı birebir aynı
    çıkıyordu: 9 sahnenin 6'sında kamera hiç hareket etmedi.
    """
    start, end = build_motion_crops(WIDE_REGION, *LANDSCAPE, motion)
    ratio = max(start.height, end.height) / min(start.height, end.height)
    assert ratio > 1.05, f"{motion}: ölçek farkı yok ({ratio:.3f})"


@pytest.mark.parametrize(
    "motion",
    ["zoom_in", "zoom_out", "start_crop_to_end_crop", "subtle_ken_burns", "pan_up"],
)
def test_wide_region_crops_stay_valid(motion):
    start, end = build_motion_crops(WIDE_REGION, *LANDSCAPE, motion)
    for crop in (start, end):
        assert validate_crop(crop, *LANDSCAPE) == []


def test_pan_with_no_room_falls_back_to_zoom():
    """Kadraj tam yüksekliği kaplıyorsa dikey kaydırmanın yeri yok."""
    start, end = build_motion_crops(WIDE_REGION, *LANDSCAPE, "pan_up")
    assert start.model_dump() != end.model_dump()


def test_zoom_stays_centred_on_the_region():
    """Yakınlaşma konuyu kadraj dışına itmemeli."""
    start, end = build_motion_crops(WIDE_REGION, *LANDSCAPE, "zoom_in")
    focus_x = WIDE_REGION.x + WIDE_REGION.width / 2
    assert end.x <= focus_x <= end.x + end.width


def test_zoom_never_goes_below_min_crop_width():
    """Aşırı yakınlaşma render'da bulanıklaşır."""
    tiny = BBox(x=0.49, y=0.49, width=0.02, height=0.02)
    for motion in ("zoom_in", "start_crop_to_end_crop"):
        start, end = build_motion_crops(tiny, *LANDSCAPE, motion)
        assert min(start.width, end.width) >= MIN_CROP_WIDTH
