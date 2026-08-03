"""Yerel Ollama görme modeli istemcisi.

Öncelikli model: qwen2.5vl:7b
Düşük donanım alternatifi: qwen2.5vl:3b
Model adı config üzerinden değiştirilebilir (config.toml -> [vision] model).

Ollama'nın Python paketi KULLANILMAZ; MoneyPrinterTurbo da Ollama'yı düz HTTP
üzerinden konuşuyor ve yeni bağımlılık eklememek MD şartı.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import requests

from tablo.config import load_config
from tablo.llm.mpt_llm_adapter import extract_json
from tablo.vision.base import VisionNotAvailableError, VisionProvider
from tablo.vision_models import BBox, Region, RegionSet

# Prompt BİLEREK İngilizce: qwen2.5vl'nin Türkçe üretimi bozuk çıkıyordu
# ("yüzlerinin yok olan adam") ve talimat takibi İngilizcede belirgin şekilde
# daha iyi. Arayüz için Türkçe etiketler sahne eşleştirme LLM'inden gelir.
REGION_PROMPT = """You are looking at a painting. Examine the image carefully
and find the regions worth narrating in a short video about this artwork.

Artwork: {title}
Artist: {artist}

RULES:
1. Describe ONLY what you ACTUALLY SEE in the image. Never guess or invent.
2. Find at least {min_regions} and at most {max_regions} regions.
3. Each region must cover a DIFFERENT part of the painting.
4. EVERY "label" MUST BE UNIQUE. Never reuse a label; distinguish similar
   subjects by their position ("boat in the foreground", "ship on the horizon").
5. "visible_details" must be different for every region; never repeat the
   same list.
6. Prefer people, faces, hands, gestures, objects and events. Do not output
   empty sky or plain ground.
7. Regions must have a reasonable size: width and height at least 80.
   No thin strips or tiny dots.
8. Coordinates use an INTEGER grid from 0 to 1000, where 0 is the left/top
   edge and 1000 is the right/bottom edge:
   x = 0 at the left edge, 500 in the middle, 1000 at the right edge
   y = 0 at the top edge, 500 in the middle, 1000 at the bottom edge
   width, height = region size on the same 0-1000 grid
9. x + width must not exceed 1000; y + height must not exceed 1000.
10. Spread the regions across the WHOLE picture. If a subject is on the right
    half of the painting, its x must be greater than 500. Do not put every
    region near the left edge.
11. Write "label" and "visible_details" in short, plain English.

Return ONLY valid JSON in the structure below, no explanations.

⚠️ THE EXAMPLE CONTENT BELONGS TO A DIFFERENT PAINTING. Do not copy its
labels, details or COORDINATES; produce every value from your own
observation. The example only shows the expected scale of the numbers.

{{
  "regions": [
    {{
      "id": "region_01",
      "label": "woman standing by the window",
      "description": "Left half of the painting, a woman facing the window",
      "bbox": {{"x": 140, "y": 210, "width": 290, "height": 520}},
      "confidence": 0.88,
      "visible_details": ["letter in her hand", "light from the window"]
    }},
    {{
      "id": "region_02",
      "label": "bowl of fruit on the table",
      "description": "Lower middle area, a bowl on the table",
      "bbox": {{"x": 460, "y": 630, "width": 220, "height": 180}},
      "confidence": 0.75,
      "visible_details": ["tipped glass", "red tablecloth"]
    }}
  ]
}}"""

# Model gerçekten bakmak yerine örneği yapıştırırsa bu değerler geri döner.
# Yer tutucu izleri de (köşeli parantez) aynı amaca hizmet eder.
_TEMPLATE_MARKERS = ("[", "]")
_EXAMPLE_BBOXES = (
    (0.14, 0.21, 0.29, 0.52),
    (0.46, 0.63, 0.22, 0.18),
)
_EXAMPLE_LABELS = {"woman standing by the window", "bowl of fruit on the table"}


class OllamaVisionProvider(VisionProvider):
    id = "ollama"
    name = "Ollama (yerel görme modeli)"

    def __init__(self, base_url: str = "", model: str = ""):
        cfg = load_config().vision
        self.base_url = (base_url or cfg.base_url).rstrip("/")
        self.model = model or cfg.model
        self.timeout = cfg.timeout

    # ------------------------------------------------------------ erişim

    def _installed_models(self) -> list[str]:
        response = requests.get(f"{self.base_url}/api/tags", timeout=8)
        response.raise_for_status()
        return [m.get("name", "") for m in (response.json().get("models") or [])]

    def is_available(self) -> tuple[bool, str]:
        """Uygulamayı çökertmeden Ollama durumunu bildirir."""
        try:
            models = self._installed_models()
        except requests.RequestException:
            return False, (
                f"Ollama servisine ulaşılamadı ({self.base_url}).\n"
                "Kurulum: https://ollama.com/download — kurduktan sonra Ollama "
                "arka planda çalışır durumda olmalı."
            )

        if not any(m == self.model or m.startswith(f"{self.model.split(':')[0]}:") for m in models):
            return False, (
                f"'{self.model}' modeli kurulu değil.\n"
                f"Kurmak için:  ollama pull {self.model}\n"
                f"Kurulu modeller: {', '.join(models) or 'yok'}"
            )
        return True, f"{self.model} hazır"

    # ------------------------------------------------------------ tespit

    @staticmethod
    def _encode_image(image_path: Path) -> str:
        return base64.b64encode(image_path.read_bytes()).decode("ascii")

    def detect_regions(self, image_path: Path, artwork_context: dict[str, Any]) -> RegionSet:
        available, message = self.is_available()
        if not available:
            raise VisionNotAvailableError(message)

        cfg = load_config().vision
        prompt = REGION_PROMPT.format(
            title=artwork_context.get("title") or "bilinmiyor",
            artist=artwork_context.get("artist") or "bilinmiyor",
            min_regions=cfg.min_regions,
            max_regions=cfg.max_regions,
        )

        payload = {
            "model": self.model,
            "prompt": prompt,
            "images": [self._encode_image(image_path)],
            "stream": False,
            "format": "json",
            "options": {
                # Çok düşük sıcaklık modeli tekrar döngüsüne sokuyordu (aynı
                # etiketi ve ayrıntı listesini üst üste yazıyordu).
                "temperature": 0.45,
                # Varsayılan sınırlar 12 bölgelik JSON'u ORTASINDA KESİYOR.
                # Kesilen cevap ayrıştırılamayınca sistem gereksiz yere yedeğe
                # düşüyordu; bu yüzden çıktı ve bağlam sınırı açıkça büyütüldü.
                "num_predict": 3072,
                "num_ctx": 8192,
            },
        }

        try:
            response = requests.post(
                f"{self.base_url}/api/generate", json=payload, timeout=self.timeout
            )
            response.raise_for_status()
            raw = response.json().get("response", "")
        except requests.RequestException as exc:
            raise VisionNotAvailableError(
                f"Ollama isteği başarısız: {exc}\n"
                f"Model çok büyükse veya bellek yetmiyorsa daha küçük bir model deneyin "
                f"(config.toml -> [vision] model = \"qwen2.5vl:3b\")."
            ) from exc

        regions, warnings = parse_regions(raw)
        return RegionSet(
            artwork_id=artwork_context.get("artwork_id", ""),
            regions=regions,
            method="ollama",
            model_name=self.model,
            warnings=warnings,
        )


def salvage_region_objects(raw: str) -> list[dict[str, Any]]:
    """Yarıda kesilmiş cevaptan TAMAMLANMIŞ bölge nesnelerini kurtarır.

    Görme modeli uzun listelerde çıktı sınırına takılıp JSON'u ortasında
    bırakabiliyor. Böyle bir durumda 9 sağlam bölgeyi çöpe atıp kompozisyon
    tahminine düşmek yerine sağlamları kullanmak çok daha iyi.
    """
    objects: list[dict[str, Any]] = []
    # Bölge nesneleri {"regions": [...]} içinde YUVALIDIR; sadece en dış
    # seviyeyi izlemek hiçbirini yakalamaz. Bu yüzden her açılış bir yığına
    # itilir ve kapanan HER nesne aday olarak denenir.
    starts: list[int] = []
    in_string = False
    escaped = False

    for index, char in enumerate(raw):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == "{":
            starts.append(index)
        elif char == "}" and starts:
            start = starts.pop()
            try:
                candidate = json.loads(raw[start : index + 1])
            except json.JSONDecodeError:
                continue
            # Yalnızca bbox TAŞIYAN nesneler bölgedir. Bu filtre hem sarmalayıcı
            # {"regions": [...]} nesnesini hem de bbox'ın kendisini eler.
            if isinstance(candidate, dict) and isinstance(candidate.get("bbox"), dict):
                objects.append(candidate)

    return objects


def parse_regions(raw: str) -> tuple[list[Region], list[str]]:
    """Model cevabını Region listesine çevirir; bozuk kayıtları uyarıya düşürür."""
    warnings: list[str] = []

    items: Any = None
    try:
        payload = extract_json(raw)
        if isinstance(payload, dict):
            items = payload.get("regions")
        elif isinstance(payload, list):
            items = payload
    except Exception:  # noqa: BLE001 - kesilmiş cevabı kurtarmayı dene
        salvaged = salvage_region_objects(raw)
        if salvaged:
            warnings.append(
                f"Görme modeli cevabı yarıda kesilmişti; tamamlanmış {len(salvaged)} "
                "bölge kurtarıldı."
            )
            items = salvaged
        else:
            raise ValueError("Görme modeli geçerli JSON döndürmedi") from None

    if not isinstance(items, list):
        raise ValueError("Görme modeli cevabında 'regions' listesi bulunamadı")

    regions: list[Region] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            warnings.append(f"{index}. bölge sözlük değil, atlandı")
            continue
        item.setdefault("id", f"region_{index:02d}")

        bbox_raw = item.get("bbox")
        if not isinstance(bbox_raw, dict):
            warnings.append(f"{item['id']}: bbox yok, atlandı")
            continue

        # Model şablonu doldurmak yerine olduğu gibi geri yazabiliyor.
        if _looks_like_template(item):
            warnings.append(f"{item['id']}: prompt şablonu kopyalanmış, atlandı")
            continue

        normalized, note = _normalize_bbox_values(bbox_raw)
        if normalized is None:
            warnings.append(f"{item['id']}: bbox okunamadı, atlandı")
            continue
        if note:
            item.setdefault("adjustments", []).append(note)
        item["bbox"] = normalized

        try:
            regions.append(Region.model_validate(item))
        except Exception as exc:  # noqa: BLE001 - tek bozuk bölge akışı kesmemeli
            warnings.append(f"{item.get('id', index)} ayrıştırılamadı: {exc}")

    return regions, warnings


def _looks_like_template(item: dict[str, Any]) -> bool:
    """Model, doldurması gereken şablonu olduğu gibi geri yazdı mı?

    Gerçek olay: prompt'ta somut bir örnek verildiğinde qwen2.5vl görüntüye
    bakmak yerine örnekteki etiketi ve koordinatları birebir kopyalıyordu.
    Şablon artık köşeli parantezli yer tutucular içeriyor; kopyalandığında
    bu izler cevapta görünür.
    """
    texts = [str(item.get("label", "")), str(item.get("description", ""))]
    texts.extend(str(d) for d in (item.get("visible_details") or []))
    if any(all(marker in text for marker in _TEMPLATE_MARKERS) for text in texts):
        return True

    if str(item.get("label", "")).strip().lower() in _EXAMPLE_LABELS:
        return True

    bbox = item.get("bbox") or {}
    try:
        values = tuple(float(bbox.get(k, 0)) for k in ("x", "y", "width", "height"))
    except (TypeError, ValueError):
        return False

    if values[2] == 0.0 and values[3] == 0.0:
        return True

    # Örnekteki koordinatların birebir dönmesi, modelin görüntüye bakmadığının
    # en net göstergesi.
    return any(
        all(abs(value - reference) < 1e-6 for value, reference in zip(values, example))
        for example in _EXAMPLE_BBOXES
    )


def _normalize_bbox_values(bbox: dict[str, Any]) -> tuple[dict[str, float] | None, str]:
    """bbox değerlerini 0-1 aralığına getirir.

    Görme modelleri sık sık koordinatları 0-1 yerine 0-1000 veya piksel olarak
    döndürüyor. 1'i aşan değerler görülürse ölçek tahmin edilip düzeltilir.
    """
    try:
        values = {key: float(bbox[key]) for key in ("x", "y", "width", "height")}
    except (KeyError, TypeError, ValueError):
        return None, ""

    largest = max(abs(v) for v in values.values())
    if largest <= 1.0:
        return values, ""

    # 1.2 gibi değerler farklı bir ölçek DEĞİL, sınırı biraz aşmış normalize
    # koordinattır; 100'e bölmek onları 0.012'ye indirip bölgeyi yok ediyordu.
    # Yalnızca açık biçimde başka ölçekte olanlar dönüştürülür.
    if largest <= 2.0:
        # Sınırı biraz aşan değerler BBox doğrulamasını patlatıp bölgeyi
        # tamamen düşürüyordu; aralığa oturtulup elemeyi sanitize_bbox yapar.
        clamped = {
            "x": min(max(values["x"], 0.0), 1.0),
            "y": min(max(values["y"], 0.0), 1.0),
            "width": min(max(values["width"], 0.01), 1.0),
            "height": min(max(values["height"], 0.01), 1.0),
        }
        return clamped, "koordinatlar görsel sınırlarına oturtuldu"

    divisor = 1000.0 if largest > 100 else 100.0
    scaled = {key: value / divisor for key, value in values.items()}
    return scaled, f"koordinatlar 0-{int(divisor)} ölçeğinden normalize edildi"
