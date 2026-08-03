"""Sahne ↔ bölge eşleştirme.

Her sahne tablodaki belirli bir bölgeyle eşleşmeli (kabul kriteri 9).

İki katman:

1. LLM eşleştirme (birincil) — MPT'nin ayarlı LLM'i sahne anlatımı ile bölge
   içeriğini ANLAMSAL olarak eşler ve bölgeler için Türkçe arayüz etiketi
   üretir. Kelime örtüşmesi bu işi yapısal olarak çözemiyordu: "Jüpiter
   yıldırım fırlatıyor" ile "flying god hurling a thunderbolt" arasında ortak
   kelime yok (9 sahnenin 6'sı eşleşemiyordu).

2. Kelime örtüşmesi (yedek) — LLM ayarlı değilse veya çökerse devreye girer;
   anlamlı eşleşme bulunamayan sahneler bölgeler arasında sırayla dağıtılır.
"""

from __future__ import annotations

import re
from typing import Optional

from tablo.research_models import Camera, Scene, Storyboard
from tablo.vision.crop_calculator import build_motion_crops
from tablo.vision_models import Region, RegionSet

# Türkçe + İngilizce dolgu kelimeleri (bölge etiketleri İngilizce üretiliyor).
STOPWORDS = {
    "bir", "bu", "şu", "o", "ve", "ile", "de", "da", "için", "gibi", "daha",
    "çok", "en", "ama", "ancak", "ki", "mi", "ne", "her", "tüm", "olan",
    "tablonun", "tabloda", "tablo", "resmin", "resimde", "ekranda", "görünen",
    "the", "a", "an", "of", "in", "on", "at", "and", "or", "with", "from",
    "this", "that", "for", "are", "is", "was", "by", "to", "near", "over",
    "under", "into",
}

MATCH_PROMPT = """Sen kısa dikey videolar için çalışan bir görsel yönetmensin.

Bir tablo üzerinde çekim yapıyoruz. Elimizde sahne anlatımları ve tabloda
tespit edilmiş bölgeler var. Görevin: her sahneyi, anlatımıyla en iyi örtüşen
bölgeyle eşleştirmek.

SAHNELER:
{scenes_block}

BÖLGELER (etiketler İngilizce olabilir):
{regions_block}

KURALLAR:
1. Her sahneye TAM OLARAK BİR region_id ata; hiçbir sahneyi atlama.
2. SADECE yukarıdaki region_id değerlerini kullan; yeni id uydurma.
3. Sahnenin anlattığı unsuru gerçekten gösteren bölgeyi seç.
4. Uygun bir bölge yoksa tablonun genelini gösteren bölgeyi seç.
5. Mümkünse art arda iki sahnede aynı bölgeyi kullanma; kamera tabloyu gezsin.
6. Ayrıca "region_labels" alanında her bölge için kısa, doğal bir TÜRKÇE
   etiket üret (arayüzde gösterilecek).

SADECE geçerli JSON döndür, açıklama ekleme:
{{
  "assignments": [
    {{"scene_id": "scene_001", "region_id": "region_03"}}
  ],
  "region_labels": {{
    "region_01": "kısa Türkçe etiket"
  }}
}}"""


# ------------------------------------------------------------------ yardımcı


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[\wçğıöşüÇĞİÖŞÜ]+", (text or "").lower(), flags=re.UNICODE)
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def score_match(scene_text: str, region_text: str) -> float:
    """0-1 arası benzerlik. Ortak kelime oranı (yedek katman için)."""
    scene_tokens = _tokens(scene_text)
    region_tokens = _tokens(region_text)
    if not scene_tokens or not region_tokens:
        return 0.0
    return len(scene_tokens & region_tokens) / len(scene_tokens | region_tokens)


def _guard(region_set: RegionSet) -> Optional[list[str]]:
    """Eşleştirme yapılamayacak durumlar; None dönerse devam edilebilir."""
    if not region_set.regions:
        return ["Bölge bulunamadı; sahneler eşleştirilemedi"]
    if region_set.image_width <= 0 or region_set.image_height <= 0:
        return ["Görsel boyutu bilinmiyor; kadraj hesaplanamadı"]
    return None


def _apply_region(scene: Scene, region: Region, region_set: RegionSet) -> None:
    """Sahneye bölgeyi atar ve kamera kadrajlarını hesaplar."""
    scene.region_id = region.id
    start_crop, end_crop = build_motion_crops(
        region.bbox, region_set.image_width, region_set.image_height, scene.camera.motion
    )
    scene.camera = Camera(motion=scene.camera.motion, start_crop=start_crop, end_crop=end_crop)


def _best_token_region(scene: Scene, region_set: RegionSet, index: int) -> Region:
    """Kelime örtüşmesine göre en iyi bölge; hiç yoksa sırayla dağıt."""
    scene_text = f"{scene.visual_target} {scene.narration}"
    scored = sorted(
        ((score_match(scene_text, r.searchable_text), r) for r in region_set.regions),
        key=lambda pair: pair[0],
        reverse=True,
    )
    if scored and scored[0][0] > 0.0:
        return scored[0][1]
    return region_set.regions[index % len(region_set.regions)]


# ------------------------------------------------------- 1. katman: LLM


def build_match_prompt(storyboard: Storyboard, region_set: RegionSet) -> str:
    scenes_block = "\n".join(
        f'- {scene.scene_id}: ANLATIM: "{scene.narration}"'
        + (f' | GÖRSEL HEDEF: "{scene.visual_target}"' if scene.visual_target else "")
        for scene in sorted(storyboard.scenes, key=lambda s: s.order)
    )

    region_lines = []
    for region in region_set.regions:
        line = f"- {region.id}: {region.label}"
        if region.description:
            line += f" — {region.description}"
        if region.visible_details:
            line += f" (görülen: {', '.join(region.visible_details[:5])})"
        region_lines.append(line)

    return MATCH_PROMPT.format(
        scenes_block=scenes_block, regions_block="\n".join(region_lines)
    )


def match_scenes_with_llm(
    storyboard: Storyboard, region_set: RegionSet, adapter
) -> list[str]:
    """LLM ile anlamsal eşleştirme. Cevap kullanılamazsa exception fırlatır."""
    payload = adapter.complete_json(build_match_prompt(storyboard, region_set))
    if not isinstance(payload, dict):
        raise ValueError("LLM eşleştirme cevabı sözlük değil")

    raw_assignments = payload.get("assignments")
    if not isinstance(raw_assignments, list) or not raw_assignments:
        raise ValueError("LLM cevabında 'assignments' listesi yok")

    mapping: dict[str, str] = {}
    for item in raw_assignments:
        if isinstance(item, dict):
            mapping[str(item.get("scene_id", ""))] = str(item.get("region_id", ""))

    warnings: list[str] = []
    scenes = sorted(storyboard.scenes, key=lambda s: s.order)
    for index, scene in enumerate(scenes):
        region_id = mapping.get(scene.scene_id, "")
        region = region_set.get(region_id) if region_id else None
        if region is None:
            # Tek geçersiz atama tüm eşleştirmeyi düşürmesin.
            region = _best_token_region(scene, region_set, index)
            warnings.append(
                f"{scene.scene_id}: LLM geçersiz bölge verdi ({region_id or 'boş'}), "
                f"{region.id} atandı"
            )
        _apply_region(scene, region, region_set)

    # Türkçe arayüz etiketleri — aynı çağrıdan bedavaya gelir.
    labels = payload.get("region_labels")
    if isinstance(labels, dict):
        for region_id, text in labels.items():
            region = region_set.get(str(region_id))
            if region is not None and isinstance(text, str) and text.strip():
                region.label_tr = text.strip()

    return warnings


# ------------------------------------------- 2. katman: kelime örtüşmesi


def match_scenes_to_regions(
    storyboard: Storyboard,
    region_set: RegionSet,
    prefer_unique: bool = True,
) -> list[str]:
    """Kelime örtüşmesiyle eşleştirme (yedek katman).

    prefer_unique=True iken aynı bölge arka arkaya kullanılmaz; video tek bir
    yere kilitlenmek yerine tabloyu gezer.
    """
    guard = _guard(region_set)
    if guard is not None:
        return guard

    warnings: list[str] = []
    used: list[str] = []
    scenes = sorted(storyboard.scenes, key=lambda s: s.order)

    for index, scene in enumerate(scenes):
        scene_text = f"{scene.visual_target} {scene.narration}"

        scored = sorted(
            ((score_match(scene_text, r.searchable_text), r) for r in region_set.regions),
            key=lambda pair: pair[0],
            reverse=True,
        )

        chosen: Optional[Region] = None
        if scored and scored[0][0] > 0.0:
            for score, region in scored:
                if score <= 0.0:
                    break
                if prefer_unique and used and region.id == used[-1]:
                    continue
                chosen = region
                break

        if chosen is None:
            chosen = region_set.regions[index % len(region_set.regions)]
            if prefer_unique and used and chosen.id == used[-1] and len(region_set.regions) > 1:
                chosen = region_set.regions[(index + 1) % len(region_set.regions)]
            warnings.append(
                f"{scene.scene_id}: metin eşleşmesi bulunamadı, sırayla {chosen.id} atandı"
            )

        _apply_region(scene, chosen, region_set)
        used.append(chosen.id)

    return warnings


# --------------------------------------------------------------- giriş


def match_scenes(
    storyboard: Storyboard, region_set: RegionSet, adapter=None
) -> list[str]:
    """Eşleştirmenin tek giriş noktası: önce LLM, olmuyorsa kelime örtüşmesi."""
    guard = _guard(region_set)
    if guard is not None:
        return guard

    if adapter is None:
        from tablo.llm.mpt_llm_adapter import get_adapter

        adapter = get_adapter()

    try:
        return match_scenes_with_llm(storyboard, region_set, adapter)
    except Exception as exc:  # noqa: BLE001 - LLM her türlü hatada yedeğe düşülür
        warnings = [
            f"LLM eşleştirme kullanılamadı ({type(exc).__name__}: {exc}); "
            "kelime eşleşmesine düşüldü."
        ]
        return warnings + match_scenes_to_regions(storyboard, region_set)


# ------------------------------------------------- kullanıcı düzenlemesi


def set_scene_region(
    storyboard: Storyboard, scene_id: str, region_set: RegionSet, region_id: str
) -> None:
    """Kullanıcı bir sahnenin bölgesini elle değiştirdiğinde çağrılır."""
    scene = next((s for s in storyboard.scenes if s.scene_id == scene_id), None)
    if scene is None:
        raise ValueError(f"Sahne bulunamadı: {scene_id}")

    region = region_set.get(region_id)
    if region is None:
        raise ValueError(f"Bölge bulunamadı: {region_id}")

    _apply_region(scene, region, region_set)


def set_scene_motion(
    storyboard: Storyboard, scene_id: str, region_set: RegionSet, motion: str
) -> None:
    """Kamera hareketi değişince kadrajlar yeniden hesaplanmalı."""
    scene = next((s for s in storyboard.scenes if s.scene_id == scene_id), None)
    if scene is None:
        raise ValueError(f"Sahne bulunamadı: {scene_id}")
    if not scene.region_id:
        raise ValueError(f"{scene_id}: önce bir bölge atanmalı")

    region = region_set.get(scene.region_id)
    if region is None:
        raise ValueError(f"Bölge bulunamadı: {scene.region_id}")

    scene.camera = Camera(motion=motion)
    _apply_region(scene, region, region_set)
