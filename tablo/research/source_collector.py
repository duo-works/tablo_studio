"""Kaynak paketi toplama.

MD şartı: araştırma yalnızca LLM'in hafızasına dayanmamalı. Önce GERÇEK
kaynaklardan bir "source pack" oluşturulur; LLM sadece bu paketi Türkçeye
çevirip düzenler.

Kaynaklar (rastgele bloglar KULLANILMAZ):
- Müze API verisi          -> met:12345 / artic:4796
- Müzenin eser sayfası     -> aynı source_id, type=museum_page
- Wikipedia                -> wikipedia:Pollice_Verso_(Gérôme)
- Wikidata                 -> wikidata:Q1237863
"""

from __future__ import annotations

import re
from typing import Any, Optional

from tablo.http_utils import ProviderError, get_json
from tablo.models import ArtworkCandidate
from tablo.research_models import Source, SourcePack

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
WIKIPEDIA_REST = "https://en.wikipedia.org/api/rest_v1/page/summary"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"

# Wikidata'da eser hakkında anlamlı bilgi taşıyan özellikler.
WIKIDATA_PROPERTIES = {
    "P170": "ressam",
    "P571": "yapım tarihi",
    "P195": "koleksiyon",
    "P180": "tasvir edilen",
    "P135": "akım",
    "P136": "tür",
    "P276": "bulunduğu yer",
    "P921": "ana konu",
}


def _normalize(text: str) -> str:
    r"""Karşılaştırma için metni sadeleştirir.

    `[^a-z0-9]` KULLANILMAZ: aksanlı harfleri boşluğa çevirip kelimeleri
    parçalıyordu ("Gérôme" -> "g r me"), bu da Fransızca/Türkçe başlıklarda
    benzerliği yapay olarak düşürüyordu (0.67 yerine 0.40).
    """
    return re.sub(r"[\W_]+", " ", (text or "").lower(), flags=re.UNICODE).strip()


def _title_similarity(a: str, b: str) -> float:
    """Basit kelime örtüşmesi. Wikipedia'nın yanlış sayfayı vermesini engeller."""
    words_a = set(_normalize(a).split())
    words_b = set(_normalize(b).split())
    if not words_a or not words_b:
        return 0.0
    return len(words_a & words_b) / len(words_a | words_b)


class SourceCollector:
    """Bir eser için doğrulanabilir kaynakları toplar."""

    def collect(self, candidate: ArtworkCandidate) -> SourcePack:
        pack = SourcePack(artwork_id=candidate.source_id)

        pack.sources.append(self._museum_source(candidate))

        wiki_source, wikibase_id = self._wikipedia_source(candidate, pack)
        if wiki_source is not None:
            pack.sources.append(wiki_source)

        if wikibase_id:
            wikidata_source = self._wikidata_source(wikibase_id, pack)
            if wikidata_source is not None:
                pack.sources.append(wikidata_source)

        return pack

    # -------------------------------------------------------------- müze

    def _museum_source(self, candidate: ArtworkCandidate) -> Source:
        """Müze API kaydı — her zaman en güvenilir kaynak."""
        parts = [
            f"Eser: {candidate.title}" if candidate.title else "",
            f"Ressam: {candidate.artist}" if candidate.artist else "",
            f"Tarih: {candidate.date_text}" if candidate.date_text else "",
            f"Müze: {candidate.museum}" if candidate.museum else "",
            f"Teknik: {candidate.medium}" if candidate.medium else "",
            f"Bölüm: {candidate.department}" if candidate.department else "",
            f"Köken: {candidate.culture}" if candidate.culture else "",
            f"Açıklama: {candidate.description}" if candidate.description else "",
            f"Etiketler: {', '.join(candidate.tags[:30])}" if candidate.tags else "",
        ]
        return Source(
            source_id=candidate.source_id,
            type="museum_api",
            title=candidate.title,
            url=candidate.source_url,
            publisher=candidate.museum,
            excerpt="\n".join(p for p in parts if p),
            language="en",
        )

    # --------------------------------------------------------- Wikipedia

    @staticmethod
    def build_search_queries(candidate: ArtworkCandidate) -> list[str]:
        """Wikipedia için sırayla denenecek sorgular.

        Ressamın TAM adını eklemek aramayı fazla daraltıyor: "Fishing Boats
        with Hucksters Bargaining for Fish Joseph Mallord William Turner"
        eserin sayfasını hiç döndürmezken, yalnız başlık veya başlık+soyadı
        doğru sayfayı buluyor. Bu yüzden dardan geniş değil, GENİŞTEN DARA
        gidilir.
        """
        title = (candidate.title or "").strip()
        if not title:
            return []

        queries = [title]
        artist = (candidate.artist or "").strip()
        if artist:
            surname = artist.split()[-1]
            if surname and surname.lower() not in title.lower():
                queries.append(f"{title} {surname}")
            if artist not in queries:
                queries.append(f"{title} {artist}")
        return queries

    def _find_wikipedia_title(self, candidate: ArtworkCandidate, pack: SourcePack) -> Optional[str]:
        """Esere ait Wikipedia sayfasını bulur; emin olamazsa None döner."""
        queries = self.build_search_queries(candidate)
        if not queries:
            return None

        best_title: Optional[str] = None
        best_score = 0.0

        for query in queries:
            try:
                data = get_json(
                    WIKIPEDIA_API,
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": query,
                        "srlimit": 5,
                        "format": "json",
                    },
                )
            except ProviderError as exc:
                pack.errors.append(f"Wikipedia araması başarısız ({query!r}): {exc}")
                continue

            # Wikipedia sık sık eser yerine RESSAM sayfasını döndürüyor; eser
            # başlığıyla yeterince örtüşmeyen sonuçları kabul etmiyoruz.
            for hit in (data.get("query") or {}).get("search") or []:
                score = _title_similarity(candidate.title, hit.get("title", ""))
                if score > best_score:
                    best_score = score
                    best_title = hit.get("title")

            if best_score >= 0.6:
                break  # Yeterince iyi eşleşme bulundu, aramayı sürdürme.

        if best_score < 0.4:
            pack.errors.append(
                f"Wikipedia'da esere ait güvenilir sayfa bulunamadı "
                f"(en yakın: {best_title!r}, benzerlik {best_score:.2f})"
            )
            return None
        return best_title

    def _wikipedia_source(
        self, candidate: ArtworkCandidate, pack: SourcePack
    ) -> tuple[Optional[Source], str]:
        """(Source, wikibase_item) döner. Sayfa yoksa (None, "")."""
        title = self._find_wikipedia_title(candidate, pack)
        if not title:
            return None, ""

        extract = ""
        try:
            data = get_json(
                WIKIPEDIA_API,
                params={
                    "action": "query",
                    "prop": "extracts",
                    "exintro": 1,
                    "explaintext": 1,
                    "titles": title,
                    "redirects": 1,
                    "format": "json",
                },
            )
            pages = (data.get("query") or {}).get("pages") or {}
            for page in pages.values():
                extract = (page.get("extract") or "").strip()
                if extract:
                    break
        except ProviderError as exc:
            pack.errors.append(f"Wikipedia metni alınamadı: {exc}")

        wikibase_id = ""
        page_url = f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"
        try:
            summary = get_json(f"{WIKIPEDIA_REST}/{title.replace(' ', '_')}")
            wikibase_id = summary.get("wikibase_item") or ""
            page_url = (
                (summary.get("content_urls") or {}).get("desktop", {}).get("page") or page_url
            )
            if not extract:
                extract = (summary.get("extract") or "").strip()
        except ProviderError:
            # Özet ucu erişilemezse extract yeterli; bu kritik değil.
            pass

        if not extract:
            pack.errors.append(f"Wikipedia sayfası bulundu ama metin alınamadı: {title}")
            return None, wikibase_id

        return (
            Source(
                source_id=f"wikipedia:{title.replace(' ', '_')}",
                type="wikipedia",
                title=title,
                url=page_url,
                publisher="Wikipedia",
                excerpt=extract,
                language="en",
            ),
            wikibase_id,
        )

    # ---------------------------------------------------------- Wikidata

    def _wikidata_source(self, entity_id: str, pack: SourcePack) -> Optional[Source]:
        try:
            data = get_json(
                WIKIDATA_API,
                params={
                    "action": "wbgetentities",
                    "ids": entity_id,
                    "props": "labels|descriptions|claims",
                    "languages": "en",
                    "format": "json",
                },
            )
        except ProviderError as exc:
            pack.errors.append(f"Wikidata alınamadı: {exc}")
            return None

        entity = (data.get("entities") or {}).get(entity_id)
        if not entity:
            return None

        label = ((entity.get("labels") or {}).get("en") or {}).get("value", "")
        description = ((entity.get("descriptions") or {}).get("en") or {}).get("value", "")

        claims = entity.get("claims") or {}
        lines: list[str] = []
        referenced_ids: list[str] = []

        for prop_id, prop_label in WIKIDATA_PROPERTIES.items():
            values, refs = self._read_claim(claims.get(prop_id) or [])
            if values:
                lines.append(f"{prop_label}: {', '.join(values)}")
            referenced_ids.extend(refs)

        # Varlık referansları Q-id olarak geliyor; tek toplu istekle etikete çevir.
        if referenced_ids:
            labels = self._resolve_labels(referenced_ids, pack)
            lines = [self._apply_labels(line, labels) for line in lines]

        excerpt_parts = [p for p in (description, *lines) if p]
        if not excerpt_parts:
            return None

        return Source(
            source_id=f"wikidata:{entity_id}",
            type="wikidata",
            title=label or entity_id,
            url=f"https://www.wikidata.org/wiki/{entity_id}",
            publisher="Wikidata",
            excerpt="\n".join(excerpt_parts),
            language="en",
        )

    @staticmethod
    def _read_claim(statements: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
        """Bir özelliğin değerlerini okur. (görünen değerler, çözülecek Q-id'ler)"""
        values: list[str] = []
        entity_refs: list[str] = []
        for statement in statements[:5]:
            snak = (statement.get("mainsnak") or {}).get("datavalue") or {}
            value = snak.get("value")
            if isinstance(value, dict) and "id" in value:
                entity_refs.append(value["id"])
                values.append(value["id"])
            elif isinstance(value, dict) and "time" in value:
                # "+1872-01-01T00:00:00Z" -> "1872"
                match = re.match(r"[+-](\d{1,4})", value["time"])
                values.append(match.group(1) if match else value["time"])
            elif isinstance(value, str):
                values.append(value)
        return values, entity_refs

    def _resolve_labels(self, entity_ids: list[str], pack: SourcePack) -> dict[str, str]:
        unique = list(dict.fromkeys(entity_ids))[:50]
        if not unique:
            return {}
        try:
            data = get_json(
                WIKIDATA_API,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(unique),
                    "props": "labels",
                    "languages": "en",
                    "format": "json",
                },
            )
        except ProviderError as exc:
            pack.errors.append(f"Wikidata etiketleri çözülemedi: {exc}")
            return {}

        labels: dict[str, str] = {}
        for entity_id, entity in (data.get("entities") or {}).items():
            value = ((entity.get("labels") or {}).get("en") or {}).get("value")
            if value:
                labels[entity_id] = value
        return labels

    @staticmethod
    def _apply_labels(line: str, labels: dict[str, str]) -> str:
        for entity_id, label in labels.items():
            line = re.sub(rf"\b{re.escape(entity_id)}\b", label, line)
        return line
