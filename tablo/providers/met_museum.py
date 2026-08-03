"""The Metropolitan Museum of Art Collection API istemcisi.

API notları (canlı olarak doğrulandı):
- /search  -> {"total": n, "objectIDs": [...]}; isPublicDomain ve hasImages
  parametreleri sunucu tarafında filtreliyor.
- /objects/{id} -> tek eser. `primaryImage` tam çözünürlük, `primaryImageSmall`
  web-large sürümü.
- API görsel BOYUTU döndürmüyor; bu yüzden görselin ilk baytları akış hâlinde
  okunarak ölçülüyor (bkz. http_utils.probe_image_size).
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from tablo.config import load_config
from tablo.http_utils import NotFoundError, ProviderError, get_json, probe_image_size
from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.providers.base import ArtworkProvider, first_nonempty

BASE_URL = "https://collectionapi.metmuseum.org/public/collection/v1"

# Anlatı videosuna uygun olan tek sınıflandırma resimlerdir; baskı/heykel/eşya
# 9:16 sahne kırpmaya ve "tabloyu anlat" akışına uymuyor.
_PAINTING_KEYWORDS = ("painting",)


def _merge_ids(existing: list[int], extra: list[int]) -> list[int]:
    """Sırayı koruyarak birleştirir (ilk arama en alakalı sonuçları verir)."""
    seen = set(existing)
    return existing + [i for i in extra if i not in seen and not seen.add(i)]


class MetMuseumProvider(ArtworkProvider):
    id = "met"
    name = "The Metropolitan Museum of Art"
    homepage = "https://www.metmuseum.org"

    def search(self, query: str, limit: int) -> tuple[list[ArtworkCandidate], dict[str, Any]]:
        cfg = load_config().search
        stats: dict[str, Any] = {
            "provider": self.id,
            "requested": limit,
            "search_total": 0,
            "objects_fetched": 0,
            "non_painting_skipped": 0,
            "not_found": 0,
            "parsed": 0,
            "errors": [],
        }

        object_ids = self._search_ids(query, stats)
        if not object_ids:
            return [], stats

        # Met her eser için ayrı istek gerektiriyor; paralel çekmek şart.
        candidates: list[ArtworkCandidate] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(self._fetch_object, oid): oid for oid in object_ids[:limit]}
            for future in as_completed(futures):
                oid = futures[future]
                try:
                    obj = future.result()
                except NotFoundError:
                    # Met arama sonucu koleksiyondan kaldırılmış ID döndürebiliyor;
                    # kullanıcıya hata olarak göstermeye değmez.
                    stats["not_found"] += 1
                    continue
                except ProviderError as exc:
                    stats["errors"].append(f"met:{oid} alınamadı: {exc}")
                    continue
                if obj is None:
                    continue
                stats["objects_fetched"] += 1
                if not self._is_painting(obj):
                    stats["non_painting_skipped"] += 1
                    continue
                candidate = self.parse_object(obj)
                if candidate is not None:
                    candidates.append(candidate)

        # Boyut ölçümü ağ ağırlıklı; adayları paralel ölçüyoruz.
        if cfg.probe_image_size:
            self._measure_sizes(candidates)

        stats["parsed"] = len(candidates)
        return candidates, stats

    # ---------------------------------------------------------------- arama

    @staticmethod
    def build_search_params(query: str, paintings_only: bool = True) -> dict[str, Any]:
        """Met arama parametrelerini KURALINA UYGUN sırayla kurar.

        KRİTİK: `q` sorgu dizesinin EN SONUNDA olmak zorundadır. Aksi hâlde Met
        arama uçları sorguyu tamamen yok sayıp filtrelere uyan jenerik bir liste
        döndürüyor — canlı olarak doğrulandı:

            q=gladiator&hasImages=true&isPublicDomain=true&medium=Paintings
                -> 37 sonuç, ilk3 = [437261, 459028, 459027]
            q=shipwreck&hasImages=true&isPublicDomain=true&medium=Paintings
                -> 36 sonuç, ilk3 = [437261, 459028, 459027]   (AYNI! sorgu yok sayıldı)

            hasImages=true&isPublicDomain=true&medium=Paintings&q=gladiator
                -> 3 sonuç, gerçekten gladyatör eserleri
            hasImages=true&isPublicDomain=true&medium=Paintings&q=shipwreck
                -> 14 sonuç, gerçekten gemi enkazı eserleri

        Python 3.7+ sözlükleri ekleme sırasını korur ve requests bu sırayla
        kodlar; bu yüzden `q` en son eklenir. Bu sırayı DEĞİŞTİRMEYİN.
        """
        params: dict[str, Any] = {"hasImages": "true", "isPublicDomain": "true"}
        if paintings_only:
            params["medium"] = "Paintings"
        params["q"] = query or "painting"  # q HER ZAMAN en son
        return params

    def _run_search(
        self, query: str, stats: dict[str, Any], paintings_only: bool = True
    ) -> tuple[list[int], int]:
        params = self.build_search_params(query, paintings_only)
        try:
            data = get_json(f"{BASE_URL}/search", params=params)
        except ProviderError as exc:
            stats["errors"].append(f"Met arama başarısız ({query!r}): {exc}")
            return [], 0
        return list(data.get("objectIDs") or []), (data.get("total", 0) or 0)

    def _search_ids(self, query: str, stats: dict[str, Any]) -> list[int]:
        """Kademeli arama: tam sorgu -> malzeme filtresiz -> tek tek kelimeler.

        Met'in arama motoru çok kelimeli sorguları AND gibi ele alıyor;
        "gladiator arena" hiç sonuç vermezken "gladiator" tek başına sonuç
        veriyor. Bu yüzden sorgu daraldıkça gevşetilir.

        DİKKAT: Met'in isPublicDomain filtresi de güvenilir değil — bu
        parametreyle yapılan aramada kamu malı OLMAYAN eserler dönebiliyor
        (örn. objectID 36225). Lisans, eser cevabındaki isPublicDomain
        alanından yeniden doğrulanır ve uygunluk filtresinde elenir.
        """
        # 1) Tam sorgu + yalnızca resimler.
        ids, total = self._run_search(query, stats)
        stats["search_total"] = total

        # 2) Yetersizse malzeme filtresini kaldır; sınıflandırmayı biz eleriz.
        if len(ids) < 10:
            extra, extra_total = self._run_search(query, stats, paintings_only=False)
            ids = _merge_ids(ids, extra)
            stats["search_total"] = max(stats["search_total"], extra_total)

        # 3) Hâlâ yetersizse sorguyu kelimelere böl (Met çok kelimeliyi AND'liyor).
        words = [w for w in re.findall(r"[\w']+", query.lower()) if len(w) > 2]
        if len(ids) < 10 and len(words) > 1:
            for word in words:
                word_ids, word_total = self._run_search(word, stats)
                ids = _merge_ids(ids, word_ids)
                stats["search_total"] = max(stats["search_total"], word_total)
                if len(ids) >= 40:
                    break
            stats["word_split_used"] = True

        return ids

    def _fetch_object(self, object_id: int) -> dict[str, Any] | None:
        data = get_json(f"{BASE_URL}/objects/{object_id}")
        if not isinstance(data, dict) or not data.get("objectID"):
            return None
        return data

    @staticmethod
    def _is_painting(obj: dict[str, Any]) -> bool:
        haystack = " ".join(
            str(obj.get(k) or "") for k in ("classification", "objectName", "medium")
        ).lower()
        return any(k in haystack for k in _PAINTING_KEYWORDS)

    def _measure_sizes(self, candidates: list[ArtworkCandidate]) -> None:
        """Görsel boyutlarını paralel ölçer.

        Yalnızca lisansı doğrulanmış adaylar ölçülür: kamu malı olmayan eser
        zaten elenecek, ölçüm için ağa çıkmak boşa maliyet olur.
        """
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {
                pool.submit(probe_image_size, c.image.url): c
                for c in candidates
                if c.image.url and not c.image.width and c.license.is_verified
            }
            for future in as_completed(futures):
                candidate = futures[future]
                try:
                    width, height = future.result()
                except Exception:  # noqa: BLE001 - ölçülemeyen aday elenecek
                    continue
                if width and height:
                    candidate.image.width = width
                    candidate.image.height = height
                    candidate.image.measured = True

    # ------------------------------------------------------------ ayrıştırma

    def parse_object(self, obj: dict[str, Any]) -> ArtworkCandidate | None:
        """Ham Met JSON'unu ArtworkCandidate'e çevirir. Testler bunu doğrudan çağırır."""
        object_id = obj.get("objectID")
        if not object_id:
            return None

        image_url = first_nonempty(obj.get("primaryImage"), obj.get("primaryImageSmall"))
        is_pd = bool(obj.get("isPublicDomain"))

        # Met'te isPublicDomain=true CC0 anlamına gelir; belge:
        # https://www.metmuseum.org/information/terms-and-conditions/open-access
        license_info = LicenseInfo(
            is_public_domain=is_pd,
            license_name="CC0 1.0 (Public Domain)" if is_pd else "",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/" if is_pd else "",
            evidence="Met API alanı: isPublicDomain=true" if is_pd else "isPublicDomain=false",
        )

        tags = [t.get("term", "") for t in (obj.get("tags") or []) if isinstance(t, dict)]

        return ArtworkCandidate(
            source_id=self.make_source_id(self.id, object_id),
            provider="met",
            object_id=str(object_id),
            title=first_nonempty(obj.get("title")),
            artist=first_nonempty(obj.get("artistDisplayName"), obj.get("artistAlphaSort")),
            date_text=first_nonempty(obj.get("objectDate")),
            museum=self.name,
            source_url=first_nonempty(obj.get("objectURL")),
            image=ImageInfo(
                url=image_url,
                thumbnail_url=first_nonempty(obj.get("primaryImageSmall"), image_url),
            ),
            license=license_info,
            # Met uzun açıklama alanı sunmuyor; anlamlı metin etiketler ve
            # nesne adından oluşuyor.
            description=first_nonempty(obj.get("objectName")),
            tags=tags,
            classification=first_nonempty(obj.get("classification")),
            medium=first_nonempty(obj.get("medium")),
            culture=first_nonempty(obj.get("culture")),
            department=first_nonempty(obj.get("department")),
            credit_line=first_nonempty(obj.get("creditLine")),
        )
