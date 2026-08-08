"""Araştırma servisi: kaynak paketi -> doğrulanmış Türkçe bilgiler.

LLM'in görevi bilgi ÜRETMEK değil, verilen kaynakları Türkçeye çevirip
sınıflandırmaktır. Prompt bunu açıkça dayatır ve çıktı fact_checker ile
kaynaklara karşı denetlenir.
"""

from __future__ import annotations

from typing import Any, Optional

from tablo.config import load_config
from tablo.llm.mpt_llm_adapter import MPTLLMAdapter, get_adapter
from tablo.models import ArtworkCandidate
from tablo.research.fact_checker import evidence_coverage, filter_valid_facts
from tablo.research.source_collector import SourceCollector
from tablo.research_models import Fact, ResearchResult, SourcePack

RESEARCH_PROMPT = """Sen bir sanat tarihi araştırma asistanısın.

Aşağıda bir tablo hakkında GERÇEK kaynaklardan toplanmış metinler var.
Görevin bu kaynaklardaki bilgileri Türkçeye çevirip sınıflandırmak.

MUTLAK KURALLAR:
1. SADECE aşağıdaki kaynaklarda geçen bilgileri kullan. Kendi hafızandan
   bilgi EKLEME. Kaynakta olmayan bir ayrıntıyı yazma.
2. Her bilgiyi üç türden birine ayır:
   - "fact": kaynakta açıkça yazan, doğrulanabilir bilgi. evidence_ids ZORUNLU.
   - "visual_observation": kaynak metinlerinde tarif edilen, tabloda görülen unsur.
   - "interpretation": ressamın amacı veya sembolik anlam hakkında yorum.
3. evidence_ids alanına SADECE aşağıdaki kaynak kimliklerini yaz.
   Kimlik uydurma. Geçerli kimlikler: {valid_ids}
4. Tarihsel açıdan tartışmalı bir bilgi varsa "disputed": true yap ve metni
   "Yaygın inanışa göre" veya "Bazı yorumlara göre" ile başlat.
5. Yorumları kesin tarihsel gerçek gibi yazma.
6. "confidence" alanı:
   - "fact" ve "visual_observation" için "high" veya "medium" kullanabilirsin.
   - "interpretation" için SADECE "medium" veya "low" kullan. Yorum asla
     "high" güvenle işaretlenemez.
7. Türkçe, doğal ve anlaşılır yaz. Akademik jargon kullanma.
8. 8 ile 16 arasında bilgi üret.

TABLO:
Başlık: {title}
Ressam: {artist}
Tarih: {date_text}
Müze: {museum}

KAYNAKLAR:
{sources_block}

SADECE aşağıdaki yapıda geçerli JSON döndür. Açıklama ekleme:
{{
  "facts": [
    {{
      "id": "fact_001",
      "claim_type": "fact",
      "text": "Türkçe bilgi cümlesi",
      "evidence_ids": ["{first_id}"],
      "confidence": "high",
      "disputed": false
    }}
  ]
}}"""


# İngilizce sürüm. Dikkat: Türkçe sürümdeki "Türkçeye çevir" görevi burada YOK.
# Kaynaklar zaten İngilizce toplanıyor (source_collector hepsini language="en"
# ile çekiyor), dolayısıyla İngilizce üretimde çeviri katmanı tamamen düşüyor —
# bu da bir çeviri turunda kaybolan nüansı ve hata yüzeyini ortadan kaldırıyor.
RESEARCH_PROMPT_EN = """You are an art-history research assistant.

Below are texts collected from REAL sources about a painting.
Your task is to extract and classify the information in those sources.

ABSOLUTE RULES:
1. Use ONLY information present in the sources below. Do NOT add anything from
   your own memory. Do not write a detail that is not in the sources.
2. Sort every piece of information into one of three types:
   - "fact": explicitly stated, verifiable information. evidence_ids REQUIRED.
   - "visual_observation": an element of the painting described in the sources.
   - "interpretation": a reading of the painter's intent or symbolic meaning.
3. Put ONLY the source ids listed below into evidence_ids.
   Do not invent ids. Valid ids: {valid_ids}
4. If a claim is historically contested, set "disputed": true and begin the text
   with "It is widely believed" or "According to some interpretations".
5. Do not write interpretations as though they were settled historical fact.
6. The "confidence" field:
   - For "fact" and "visual_observation" you may use "high" or "medium".
   - For "interpretation" use ONLY "medium" or "low". An interpretation can
     never be marked with "high" confidence.
7. Write in clear, natural English. No academic jargon.
8. Produce between 8 and 16 items.

PAINTING:
Title: {title}
Artist: {artist}
Date: {date_text}
Museum: {museum}

SOURCES:
{sources_block}

Return ONLY valid JSON in the structure below. Add no commentary:
{{
  "facts": [
    {{
      "id": "fact_001",
      "claim_type": "fact",
      "text": "An English sentence of information",
      "evidence_ids": ["{first_id}"],
      "confidence": "high",
      "disputed": false
    }}
  ]
}}"""

RESEARCH_PROMPTS_BY_LANGUAGE = {"tr": RESEARCH_PROMPT, "en": RESEARCH_PROMPT_EN}


def build_research_prompt(
    candidate: ArtworkCandidate, pack: SourcePack, language: str = ""
) -> str:
    language = (language or load_config().script.language).lower()
    şablon = RESEARCH_PROMPTS_BY_LANGUAGE.get(language)
    if şablon is None:
        raise ValueError(
            f"Desteklenmeyen araştırma dili: {language!r}. "
            f"Geçerli: {sorted(RESEARCH_PROMPTS_BY_LANGUAGE)}"
        )
    başlık = "KAYNAK" if language == "tr" else "SOURCE"

    usable = pack.usable
    blocks = []
    for source in usable:
        blocks.append(
            f"--- {başlık} [{source.source_id}] ({source.publisher}) ---\n{source.excerpt}"
        )
    valid_ids = ", ".join(f'"{s.source_id}"' for s in usable)
    return şablon.format(
        valid_ids=valid_ids,
        title=candidate.title or "bilinmiyor",
        artist=candidate.artist or "bilinmiyor",
        date_text=candidate.date_text or "bilinmiyor",
        museum=candidate.museum or "bilinmiyor",
        sources_block="\n\n".join(blocks),
        first_id=usable[0].source_id if usable else "met:0",
    )


def parse_facts(payload: Any) -> tuple[list[Fact], list[str]]:
    """LLM cevabını Fact listesine çevirir; bozuk kayıtları uyarıya düşürür."""
    warnings: list[str] = []

    if isinstance(payload, dict):
        raw_items = payload.get("facts")
    elif isinstance(payload, list):
        raw_items = payload
    else:
        raw_items = None

    if not isinstance(raw_items, list):
        raise ValueError("LLM cevabında 'facts' listesi bulunamadı")

    facts: list[Fact] = []
    for index, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            warnings.append(f"{index}. kayıt sözlük değil, atlandı")
            continue
        item.setdefault("id", f"fact_{index:03d}")
        try:
            facts.append(Fact.model_validate(item))
        except Exception as exc:  # noqa: BLE001 - tek bozuk kayıt akışı kesmemeli
            warnings.append(f"{item.get('id', index)} ayrıştırılamadı: {exc}")

    return facts, warnings


def build_research_notes(
    candidate: ArtworkCandidate, pack: SourcePack, facts: list[Fact], warnings: list[str]
) -> str:
    """research_notes.md — insan tarafından okunabilir araştırma özeti."""
    coverage = evidence_coverage(facts, pack)

    lines = [
        f"# {candidate.title or 'İsimsiz eser'}",
        "",
        f"- **Ressam:** {candidate.artist or 'bilinmiyor'}",
        f"- **Tarih:** {candidate.date_text or 'bilinmiyor'}",
        f"- **Müze:** {candidate.museum}",
        f"- **Kaynak kimliği:** `{candidate.source_id}`",
        f"- **Lisans:** {candidate.license.license_name}",
        f"- **Eser sayfası:** {candidate.source_url}",
        "",
        "## Kaynaklar",
        "",
    ]

    for source in pack.sources:
        used = coverage.get(source.source_id, 0)
        lines.append(
            f"- `{source.source_id}` — [{source.title or source.publisher}]({source.url}) "
            f"({source.type}, {used} bilgide dayanak)"
        )

    if pack.errors:
        lines += ["", "### Kaynak toplama uyarıları", ""]
        lines += [f"- {e}" for e in pack.errors]

    for claim_type, heading in (
        ("fact", "Doğrulanmış bilgiler"),
        ("visual_observation", "Görsel gözlemler"),
        ("interpretation", "Yorumlar"),
    ):
        group = [f for f in facts if f.claim_type == claim_type]
        if not group:
            continue
        lines += ["", f"## {heading}", ""]
        for fact in group:
            evidence = ", ".join(f"`{e}`" for e in fact.evidence_ids) or "—"
            flag = " ⚠️ tartışmalı" if fact.disputed else ""
            lines.append(f"- **{fact.id}**{flag} ({fact.confidence}) {fact.text}")
            lines.append(f"  - Kaynak: {evidence}")

    if warnings:
        lines += ["", "## Elenen bilgiler", ""]
        lines += [f"- {w}" for w in warnings]

    return "\n".join(lines) + "\n"


class ResearchService:
    def __init__(
        self,
        adapter: Optional[MPTLLMAdapter] = None,
        collector: Optional[SourceCollector] = None,
    ):
        self.adapter = adapter or get_adapter()
        self.collector = collector or SourceCollector()

    def collect_sources(self, candidate: ArtworkCandidate) -> SourcePack:
        return self.collector.collect(candidate)

    def research(
        self, candidate: ArtworkCandidate, pack: Optional[SourcePack] = None
    ) -> tuple[SourcePack, ResearchResult]:
        pack = pack or self.collect_sources(candidate)

        if not pack.usable:
            raise ValueError(
                "Bu eser için kullanılabilir kaynak bulunamadı. "
                "Senaryo yazmak için en az bir kaynak gerekir."
            )

        prompt = build_research_prompt(candidate, pack)
        payload = self.adapter.complete_json(prompt)

        facts, parse_warnings = parse_facts(payload)
        valid_facts, check_warnings = filter_valid_facts(facts, pack)

        result = ResearchResult(
            artwork_id=candidate.source_id,
            facts=valid_facts,
            warnings=parse_warnings + check_warnings,
            llm_provider=self.adapter.provider_name,
        )
        result.notes = build_research_notes(candidate, pack, valid_facts, result.warnings)
        return pack, result
