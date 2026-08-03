"""Görme sağlayıcıları için ortak arayüz."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from tablo.vision_models import RegionSet


class VisionNotAvailableError(RuntimeError):
    """Görme modeli kurulu değil veya erişilemiyor.

    Bu hata UYGULAMAYI ÇÖKERTMEZ: yakalanıp kullanıcıya kurulum talimatı
    gösterilir ve manuel bölge seçme moduna geçilir (MD şartı).
    """


class VisionProvider(ABC):
    id: str = ""
    name: str = ""

    @abstractmethod
    def is_available(self) -> tuple[bool, str]:
        """(kullanılabilir mi, açıklama/hata)"""

    @abstractmethod
    def detect_regions(self, image_path: Path, artwork_context: dict[str, Any]) -> RegionSet:
        """Tabloyu inceleyip bölgeleri döner."""
