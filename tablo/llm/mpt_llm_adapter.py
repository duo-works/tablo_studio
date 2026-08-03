"""MoneyPrinterTurbo LLM adaptörü.

MD şartı: yeni ve zorunlu bir ücretli LLM API'si EKLENMEZ. MPT'de hâlihazırda
ayarlı olan sağlayıcı kullanılır (config.toml -> [app] llm_provider).

MPT'nin `generate_script` / `generate_terms` fonksiyonları video-üretimine özel
prompt iskeleti ekliyor; bize genel amaçlı ham metin lazım. Bu yüzden
`llm._generate_response(prompt) -> str` kullanılıyor. Bu fonksiyon private
(alt çizgili) olduğundan varlığı çalışma anında denetlenir ve yoksa anlaşılır
hata verilir — MPT güncellemesi sessizce bozmasın.

Bu katmanın MPT'ye eklediği tek şey: JSON çıkarma, onarma ve doğrulama.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from tablo.mpt_bridge import MPTNotFoundError, import_mpt


class LLMNotConfiguredError(RuntimeError):
    """MPT'de LLM ayarlanmamış veya erişilemiyor."""


class LLMResponseError(RuntimeError):
    """LLM cevabı beklenen yapıda değil."""


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def strip_code_fence(text: str) -> str:
    """```json ... ``` sarmalını temizler."""
    if not text:
        return ""
    match = _FENCE_RE.search(text)
    return match.group(1).strip() if match else text.strip()


def extract_json(text: str) -> Any:
    """LLM cevabından JSON çıkarır.

    Modeller sık sık JSON'un önüne/arkasına açıklama ekliyor; bu yüzden önce
    kod bloğu, sonra doğrudan ayrıştırma, en son ilk dengeli { } / [ ] bloğu
    denenir.
    """
    cleaned = strip_code_fence(text)
    if not cleaned:
        raise LLMResponseError("LLM boş cevap döndürdü")

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        if start == -1:
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(cleaned)):
            char = cleaned[index]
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
            elif char == opener:
                depth += 1
            elif char == closer:
                depth -= 1
                if depth == 0:
                    candidate = cleaned[start : index + 1]
                    try:
                        return json.loads(candidate)
                    except json.JSONDecodeError:
                        break

    raise LLMResponseError(f"LLM cevabından JSON çıkarılamadı: {cleaned[:300]}")


class MPTLLMAdapter:
    """MPT'nin ayarlı LLM sağlayıcısına ince bir köprü."""

    def __init__(self) -> None:
        self._llm: Any = None
        self._config: Any = None

    # --------------------------------------------------------------- kurulum

    def _load(self) -> None:
        if self._llm is not None:
            return
        try:
            self._llm = import_mpt("app.services.llm")
            self._config = import_mpt("app.config.config")
        except MPTNotFoundError as exc:
            raise LLMNotConfiguredError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - import zinciri geniş
            raise LLMNotConfiguredError(
                f"MoneyPrinterTurbo LLM servisi import edilemedi: {type(exc).__name__}: {exc}"
            ) from exc

        if not hasattr(self._llm, "_generate_response"):
            raise LLMNotConfiguredError(
                "MoneyPrinterTurbo'nun app/services/llm.py dosyasında "
                "`_generate_response` bulunamadı. MPT sürümü değişmiş olabilir; "
                "Tablo Modu LLM adaptörünün güncellenmesi gerekiyor."
            )

    @property
    def provider_name(self) -> str:
        try:
            self._load()
        except LLMNotConfiguredError:
            return ""
        return str(self._config.app.get("llm_provider", "")).lower()

    def status(self) -> dict[str, Any]:
        """UI'da gösterilecek durum. Asla exception fırlatmaz."""
        info: dict[str, Any] = {"ready": False, "provider": "", "model": "", "error": ""}
        try:
            self._load()
        except LLMNotConfiguredError as exc:
            info["error"] = str(exc)
            return info

        provider = str(self._config.app.get("llm_provider", "")).lower()
        info["provider"] = provider
        if not provider:
            info["error"] = (
                "MoneyPrinterTurbo'da LLM sağlayıcısı seçilmemiş. "
                "MPT WebUI'sinden bir sağlayıcı ve API anahtarı ayarlayın."
            )
            return info

        info["model"] = str(self._config.app.get(f"{provider}_model_name", ""))
        api_key = str(self._config.app.get(f"{provider}_api_key", ""))
        # Ollama yerel çalışır, anahtar istemez.
        if not api_key and provider != "ollama":
            info["error"] = (
                f"'{provider}' sağlayıcısı için API anahtarı ayarlanmamış. "
                f"MoneyPrinterTurbo config.toml içinde {provider}_api_key alanını doldurun."
            )
            return info

        info["ready"] = True
        return info

    # ---------------------------------------------------------------- üretim

    def complete(self, prompt: str) -> str:
        """Ham metin üretimi. MPT'nin kendi retry mantığını kullanır."""
        self._load()
        status = self.status()
        if not status["ready"]:
            raise LLMNotConfiguredError(status["error"] or "LLM hazır değil")

        response = self._llm._generate_response(prompt)
        if not isinstance(response, str) or not response.strip():
            raise LLMResponseError("LLM boş cevap döndürdü")

        # MPT hataları metin olarak döndürebiliyor; sessizce geçmesin.
        if response.strip().startswith("Error:"):
            raise LLMResponseError(f"LLM hata döndürdü: {response.strip()[:300]}")
        return response

    def complete_json(self, prompt: str, retries: int = 2) -> Any:
        """JSON çıktı üretir; ayrıştırılamazsa modele düzeltme şansı verir."""
        last_error: Optional[Exception] = None
        current_prompt = prompt

        for attempt in range(retries + 1):
            try:
                raw = self.complete(current_prompt)
                return extract_json(raw)
            except LLMResponseError as exc:
                last_error = exc
                if attempt < retries:
                    current_prompt = (
                        f"{prompt}\n\n"
                        "ÖNEMLİ: Önceki cevabın geçerli JSON değildi. "
                        "SADECE geçerli JSON döndür. Açıklama, giriş cümlesi veya "
                        "kod bloğu işareti ekleme."
                    )
                    continue

        raise LLMResponseError(f"LLM {retries + 1} denemede geçerli JSON üretemedi: {last_error}")


_adapter: Optional[MPTLLMAdapter] = None


def get_adapter() -> MPTLLMAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MPTLLMAdapter()
    return _adapter
