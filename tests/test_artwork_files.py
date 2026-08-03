"""Görsel indirme ve kadraj önizlemesi testleri (ağa çıkmadan)."""

from __future__ import annotations

import pytest
from PIL import Image

from tablo.artwork_downloader import (
    PREVIEW_MAX_EDGE,
    VISION_MAX_EDGE,
    ArtworkDownloadError,
    build_preview,
    build_vision_copy,
    download_artwork,
    image_size,
)
from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.research_models import Scene, Storyboard
from tablo.vision.crop_calculator import crop_for_bbox
from tablo.vision.preview import (
    render_crop_preview,
    render_region_map,
    render_scene_previews,
)
from tablo.vision.region_detector import sanitize_region_set
from tablo.vision.scene_matcher import match_scenes_to_regions
from tablo.vision_models import BBox, Region, RegionSet

PD = LicenseInfo(is_public_domain=True, license_name="CC0 1.0 (Public Domain)", evidence="t")


@pytest.fixture
def big_image(tmp_path):
    """Gerçekçi boyutta yatay bir tablo taklidi."""
    path = tmp_path / "source.jpg"
    Image.new("RGB", (3200, 2000), (90, 110, 140)).save(path, "JPEG")
    return path


def make_candidate(url: str = "") -> ArtworkCandidate:
    return ArtworkCandidate(
        source_id="met:1", provider="met", object_id="1", title="Test",
        image=ImageInfo(url=url, width=3200, height=2000), license=PD,
    )


# ============================== indirme =====================================


def test_download_requires_image_url(tmp_path):
    with pytest.raises(ArtworkDownloadError, match="görsel adresi yok"):
        download_artwork(make_candidate(url=""), tmp_path)


def test_download_reuses_existing_file(tmp_path, big_image):
    artwork_dir = tmp_path / "artwork"
    artwork_dir.mkdir()
    original = artwork_dir / "original.jpg"
    original.write_bytes(big_image.read_bytes())

    # URL geçersiz olmasına rağmen dosya varsa ağa çıkılmamalı.
    result = download_artwork(make_candidate(url="https://gecersiz.example/x.jpg"), artwork_dir)
    assert result == original


# ========================== türetilmiş görseller ============================


def test_preview_is_downscaled(tmp_path, big_image):
    preview = build_preview(big_image, tmp_path)
    assert preview.exists()
    assert max(image_size(preview)) <= PREVIEW_MAX_EDGE


def test_vision_copy_is_downscaled(tmp_path, big_image):
    vision = build_vision_copy(big_image, tmp_path)
    assert max(image_size(vision)) <= VISION_MAX_EDGE


def test_downscaling_preserves_aspect_ratio(tmp_path, big_image):
    """Oranın bozulması bbox koordinatlarını geçersiz kılardı."""
    source_w, source_h = image_size(big_image)
    vision_w, vision_h = image_size(build_vision_copy(big_image, tmp_path))
    assert abs((source_w / source_h) - (vision_w / vision_h)) < 0.01


def test_small_image_is_not_upscaled(tmp_path):
    small = tmp_path / "small.jpg"
    Image.new("RGB", (400, 300)).save(small, "JPEG")
    preview = build_preview(small, tmp_path / "out")
    assert image_size(preview) == (400, 300)


# ============================ kadraj önizlemesi =============================


def test_crop_preview_is_vertical_nine_sixteen(tmp_path, big_image):
    width, height = image_size(big_image)
    crop = crop_for_bbox(BBox(x=0.4, y=0.3, width=0.2, height=0.3), width, height)

    output = render_crop_preview(big_image, crop, tmp_path / "p.jpg", height=480)
    preview_w, preview_h = image_size(output)

    assert preview_h == 480
    assert abs((preview_w / preview_h) - 9 / 16) < 0.02


def test_crop_preview_at_image_edge_does_not_fail(tmp_path, big_image):
    width, height = image_size(big_image)
    crop = crop_for_bbox(BBox(x=0.95, y=0.95, width=0.04, height=0.04), width, height)
    output = render_crop_preview(big_image, crop, tmp_path / "edge.jpg")
    assert output.exists()


def test_region_map_is_written(tmp_path, big_image):
    region_set = sanitize_region_set(
        RegionSet(artwork_id="met:1", regions=[
            Region(id="region_01", label="a", bbox=BBox(x=0.1, y=0.1, width=0.3, height=0.3)),
            Region(id="region_02", label="b", bbox=BBox(x=0.6, y=0.5, width=0.3, height=0.3)),
        ]),
        *image_size(big_image),
    )
    output = render_region_map(big_image, region_set, tmp_path / "map.jpg")
    assert output.exists()
    assert max(image_size(output)) <= 1100


def test_scene_previews_generated_for_every_scene(tmp_path, big_image):
    width, height = image_size(big_image)
    region_set = sanitize_region_set(
        RegionSet(artwork_id="met:1", regions=[
            Region(id="region_01", label="tekne", bbox=BBox(x=0.2, y=0.3, width=0.3, height=0.3)),
            Region(id="region_02", label="gemi", bbox=BBox(x=0.6, y=0.1, width=0.25, height=0.25)),
        ]),
        width, height,
    )
    storyboard = Storyboard(title="t", artwork_id="met:1", scenes=[
        Scene(scene_id="scene_001", order=1, narration="tekne görünüyor", visual_target="tekne"),
        Scene(scene_id="scene_002", order=2, narration="gemi yaklaşıyor", visual_target="gemi"),
    ])
    match_scenes_to_regions(storyboard, region_set)

    previews = render_scene_previews(big_image, storyboard, region_set, tmp_path / "previews")

    assert set(previews) == {"scene_001", "scene_002"}
    for pair in previews.values():
        assert pair["start"].exists() and pair["end"].exists()


def test_scene_previews_skip_scenes_without_crops(tmp_path, big_image):
    """Kadrajı olmayan sahne önizleme üretmemeli, hata da vermemeli."""
    region_set = RegionSet(artwork_id="met:1", image_width=3200, image_height=2000)
    storyboard = Storyboard(title="t", artwork_id="met:1", scenes=[
        Scene(scene_id="scene_001", order=1, narration="kadrajsız"),
    ])
    previews = render_scene_previews(big_image, storyboard, region_set, tmp_path / "p")
    assert previews == {}
