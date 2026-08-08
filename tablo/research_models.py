"""Araştırma ve storyboard veri modelleri (Aşama 2).

Ayrı dosyada tutuluyor: models.py aday bulmaya ait, bu dosya senaryo üretimine.

Temel kural — bilgi türleri BİRBİRİNDEN AYRILIR:
  fact                : kaynakla doğrulanabilen bilgi (evidence_ids ZORUNLU)
  visual_observation  : tabloda gerçekten görülen unsur (region_id yeterli)
  interpretation      : sembolik/amaçsal yorum (kesin gerçek gibi sunulamaz)
  legend              : efsane, rivayet, mit, dönem dedikodusu

`legend` anlatımı zenginleştirmek için serbesttir ve kaynak istemez; buna karşılık
metni "Rivayete göre", "Anlatılanlara göre" gibi bir ifadeyle YUMUŞATILIR. Böylece
hikâye etkileyici kalır ama efsane, belgelenmiş gerçek kılığına girmez — ve
storyboard.json'a bakan biri neyin belgeli neyin rivayet olduğunu görebilir.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tablo.models import utcnow_iso

ClaimType = Literal["fact", "visual_observation", "interpretation", "legend"]
Confidence = Literal["high", "medium", "low"]

SourceType = Literal["museum_api", "museum_page", "wikipedia", "wikidata"]

CameraMotion = Literal[
    "static",
    "zoom_in",
    "zoom_out",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "start_crop_to_end_crop",
    "subtle_ken_burns",
]

# Tartışmalı bilgiler kesin gerçek gibi sunulamaz; bu ifadelerle yumuşatılır.
# Türkçe ve İngilizce birlikte tutuluyor: üretim dili proje ayarından geliyor
# ama doğrulayıcının dili bilmesi gerekmiyor — ifadenin VARLIĞINI arıyor.
HEDGE_PHRASES = (
    "Yaygın inanışa göre",
    "Bazı yorumlara göre",
    "Kimi araştırmacılara göre",
    "It is widely believed",
    "According to some interpretations",
    "Some scholars argue",
)

# Efsane/rivayet sahnelerinde aranan yumuşatma izleri. Cümlenin başında olmak
# zorunda değil; anlatıcı doğal yerleştirsin diye metnin herhangi bir yerinde
# aranır. Kökler kısa tutuldu ki Türkçe ekler (rivayete, efsanenin...) yakalansın.
LEGEND_MARKERS = (
    "rivayet",
    "efsane",
    "anlatıl",
    "söylen",
    "derler",
    "denir",
    "inanış",
    "iddia",
    "dedikodu",
    "mit",
    "kimilerine göre",
    "bazılarına göre",
    "hikâyeye göre",
    "hikayeye göre",
    "kayıtlara geçmemiş",
    "doğrulanmış değil",
    # İngilizce karşılıkları. Kökler kısa: "legend" hem legend hem legendary,
    # "rumour"/"rumor" iki yazım da yakalanır.
    "legend",
    "rumor",
    "rumour",
    "it is said",
    "it was said",
    "they say",
    "story goes",
    "some claim",
    "some say",
    "supposedly",
    "allegedly",
    "myth",
    "according to tradition",
    "never confirmed",
    "unverified",
)


def has_legend_marker(text: str) -> bool:
    """Metin bir rivayet/efsane ifadesiyle yumuşatılmış mı?"""
    lowered = text.casefold()
    return any(marker.casefold() in lowered for marker in LEGEND_MARKERS)


class Source(BaseModel):
    """Tek bir kaynak. sources.json bu modelin listesidir."""

    model_config = ConfigDict(extra="ignore")

    source_id: str  # "met:12345", "wikipedia:Pollice_Verso", "wikidata:Q12345"
    type: SourceType
    title: str = ""
    url: str = ""
    publisher: str = ""
    # Senaryoda kullanılabilecek gerçek metin. Bu alan boşsa kaynak işe yaramaz.
    excerpt: str = ""
    language: str = "en"
    retrieved_at: str = Field(default_factory=utcnow_iso)

    @property
    def is_usable(self) -> bool:
        return bool(self.excerpt.strip())


class SourcePack(BaseModel):
    """Bir eser için toplanan tüm kaynaklar."""

    model_config = ConfigDict(extra="ignore")

    artwork_id: str
    sources: list[Source] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    collected_at: str = Field(default_factory=utcnow_iso)

    @property
    def source_ids(self) -> set[str]:
        return {s.source_id for s in self.sources}

    @property
    def usable(self) -> list[Source]:
        return [s for s in self.sources if s.is_usable]

    def get(self, source_id: str) -> Optional[Source]:
        return next((s for s in self.sources if s.source_id == source_id), None)


class Fact(BaseModel):
    """Senaryoda kullanılabilecek doğrulanmış bilgi. facts.json bunların listesi."""

    model_config = ConfigDict(extra="ignore")

    id: str  # "fact_001"
    claim_type: ClaimType
    text: str  # Türkçe
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: Confidence = "medium"
    # Tarihsel açıdan tartışmalıysa metin bir hedge ifadesiyle başlamalı.
    disputed: bool = False

    @field_validator("text")
    @classmethod
    def _text_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Bilgi metni boş olamaz")
        return v.strip()

    @model_validator(mode="after")
    def _fact_requires_evidence(self) -> "Fact":
        """Tarihsel iddialar kaynaksız olamaz (MD şartı)."""
        if self.claim_type == "fact" and not self.evidence_ids:
            raise ValueError(f"{self.id}: 'fact' türü iddia kaynaksız olamaz")
        return self

    @property
    def is_hedged(self) -> bool:
        return any(self.text.startswith(p) for p in HEDGE_PHRASES)


class ResearchResult(BaseModel):
    """Araştırma çıktısının tamamı."""

    model_config = ConfigDict(extra="ignore")

    artwork_id: str
    # Varsayilan Ingilizce; gercek kaynak config.toml -> [script] language.
    language: str = "en"
    facts: list[Fact] = Field(default_factory=list)
    notes: str = ""  # research_notes.md içeriği
    warnings: list[str] = Field(default_factory=list)
    generated_at: str = Field(default_factory=utcnow_iso)
    llm_provider: str = ""

    def by_type(self, claim_type: ClaimType) -> list[Fact]:
        return [f for f in self.facts if f.claim_type == claim_type]


class Crop(BaseModel):
    """Normalize edilmiş kadraj (0-1 arası). Görsel dışına taşamaz."""

    model_config = ConfigDict(extra="ignore")

    x: float
    y: float
    width: float
    height: float

    @model_validator(mode="after")
    def _within_image(self) -> "Crop":
        for name, value in (("x", self.x), ("y", self.y)):
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"crop.{name} 0-1 aralığında olmalı: {value}")
        for name, value in (("width", self.width), ("height", self.height)):
            if not 0.0 < value <= 1.0:
                raise ValueError(f"crop.{name} 0-1 aralığında ve sıfırdan büyük olmalı: {value}")
        if self.x + self.width > 1.0001:
            raise ValueError(f"crop görsel dışına taşıyor: x+width={self.x + self.width:.3f}")
        if self.y + self.height > 1.0001:
            raise ValueError(f"crop görsel dışına taşıyor: y+height={self.y + self.height:.3f}")
        return self


class Camera(BaseModel):
    model_config = ConfigDict(extra="ignore")

    motion: CameraMotion = "start_crop_to_end_crop"
    start_crop: Optional[Crop] = None
    end_crop: Optional[Crop] = None


class Scene(BaseModel):
    """Tek sahne. Süre alanları Aşama 4'te gerçek ses süreleriyle doldurulur."""

    model_config = ConfigDict(extra="ignore")

    scene_id: str
    order: int
    narration: str
    visual_target: str = ""
    region_id: Optional[str] = None
    evidence_ids: list[str] = Field(default_factory=list)
    claim_type: ClaimType = "visual_observation"
    camera: Camera = Field(default_factory=Camera)

    # Aşama 4'e kadar None kalır.
    audio_duration: Optional[float] = None
    start_time: Optional[float] = None
    end_time: Optional[float] = None

    @field_validator("narration")
    @classmethod
    def _narration_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Sahne anlatımı boş olamaz")
        return v.strip()

    @model_validator(mode="after")
    def _historical_claims_need_evidence(self) -> "Scene":
        """Tarihsel iddia içeren sahnede kaynak zorunlu (MD şartı).

        Tamamen görsel gözlem olan sahnelerde kaynak yerine region_id yeterli.
        """
        if self.claim_type == "fact" and not self.evidence_ids:
            raise ValueError(f"{self.scene_id}: tarihsel iddia içeren sahne kaynaksız olamaz")
        return self


class Storyboard(BaseModel):
    """storyboard.json — senaryo tek parça metin değil, yapılandırılmış sahnelerdir."""

    model_config = ConfigDict(extra="ignore")

    title: str
    artwork_id: str
    # Varsayilan Ingilizce; uretimde StoryboardGenerator acikca yaziyor.
    language: str = "en"
    target_duration_seconds: int = 60
    scenes: list[Scene] = Field(default_factory=list)
    generated_at: str = Field(default_factory=utcnow_iso)
    llm_provider: str = ""

    @property
    def full_script(self) -> str:
        """script.txt içeriği — sahne anlatımlarının sıralı birleşimi."""
        return "\n".join(s.narration for s in sorted(self.scenes, key=lambda x: x.order))

    @property
    def total_duration(self) -> Optional[float]:
        """Gerçek ses süreleri girildiyse toplam süre."""
        if not self.scenes or any(s.audio_duration is None for s in self.scenes):
            return None
        return round(sum(s.audio_duration or 0.0 for s in self.scenes), 2)
