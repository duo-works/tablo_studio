"""Tablo Modu veri modelleri.

Tüm kalıcı veriler (candidates.json, project.json, storyboard.json ...) bu
modeller üzerinden serialize edilir. Böylece diskteki JSON şeması ile kodun
beklediği şema her zaman aynı yerden gelir.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

ProviderId = Literal["met", "artic", "wikimedia"]

# Aşama 1'de yalnızca aday bulma var. Sonraki aşamalar bu listeye ekleyecek.
PipelineStage = Literal[
    "created",
    "candidates_found",
    "artwork_selected",
    "research_done",
    "regions_done",
    "storyboard_done",
    "audio_done",
    "scenes_rendered",
    "completed",
]


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(value: str, max_length: int = 60) -> str:
    """Proje klasör adı için güvenli bir slug üretir (Türkçe karakterler dahil)."""
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    value = value.translate(tr_map)
    value = re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE).strip().lower()
    value = re.sub(r"[\s_-]+", "-", value)
    value = value.strip("-")
    if not value:
        value = "proje"
    return value[:max_length].strip("-")


class ImageInfo(BaseModel):
    """Bir eserin indirilebilir görsel bilgisi."""

    model_config = ConfigDict(extra="ignore")

    url: str
    width: Optional[int] = None
    height: Optional[int] = None
    thumbnail_url: Optional[str] = None
    # Boyut API'den gelmediyse (Met) görselin ilk baytları okunarak ölçülür.
    measured: bool = False

    @property
    def megapixels(self) -> float:
        if not self.width or not self.height:
            return 0.0
        return (self.width * self.height) / 1_000_000

    @property
    def aspect_ratio(self) -> float:
        """Genişlik / yükseklik. 0 = bilinmiyor."""
        if not self.width or not self.height:
            return 0.0
        return self.width / self.height


class LicenseInfo(BaseModel):
    """Lisans doğrulanamazsa aday otomatik seçime giremez."""

    model_config = ConfigDict(extra="ignore")

    is_public_domain: bool = False
    license_name: str = ""
    license_url: str = ""
    # Lisansın hangi alandan çıkarıldığı; denetlenebilirlik için tutulur.
    evidence: str = ""

    @property
    def is_verified(self) -> bool:
        return self.is_public_domain and bool(self.license_name)


class ScoreBreakdown(BaseModel):
    """Puanlamanın hangi bileşenden kaç puan aldığı — şeffaflık için.

    Bileşenlerin üst sınırları toplamı 100'dür; `penalties` negatiftir.
    """

    model_config = ConfigDict(extra="ignore")

    relevance: float = 0.0            # 0-22  aranan konuya uygunluk
    narrative_richness: float = 0.0   # 0-18  anlatılabilir olay yoğunluğu
    resolution: float = 0.0           # 0-15  çözünürlük
    multi_figure: float = 0.0         # 0-12  birden fazla figür
    context_depth: float = 0.0        # 0-10  tarihsel/mitolojik bağlam
    crop_suitability: float = 0.0     # 0-8   9:16 kırpmaya uygunluk
    region_potential: float = 0.0     # 0-8   ayrı sahne bölgesi potansiyeli
    metadata_quality: float = 0.0     # 0-7   kayıt zenginliği
    penalties: float = 0.0            # negatif

    @property
    def total(self) -> float:
        return round(
            self.relevance
            + self.narrative_richness
            + self.resolution
            + self.multi_figure
            + self.context_depth
            + self.crop_suitability
            + self.region_potential
            + self.metadata_quality
            + self.penalties,
            2,
        )


class ArtworkCandidate(BaseModel):
    """Tek bir tablo adayı. candidates.json bu modelin listesidir."""

    model_config = ConfigDict(extra="ignore")

    source_id: str  # "met:12345" / "artic:67890"
    provider: ProviderId
    object_id: str

    title: str = ""
    artist: str = ""
    date_text: str = ""
    museum: str = ""
    source_url: str = ""

    image: ImageInfo
    license: LicenseInfo

    description: str = ""
    tags: list[str] = Field(default_factory=list)
    classification: str = ""
    medium: str = ""
    culture: str = ""
    department: str = ""
    credit_line: str = ""

    score: float = 0.0
    score_breakdown: Optional[ScoreBreakdown] = None
    # Elendiyse neden elendiği; UI'da "elenenler" bölümünde gösterilir.
    rejected_reasons: list[str] = Field(default_factory=list)

    fetched_at: str = Field(default_factory=utcnow_iso)

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, v: Any) -> list[str]:
        if not v:
            return []
        if isinstance(v, str):
            v = [v]
        return [str(t).strip() for t in v if str(t).strip()]

    @property
    def is_eligible(self) -> bool:
        """Otomatik seçime uygun mu? Lisans doğrulanmamışsa asla."""
        return self.license.is_verified and not self.rejected_reasons

    @property
    def searchable_text(self) -> str:
        """Puanlama ve anahtar kelime taraması için birleşik metin."""
        parts = [
            self.title,
            self.description,
            self.classification,
            self.medium,
            self.culture,
            self.department,
            " ".join(self.tags),
        ]
        return " ".join(p for p in parts if p).lower()


class CandidateSearchResult(BaseModel):
    """Bir arama turunun tam çıktısı. candidates.json olarak yazılır."""

    model_config = ConfigDict(extra="ignore")

    query: str = ""
    auto_topic: bool = False
    generated_at: str = Field(default_factory=utcnow_iso)
    providers_used: list[str] = Field(default_factory=list)
    provider_stats: dict[str, dict[str, Any]] = Field(default_factory=dict)
    candidates: list[ArtworkCandidate] = Field(default_factory=list)
    rejected: list[ArtworkCandidate] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    @property
    def eligible(self) -> list[ArtworkCandidate]:
        return [c for c in self.candidates if c.is_eligible]

    def top(self, n: int = 5) -> list[ArtworkCandidate]:
        return sorted(self.eligible, key=lambda c: c.score, reverse=True)[:n]


class TabloProject(BaseModel):
    """project.json — pipeline'ın kaldığı yerden devam edebilmesini sağlar."""

    model_config = ConfigDict(extra="ignore")

    name: str
    slug: str
    created_at: str = Field(default_factory=utcnow_iso)
    updated_at: str = Field(default_factory=utcnow_iso)

    subject: str = ""
    auto_topic: bool = False
    # Anlatım dili. Varsayılan İngilizce: kanal yabancı izleyiciye üretiyor.
    # Gerçek kaynak `config.toml` → [script] language; bu yalnızca eski
    # projelerde alan eksikse devreye giren varsayılan.
    language: str = "en"
    target_duration_seconds: int = 60

    stage: PipelineStage = "created"
    completed_stages: list[str] = Field(default_factory=list)

    selected_artwork: Optional[ArtworkCandidate] = None
    # Aşama 4-5'te MPT'ye devredilecek ayarlar; şimdilik yalnızca saklanır.
    voice_name: str = ""
    voice_rate: float = 1.0
    voice_volume: float = 1.0

    notes: str = ""

    def mark_stage(self, stage: PipelineStage) -> None:
        if stage not in self.completed_stages:
            self.completed_stages.append(stage)
        self.stage = stage
        self.updated_at = utcnow_iso()
