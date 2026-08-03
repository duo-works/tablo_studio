"""Kadraj önizlemeleri.

MD şartı: vision modelin söylediği ayrıntıları Pillow ile kesip kullanıcıya
önizleme olarak göster. Böylece kullanıcı, kameranın gerçekten doğru yere
bakıp bakmadığını render beklemeden görür.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from tablo.research_models import Crop
from tablo.vision.crop_calculator import crop_to_pixels
from tablo.vision_models import Region, RegionSet

# Önizleme yüksekliği; 9:16 kadrajlar bu yüksekliğe göre ölçeklenir.
CROP_PREVIEW_HEIGHT = 480


def render_crop_preview(
    image_path: Path, crop: Crop, output_path: Path, height: int = CROP_PREVIEW_HEIGHT
) -> Path:
    """Kadrajı gerçekten keser ve dikey önizleme olarak kaydeder."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        box = crop_to_pixels(crop, img.width, img.height)
        cropped = img.crop(box)
        scale = height / cropped.height
        cropped = cropped.resize(
            (max(1, round(cropped.width * scale)), height), Image.LANCZOS
        )
        cropped.save(output_path, "JPEG", quality=85)
    return output_path


def render_region_map(
    image_path: Path, region_set: RegionSet, output_path: Path, max_edge: int = 1100
) -> Path:
    """Tüm bölgeleri tablo üzerinde kutularla gösteren tek görsel."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        scale = min(max_edge / max(img.size), 1.0)
        if scale < 1.0:
            img = img.resize(
                (round(img.width * scale), round(img.height * scale)), Image.LANCZOS
            )

        draw = ImageDraw.Draw(img)
        line_width = max(2, round(min(img.size) / 250))

        for index, region in enumerate(region_set.regions):
            box = crop_to_pixels(region.bbox.to_crop(), img.width, img.height)
            # Kutuların birbirinden ayrılması için dönüşümlü renk.
            color = ("#ff3b30", "#34c759", "#0a84ff", "#ffd60a")[index % 4]
            draw.rectangle(box, outline=color, width=line_width)

            label = region.id.replace("region_", "")
            text_pos = (box[0] + line_width + 2, box[1] + line_width + 2)
            # Etiketi okunur kılmak için arkasına dolgu.
            text_box = draw.textbbox(text_pos, label)
            draw.rectangle(
                (text_box[0] - 3, text_box[1] - 2, text_box[2] + 3, text_box[3] + 2),
                fill=color,
            )
            draw.text(text_pos, label, fill="white")

        img.save(output_path, "JPEG", quality=88)
    return output_path


def render_scene_previews(
    image_path: Path, storyboard, region_set: RegionSet, output_dir: Path
) -> dict[str, dict[str, Path]]:
    """Her sahne için başlangıç ve bitiş kadrajı önizlemesi üretir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    previews: dict[str, dict[str, Path]] = {}

    for scene in storyboard.scenes:
        camera = scene.camera
        if camera.start_crop is None or camera.end_crop is None:
            continue
        previews[scene.scene_id] = {
            "start": render_crop_preview(
                image_path, camera.start_crop, output_dir / f"{scene.scene_id}_start.jpg"
            ),
            "end": render_crop_preview(
                image_path, camera.end_crop, output_dir / f"{scene.scene_id}_end.jpg"
            ),
        }
    return previews


def render_single_region_preview(
    image_path: Path, region: Region, output_path: Path, height: int = 320
) -> Path:
    """Tek bölgenin ham kırpımı (kadraj genişletmesi olmadan)."""
    return render_crop_preview(image_path, region.bbox.to_crop(), output_path, height=height)
