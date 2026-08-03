"""Görsel bölge modelleri (Aşama 3).

Bölge koordinatları HER ZAMAN 0-1 arasında normalize edilmiş olarak tutulur;
piksele çevirme yalnızca kırpma/render anında yapılır. Böylece aynı bölge
tanımı farklı çözünürlüklerde geçerli kalır.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tablo.models import utcnow_iso
from tablo.research_models import Crop

# Bölge tespitinin nasıl yapıldığı — UI'da ve loglarda güven düzeyi için.
DetectionMethod = str  # "ollama" | "heuristic" | "manual"


class BBox(BaseModel):
    """Normalize edilmiş sınırlayıcı kutu.

    Crop ile aynı matematiği paylaşır ama anlamı farklıdır: BBox "ilgi çekici
    unsur nerede", Crop "kameranın göstereceği alan". Kadraj, bbox'ı içine
    alacak şekilde 9:16'ya genişletilir.
    """

    model_config = ConfigDict(extra="ignore")

    x: float
    y: float
    width: float
    height: float

    @model_validator(mode="after")
    def _sane(self) -> "BBox":
        if not 0.0 < self.width <= 1.0 or not 0.0 < self.height <= 1.0:
            raise ValueError(
                f"bbox genişlik/yükseklik 0-1 aralığında olmalı: {self.width}x{self.height}"
            )
        if not 0.0 <= self.x <= 1.0 or not 0.0 <= self.y <= 1.0:
            raise ValueError(f"bbox köşesi 0-1 aralığında olmalı: ({self.x}, {self.y})")
        return self

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width / 2, self.y + self.height / 2)

    @property
    def area(self) -> float:
        return self.width * self.height

    def to_crop(self) -> Crop:
        return Crop(x=self.x, y=self.y, width=self.width, height=self.height)


class Region(BaseModel):
    """Tablodaki anlatılabilir bir bölge."""

    model_config = ConfigDict(extra="ignore")

    id: str  # "region_01"
    label: str
    # Görme modeli etiketi İNGİLİZCE üretir (Türkçe üretimi güvenilmez çıktı:
    # "yüzlerinin yok olan adam"). Arayüzde gösterilecek Türkçe karşılık,
    # sahne eşleştirme LLM'i tarafından doldurulur.
    label_tr: str = ""
    description: str = ""
    bbox: BBox
    confidence: float = 0.0
    visible_details: list[str] = Field(default_factory=list)
    method: DetectionMethod = "ollama"
    # Kod tarafında düzeltildiyse ne yapıldığı kaydedilir (denetlenebilirlik).
    adjustments: list[str] = Field(default_factory=list)

    @property
    def display_label(self) -> str:
        """Arayüzde gösterilecek etiket: Türkçesi varsa o, yoksa orijinal."""
        return self.label_tr or self.label

    @property
    def searchable_text(self) -> str:
        return " ".join(
            [self.label, self.label_tr, self.description, " ".join(self.visible_details)]
        ).lower()


class RegionSet(BaseModel):
    """regions.json — bir eser için bulunan tüm bölgeler."""

    model_config = ConfigDict(extra="ignore")

    artwork_id: str
    image_width: int = 0
    image_height: int = 0
    regions: list[Region] = Field(default_factory=list)
    method: DetectionMethod = "ollama"
    model_name: str = ""
    warnings: list[str] = Field(default_factory=list)
    generated_at: str = Field(default_factory=utcnow_iso)

    def get(self, region_id: str) -> Optional[Region]:
        return next((r for r in self.regions if r.id == region_id), None)

    @property
    def ids(self) -> list[str]:
        return [r.id for r in self.regions]
