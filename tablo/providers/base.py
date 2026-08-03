"""Tablo sağlayıcıları için ortak arayüz ve filtreleme kuralları.

Kural: Lisansı doğrulanamayan veya çözünürlüğü yetersiz eser ASLA aday
listesine girmez; elenme nedeni kaydedilerek `rejected` listesine düşer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional

from tablo.config import load_config
from tablo.models import ArtworkCandidate


class ArtworkProvider(ABC):
    """Bir müze/koleksiyon API'si için istemci."""

    id: str = ""
    name: str = ""
    homepage: str = ""

    @abstractmethod
    def search(self, query: str, limit: int) -> tuple[list[ArtworkCandidate], dict[str, Any]]:
        """Ham adayları ve istatistikleri döner (filtreleme yapılmamış hâlde)."""

    @staticmethod
    def make_source_id(provider_id: str, object_id: Any) -> str:
        return f"{provider_id}:{object_id}"


def evaluate_eligibility(candidate: ArtworkCandidate) -> list[str]:
    """Adayın elenme nedenlerini döner. Boş liste = kabul edilebilir."""
    cfg = load_config().search
    reasons: list[str] = []

    if not candidate.license.is_public_domain:
        reasons.append("Kamu malı değil")
    elif not candidate.license.license_name:
        reasons.append("Lisans bilgisi doğrulanamadı")

    if not candidate.image.url:
        reasons.append("Yüksek çözünürlüklü görsel adresi yok")
        return reasons  # Görsel yoksa boyut kontrolü anlamsız.

    w, h = candidate.image.width, candidate.image.height
    if not w or not h:
        reasons.append("Görsel çözünürlüğü belirlenemedi")
        return reasons

    if w < cfg.min_width or h < cfg.min_height:
        reasons.append(f"Çözünürlük yetersiz ({w}x{h}, en az {cfg.min_width}x{cfg.min_height})")
    if candidate.image.megapixels < cfg.min_megapixels:
        reasons.append(f"Toplam piksel yetersiz ({candidate.image.megapixels:.1f} MP)")

    ratio = candidate.image.aspect_ratio
    if ratio and (ratio > cfg.max_aspect_ratio or ratio < cfg.min_aspect_ratio):
        reasons.append(f"En-boy oranı 9:16 kırpmaya uygun değil ({ratio:.2f})")

    return reasons


def apply_eligibility(candidates: list[ArtworkCandidate]) -> tuple[list[ArtworkCandidate], list[ArtworkCandidate]]:
    """(kabul edilenler, elenenler) olarak ikiye ayırır."""
    accepted: list[ArtworkCandidate] = []
    rejected: list[ArtworkCandidate] = []
    for c in candidates:
        reasons = evaluate_eligibility(c)
        if reasons:
            c.rejected_reasons = reasons
            rejected.append(c)
        else:
            c.rejected_reasons = []
            accepted.append(c)
    return accepted, rejected


def first_nonempty(*values: Optional[str]) -> str:
    for v in values:
        if v and str(v).strip():
            return str(v).strip()
    return ""
