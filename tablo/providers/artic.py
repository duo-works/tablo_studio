"""Art Institute of Chicago API istemcisi.

API notları (canlı olarak doğrulandı):
- /artworks/search tek istekte tüm alanları döndürüyor -> Met'in aksine eser
  başına ek istek gerekmiyor.
- `thumbnail.width/height` ORİJİNAL görselin boyutudur; ölçüm gerekmez.
- IIIF görsel sunucusu `AIC-User-Agent` başlığını ZORUNLU kılıyor; başlık
  olmadan her boyut 403 döner. Başlık http_utils oturumunda varsayılan olarak
  gönderiliyor. Orijinal için `full/full` kullanılıyor.
- Doğru tür filtresi `artwork_type_title == "Painting"`; `classification_title`
  ("oil on panel", "mezzotint") baskıları ayıklamak için yeterli değil.
"""

from __future__ import annotations

import html
import re
from typing import Any

from tablo.http_utils import ProviderError, get_json
from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.providers.base import ArtworkProvider, first_nonempty

SEARCH_URL = "https://api.artic.edu/api/v1/artworks/search"
DEFAULT_IIIF = "https://www.artic.edu/iiif/2"

FIELDS = ",".join(
    [
        "id",
        "title",
        "artist_display",
        "artist_title",
        "date_display",
        "image_id",
        "is_public_domain",
        "thumbnail",
        "department_title",
        "classification_title",
        "classification_titles",
        "artwork_type_title",
        "medium_display",
        "term_titles",
        "subject_titles",
        "style_titles",
        "description",
        "short_description",
        "place_of_origin",
        "credit_line",
    ]
)

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(value: str) -> str:
    """ARTIC `description` alanı HTML döner; düz metne çevirir."""
    if not value:
        return ""
    text = _TAG_RE.sub(" ", value)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


class ArticProvider(ArtworkProvider):
    id = "artic"
    name = "Art Institute of Chicago"
    homepage = "https://www.artic.edu"

    def search(self, query: str, limit: int) -> tuple[list[ArtworkCandidate], dict[str, Any]]:
        stats: dict[str, Any] = {
            "provider": self.id,
            "requested": limit,
            "search_total": 0,
            "objects_fetched": 0,
            "non_painting_skipped": 0,
            "parsed": 0,
            "errors": [],
        }

        # Tür filtresi istemci tarafında yapıldığı için fazladan sonuç çekiyoruz.
        params = {
            "q": query or "painting",
            "limit": min(limit * 3, 100),
            "fields": FIELDS,
            "query[term][is_public_domain]": "true",
        }
        try:
            data = get_json(SEARCH_URL, params=params, headers={"AIC-User-Agent": "TabloModu/0.1"})
        except ProviderError as exc:
            stats["errors"].append(f"ARTIC arama başarısız: {exc}")
            return [], stats

        iiif_url = (data.get("config") or {}).get("iiif_url") or DEFAULT_IIIF
        stats["search_total"] = (data.get("pagination") or {}).get("total", 0) or 0

        candidates: list[ArtworkCandidate] = []
        for item in data.get("data") or []:
            stats["objects_fetched"] += 1
            if not self._is_painting(item):
                stats["non_painting_skipped"] += 1
                continue
            candidate = self.parse_object(item, iiif_url=iiif_url)
            if candidate is not None:
                candidates.append(candidate)
            if len(candidates) >= limit:
                break

        stats["parsed"] = len(candidates)
        return candidates, stats

    @staticmethod
    def _is_painting(item: dict[str, Any]) -> bool:
        artwork_type = (item.get("artwork_type_title") or "").strip().lower()
        if artwork_type:
            return artwork_type == "painting"
        # Alan boşsa sınıflandırma listesine düşüyoruz.
        titles = [str(t).lower() for t in (item.get("classification_titles") or [])]
        return any("painting" in t for t in titles)

    def parse_object(self, item: dict[str, Any], iiif_url: str = DEFAULT_IIIF) -> ArtworkCandidate | None:
        """Ham ARTIC JSON'unu ArtworkCandidate'e çevirir. Testler bunu doğrudan çağırır."""
        object_id = item.get("id")
        image_id = item.get("image_id")
        if not object_id:
            return None

        thumbnail = item.get("thumbnail") or {}
        image_url = f"{iiif_url}/{image_id}/full/full/0/default.jpg" if image_id else ""
        thumb_url = f"{iiif_url}/{image_id}/full/843,/0/default.jpg" if image_id else ""

        is_pd = bool(item.get("is_public_domain"))
        license_info = LicenseInfo(
            is_public_domain=is_pd,
            license_name="CC0 1.0 (Public Domain)" if is_pd else "",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/" if is_pd else "",
            evidence="ARTIC API alanı: is_public_domain=true" if is_pd else "is_public_domain=false",
        )

        tags: list[str] = []
        for key in ("subject_titles", "term_titles", "style_titles"):
            tags.extend(str(t) for t in (item.get(key) or []))
        # Sırayı koruyarak tekilleştir.
        tags = list(dict.fromkeys(t for t in tags if t))

        description = strip_html(
            first_nonempty(item.get("description"), item.get("short_description"), thumbnail.get("alt_text"))
        )

        return ArtworkCandidate(
            source_id=self.make_source_id(self.id, object_id),
            provider="artic",
            object_id=str(object_id),
            title=first_nonempty(item.get("title")),
            artist=first_nonempty(item.get("artist_title"), item.get("artist_display")),
            date_text=first_nonempty(item.get("date_display")),
            museum=self.name,
            source_url=f"https://www.artic.edu/artworks/{object_id}",
            image=ImageInfo(
                url=image_url,
                # ARTIC thumbnail boyutları orijinal görselin boyutlarıdır.
                width=thumbnail.get("width"),
                height=thumbnail.get("height"),
                thumbnail_url=thumb_url,
            ),
            license=license_info,
            description=description,
            tags=tags,
            classification=first_nonempty(item.get("artwork_type_title"), item.get("classification_title")),
            medium=first_nonempty(item.get("medium_display")),
            culture=first_nonempty(item.get("place_of_origin")),
            department=first_nonempty(item.get("department_title")),
            credit_line=first_nonempty(item.get("credit_line")),
        )
