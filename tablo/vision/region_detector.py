"""Bölge tespiti orkestrasyonu.

MD şartı: Ollama yoksa UYGULAMA ÇÖKMEZ. Kullanıcıya kurulum gerektiği söylenir
ve manuel bölge seçme modu etkinleşir.

Üç katman:
  1. ollama    — görme modeli gerçekten tabloya bakar (en iyi)
  2. heuristic — kompozisyon ızgarası; model yokken sahneleri bir yere bağlar
  3. manual    — kullanıcı arayüzden kadrajı kendisi sürükler
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from tablo.config import load_config
from tablo.vision.base import VisionNotAvailableError, VisionProvider
from tablo.vision.crop_calculator import crop_for_bbox, sanitize_bbox
from tablo.vision.ollama_vision import OllamaVisionProvider
from tablo.vision_models import BBox, Region, RegionSet

# Kompozisyon yedeği: bir tabloda anlatım genelde bu bölgelerde yoğunlaşır.
# (etiket, x, y, genişlik, yükseklik) — normalize.
# DİKKAT: burada tüm tabloyu kaplayan bir bölge YOKTUR ve olmamalıdır.
# Eskiden ilk sıradaydı; görme modeli 7 bölgeden az bulduğunda her seferinde
# "genel görünüm" ekleniyor, eşleştirici de sahnelerin çoğunu oraya bağlıyordu
# (Vasari denemesinde 8 sahnenin 5'i). Sonuç: kamera hiçbir şeye odaklanmıyor,
# video boyunca tablonun tamamı gösteriliyordu. Tüm tabloyu kaplayan bir kutu
# bir "bölge" değildir; kadraj hedefi olarak değersizdir.
HEURISTIC_LAYOUT = [
    ("üst orta bölge", 0.25, 0.02, 0.50, 0.42),
    ("sol ön plan", 0.02, 0.45, 0.44, 0.50),
    ("sağ ön plan", 0.54, 0.45, 0.44, 0.50),
    ("merkez odak", 0.28, 0.28, 0.44, 0.44),
    ("sol üst köşe", 0.02, 0.04, 0.40, 0.40),
    ("sağ üst köşe", 0.58, 0.04, 0.40, 0.40),
    ("alt orta bölge", 0.28, 0.55, 0.44, 0.42),
    ("sol kenar", 0.00, 0.20, 0.34, 0.60),
    ("sağ kenar", 0.66, 0.20, 0.34, 0.60),
]


def _next_region_number(regions: list[Region]) -> int:
    """Kullanılmayan ilk bölge numarası.

    Yedek tamamlama id'yi `len(regions)+1` ile üretiyordu; model region_01 ve
    region_05 bulduğunda yeni bölge yine region_05 oluyor ve RegionSet.get
    yanlış bölgeyi döndürüyordu (gerçek çıktıda görüldü).
    """
    numbers = []
    for region in regions:
        match = re.match(r"region_(\d+)$", region.id)
        if match:
            numbers.append(int(match.group(1)))
    return max(numbers, default=0) + 1


def build_heuristic_regions(artwork_id: str, count: int = 9) -> RegionSet:
    """Görme modeli yokken kullanılacak kompozisyon ızgarası.

    Bu bölgeler tablonun İÇERİĞİNİ bilmez; yalnızca kameranın makul yerlere
    bakmasını sağlar. Kullanıcı arayüzden düzeltebilir.
    """
    regions: list[Region] = []
    for index, (label, x, y, width, height) in enumerate(HEURISTIC_LAYOUT[:count], start=1):
        regions.append(
            Region(
                id=f"region_{index:02d}",
                label=label,
                description="Kompozisyon tabanlı tahmini bölge (görme modeli kullanılmadı)",
                bbox=BBox(x=x, y=y, width=width, height=height),
                confidence=0.25,
                method="heuristic",
            )
        )
    return RegionSet(
        artwork_id=artwork_id,
        regions=regions,
        method="heuristic",
        warnings=[
            "Görme modeli kullanılamadığı için bölgeler kompozisyon tahminine dayanıyor. "
            "Sahne kadrajlarını arayüzden gözden geçirin."
        ],
    )


# Görme modeli bazen kenarda ince şerit bölgeler üretiyor; bunlar kadrajda
# ya boş alan gösteriyor ya da aşırı yakınlaşmaya yol açıyor.
MIN_REGION_EDGE = 0.07
MAX_REGION_ELONGATION = 6.0

# Bölgenin kaplayabileceği en büyük alan (görselin kesri). Bunun üstü "bölge"
# değil "tablonun kendisi"dir ve kamera hedefi olarak kullanılamaz.
MAX_REGION_COVERAGE = 0.70


def _normalize_label(text: str) -> str:
    return re.sub(r"[\W_]+", " ", (text or "").lower(), flags=re.UNICODE).strip()


def sanitize_region_set(region_set: RegionSet, image_width: int, image_height: int) -> RegionSet:
    """Tüm bbox'ları doğrular, düzeltir ve kadraja uygunluğunu denetler."""
    region_set.image_width = image_width
    region_set.image_height = image_height

    cleaned: list[Region] = []
    seen_centers: list[tuple[float, float]] = []
    label_centers: dict[str, list[tuple[float, float]]] = {}
    label_counts: dict[str, int] = {}

    for region in region_set.regions:
        safe_bbox, notes = sanitize_bbox(region.bbox)
        region.bbox = safe_bbox
        region.adjustments.extend(notes)

        # Dejenere şerit: kenarda 0.04 genişliğinde bölgeler gerçekten üretiliyor.
        if safe_bbox.width < MIN_REGION_EDGE or safe_bbox.height < MIN_REGION_EDGE:
            region_set.warnings.append(
                f"{region.id}: bölge fazla ince "
                f"({safe_bbox.width:.2f}×{safe_bbox.height:.2f}), elendi"
            )
            continue

        # Tablonun neredeyse tamamını kaplayan kutu bir bölge değildir: kamera
        # onun etrafında yakınlaşamaz, sahne "tüm tabloyu göster"e dönüşür.
        # Görme modeli de zaman zaman böyle bir kutu döndürüyor.
        if safe_bbox.width * safe_bbox.height > MAX_REGION_COVERAGE:
            region_set.warnings.append(
                f"{region.id}: bölge tablonun neredeyse tamamını kaplıyor "
                f"({safe_bbox.width:.2f}×{safe_bbox.height:.2f}), elendi"
            )
            continue

        elongation = max(
            safe_bbox.width / safe_bbox.height, safe_bbox.height / safe_bbox.width
        )
        if elongation > MAX_REGION_ELONGATION:
            region_set.warnings.append(
                f"{region.id}: bölge aşırı uzun/dar (oran {elongation:.1f}), elendi"
            )
            continue

        center = safe_bbox.center

        # Neredeyse aynı yeri gösteren bölgeler kameraya çeşitlilik katmaz.
        if any(
            abs(center[0] - cx) < 0.06 and abs(center[1] - cy) < 0.06
            for cx, cy in seen_centers
        ):
            region_set.warnings.append(f"{region.id}: başka bir bölgeyle çakışıyor, elendi")
            continue

        # Model aynı etiketi FARKLI figürler için tekrarlayabiliyor ("uçan adam"
        # 4 kez, hepsi başka yerde). Yakın konumdaki tekrar kopyadır ve elenir;
        # uzak konumdaki tekrar başka bir figürdür — eski davranış bunları da
        # atıp 12 bölgenin 8'ini eritiyordu, artık yeniden adlandırılır.
        label_key = _normalize_label(region.label)
        if label_key and label_key in label_centers:
            near_same_label = any(
                abs(center[0] - cx) < 0.12 and abs(center[1] - cy) < 0.12
                for cx, cy in label_centers[label_key]
            )
            if near_same_label:
                region_set.warnings.append(
                    f"{region.id}: '{region.label}' etiketi yakın konumda tekrarlanıyor, elendi"
                )
                continue
            count = label_counts[label_key] + 1
            label_counts[label_key] = count
            new_label = f"{region.label} ({count})"
            region.adjustments.append(
                f"etiket yeniden adlandırıldı: '{region.label}' -> '{new_label}'"
            )
            region.label = new_label
            label_centers[label_key].append(center)
        elif label_key:
            label_counts[label_key] = 1
            label_centers[label_key] = [center]

        seen_centers.append(center)

        # Kadraj üretilemiyorsa bölge kullanılamaz.
        try:
            crop_for_bbox(safe_bbox, image_width, image_height)
        except ValueError as exc:
            region_set.warnings.append(f"{region.id}: kadraj hesaplanamadı ({exc}), elendi")
            continue

        cleaned.append(region)

    region_set.regions = cleaned
    return region_set


class RegionDetector:
    """Bölge tespitini yönetir ve gerektiğinde yedeğe düşer."""

    def __init__(self, provider: Optional[VisionProvider] = None):
        self.provider = provider or OllamaVisionProvider()

    def status(self) -> dict[str, Any]:
        """UI için durum. Asla exception fırlatmaz."""
        cfg = load_config().vision
        info = {"available": False, "provider": self.provider.id, "model": cfg.model, "message": ""}
        try:
            available, message = self.provider.is_available()
        except Exception as exc:  # noqa: BLE001 - durum raporu akışı kesmemeli
            info["message"] = f"{type(exc).__name__}: {exc}"
            return info
        info["available"] = available
        info["message"] = message
        return info

    def detect(
        self,
        image_path: Path,
        image_width: int,
        image_height: int,
        artwork_context: dict[str, Any],
    ) -> RegionSet:
        """Bölgeleri bulur. Görme modeli yoksa yedeğe düşer, çökmez."""
        cfg = load_config().vision

        try:
            region_set = self.provider.detect_regions(image_path, artwork_context)
        except (VisionNotAvailableError, ValueError) as exc:
            if not cfg.allow_fallback:
                raise
            fallback = build_heuristic_regions(artwork_context.get("artwork_id", ""))
            fallback.warnings.insert(0, f"Görme modeli kullanılamadı: {exc}")
            return sanitize_region_set(fallback, image_width, image_height)

        region_set = sanitize_region_set(region_set, image_width, image_height)

        # Model çok az bölge bulduysa yedek ızgarayla tamamla.
        if len(region_set.regions) < cfg.min_regions and cfg.allow_fallback:
            missing = cfg.min_regions - len(region_set.regions)
            extra = build_heuristic_regions(region_set.artwork_id, count=len(HEURISTIC_LAYOUT))
            extra = sanitize_region_set(extra, image_width, image_height)

            existing_centers = [r.bbox.center for r in region_set.regions]
            next_number = _next_region_number(region_set.regions)
            added = 0
            for region in extra.regions:
                if added >= missing:
                    break
                cx, cy = region.bbox.center
                if any(abs(cx - ex) < 0.10 and abs(cy - ey) < 0.10 for ex, ey in existing_centers):
                    continue
                region.id = f"region_{next_number:02d}"
                next_number += 1
                region_set.regions.append(region)
                existing_centers.append((cx, cy))
                added += 1

            if added:
                region_set.warnings.append(
                    f"Görme modeli {cfg.min_regions} bölgeden az buldu; "
                    f"{added} kompozisyon bölgesi eklendi."
                )

        return region_set
