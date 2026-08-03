"""Storyboard üretimi.

Akış: doğrulanmış bilgiler -> LLM -> yapılandırılmış sahneler -> doğrulama.
Doğrulama hata verirse modele bir düzeltme turu tanınır.
"""

from __future__ import annotations

from typing import Any, Optional

from tablo.llm.mpt_llm_adapter import MPTLLMAdapter, get_adapter
from tablo.models import ArtworkCandidate
from tablo.research_models import Fact, Scene, SourcePack, Storyboard
from tablo.script.prompt_builder import build_storyboard_prompt
from tablo.script.validators import validate_storyboard


class StoryboardError(RuntimeError):
    """Storyboard üretilemedi veya doğrulamadan geçemedi."""


def parse_storyboard(
    payload: Any,
    candidate: ArtworkCandidate,
    duration_seconds: int,
    llm_provider: str = "",
) -> tuple[Storyboard, list[str]]:
    """LLM cevabını Storyboard'a çevirir; bozuk sahneleri uyarıya düşürür."""
    warnings: list[str] = []

    if not isinstance(payload, dict):
        raise StoryboardError("LLM cevabı sözlük değil")

    raw_scenes = payload.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise StoryboardError("LLM cevabında 'scenes' listesi bulunamadı")

    scenes: list[Scene] = []
    for index, item in enumerate(raw_scenes, start=1):
        if not isinstance(item, dict):
            warnings.append(f"{index}. sahne sözlük değil, atlandı")
            continue
        item.setdefault("scene_id", f"scene_{index:03d}")
        item.setdefault("order", index)
        try:
            scenes.append(Scene.model_validate(item))
        except Exception as exc:  # noqa: BLE001 - tek bozuk sahne akışı kesmemeli
            warnings.append(f"{item.get('scene_id', index)} ayrıştırılamadı: {exc}")

    if not scenes:
        raise StoryboardError("Hiçbir sahne ayrıştırılamadı")

    # Bozuk sahne atıldıysa sıra numaralarında boşluk kalır; yeniden numaralandır.
    scenes.sort(key=lambda s: s.order)
    for position, scene in enumerate(scenes, start=1):
        scene.order = position

    storyboard = Storyboard(
        title=str(payload.get("title") or candidate.title or "İsimsiz"),
        artwork_id=candidate.source_id,
        target_duration_seconds=duration_seconds,
        scenes=scenes,
        llm_provider=llm_provider,
    )
    return storyboard, warnings


class StoryboardGenerator:
    def __init__(self, adapter: Optional[MPTLLMAdapter] = None):
        self.adapter = adapter or get_adapter()

    def generate(
        self,
        candidate: ArtworkCandidate,
        facts: list[Fact],
        pack: SourcePack,
        duration_seconds: int = 60,
        repair_attempts: int = 1,
    ) -> tuple[Storyboard, list[str]]:
        """(storyboard, uyarılar) döner. Doğrulama hatası kalırsa exception."""
        prompt = build_storyboard_prompt(candidate, facts, pack, duration_seconds)
        all_warnings: list[str] = []
        last_errors: list[str] = []

        for attempt in range(repair_attempts + 1):
            payload = self.adapter.complete_json(prompt)
            storyboard, parse_warnings = parse_storyboard(
                payload, candidate, duration_seconds, self.adapter.provider_name
            )
            errors, warnings = validate_storyboard(storyboard, pack)
            all_warnings = parse_warnings + warnings

            if not errors:
                return storyboard, all_warnings

            last_errors = errors
            if attempt < repair_attempts:
                prompt = (
                    f"{prompt}\n\n"
                    "ÖNCEKİ CEVABINDA ŞU HATALAR VARDI, DÜZELTEREK YENİDEN YAZ:\n"
                    + "\n".join(f"- {e}" for e in errors)
                )

        raise StoryboardError(
            "Storyboard doğrulamadan geçemedi:\n" + "\n".join(f"- {e}" for e in last_errors)
        )
