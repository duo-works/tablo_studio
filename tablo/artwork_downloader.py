"""Seçilen eserin görselini diske indirir.

Aşama 3'ten itibaren tablo yerelde gerekiyor: görme modeline gönderilecek,
kadraj önizlemeleri kesilecek ve Aşama 5'te sahneler bu dosyadan render
edilecek. Her seferinde yeniden indirmemek için sonuç projede saklanır.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image

from tablo.http_utils import ProviderError, get_session
from tablo.models import ArtworkCandidate

# Görme modeline gönderilecek sürümün üst sınırı. Daha büyüğü hem yavaş hem de
# modelin çözünürlük sınırını aşıyor; koordinatlar normalize olduğu için
# küçültme bbox doğruluğunu bozmaz.
VISION_MAX_EDGE = 1568

# Arayüzde gösterilecek önizleme.
PREVIEW_MAX_EDGE = 900


class ArtworkDownloadError(RuntimeError):
    """Görsel indirilemedi."""


def download_artwork(
    candidate: ArtworkCandidate, artwork_dir: Path, force: bool = False
) -> Path:
    """Orijinal görseli indirir ve yolunu döner."""
    artwork_dir.mkdir(parents=True, exist_ok=True)
    original = artwork_dir / "original.jpg"

    if original.exists() and not force:
        return original

    if not candidate.image.url:
        raise ArtworkDownloadError(f"{candidate.source_id}: görsel adresi yok")

    tmp = original.with_suffix(".tmp")
    try:
        with get_session().get(
            candidate.image.url, stream=True, timeout=180, headers={"Accept": "image/*,*/*"}
        ) as response:
            response.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in response.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
    except Exception as exc:  # noqa: BLE001 - ağ/dosya hatalarını tek yerde bildir
        tmp.unlink(missing_ok=True)
        raise ArtworkDownloadError(
            f"Yüksek çözünürlüklü görsel indirilemedi: {candidate.image.url} ({exc})"
        ) from exc

    # Bozuk indirmeyi original.jpg olarak bırakmayalım.
    try:
        with Image.open(tmp) as img:
            img.verify()
    except Exception as exc:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        raise ArtworkDownloadError(f"İndirilen dosya geçerli bir görsel değil: {exc}") from exc

    tmp.replace(original)
    return original


def _resize_copy(source: Path, target: Path, max_edge: int) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as img:
        img = img.convert("RGB")
        scale = min(max_edge / max(img.size), 1.0)
        if scale < 1.0:
            new_size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
            img = img.resize(new_size, Image.LANCZOS)
        img.save(target, "JPEG", quality=88)
    return target


def build_preview(original: Path, artwork_dir: Path, force: bool = False) -> Path:
    preview = artwork_dir / "preview.jpg"
    if preview.exists() and not force:
        return preview
    return _resize_copy(original, preview, PREVIEW_MAX_EDGE)


def build_vision_copy(original: Path, artwork_dir: Path, force: bool = False) -> Path:
    """Görme modeline gönderilecek küçültülmüş sürüm."""
    vision = artwork_dir / "vision.jpg"
    if vision.exists() and not force:
        return vision
    return _resize_copy(original, vision, VISION_MAX_EDGE)


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as img:
        return img.size


def ensure_artwork_files(
    candidate: ArtworkCandidate, artwork_dir: Path, force: bool = False
) -> dict[str, Path]:
    """original.jpg + preview.jpg + vision.jpg üretir."""
    original = download_artwork(candidate, artwork_dir, force=force)
    return {
        "original": original,
        "preview": build_preview(original, artwork_dir, force=force),
        "vision": build_vision_copy(original, artwork_dir, force=force),
    }
