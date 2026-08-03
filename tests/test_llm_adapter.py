"""MPT LLM adaptörü testleri — ağa ve MPT'ye çıkmadan."""

from __future__ import annotations

import pytest

from tablo.llm.mpt_llm_adapter import (
    LLMNotConfiguredError,
    LLMResponseError,
    MPTLLMAdapter,
    extract_json,
    strip_code_fence,
)


class FakeLLM:
    """MPT'nin app.services.llm modülünü taklit eder."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.prompts = []

    def _generate_response(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self._responses.pop(0) if self._responses else ""


class FakeConfig:
    def __init__(self, app):
        self.app = app


def make_adapter(responses, app=None) -> MPTLLMAdapter:
    adapter = MPTLLMAdapter()
    adapter._llm = FakeLLM(responses)
    adapter._config = FakeConfig(
        app if app is not None else {"llm_provider": "deepseek", "deepseek_api_key": "x"}
    )
    return adapter


# ============================ JSON çıkarma ==================================


def test_strip_code_fence():
    assert strip_code_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_code_fence('```\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_code_fence('{"a": 1}') == '{"a": 1}'
    assert strip_code_fence("") == ""


def test_extract_json_plain():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json("[1, 2, 3]") == [1, 2, 3]


def test_extract_json_from_code_fence():
    assert extract_json('```json\n{"facts": []}\n```') == {"facts": []}


def test_extract_json_with_surrounding_prose():
    """Modeller sık sık JSON'un önüne açıklama ekliyor."""
    raw = 'İşte istediğiniz JSON:\n{"title": "Test", "scenes": []}\nUmarım yardımcı olur.'
    assert extract_json(raw) == {"title": "Test", "scenes": []}


def test_extract_json_handles_braces_inside_strings():
    raw = 'Cevap: {"text": "süslü parantez } içeride", "n": 2}'
    assert extract_json(raw) == {"text": "süslü parantez } içeride", "n": 2}


def test_extract_json_handles_escaped_quotes():
    raw = '{"text": "o \\"dedi\\" ve gitti"}'
    assert extract_json(raw) == {"text": 'o "dedi" ve gitti'}


def test_extract_json_raises_on_garbage():
    with pytest.raises(LLMResponseError):
        extract_json("burada hiç json yok")
    with pytest.raises(LLMResponseError):
        extract_json("")


# ============================== Durum =======================================


def test_status_ready_when_provider_and_key_set():
    adapter = make_adapter([], {"llm_provider": "deepseek", "deepseek_api_key": "sk-x",
                                "deepseek_model_name": "deepseek-chat"})
    status = adapter.status()
    assert status["ready"] is True
    assert status["provider"] == "deepseek"
    assert status["model"] == "deepseek-chat"


def test_status_reports_missing_provider():
    adapter = make_adapter([], {"llm_provider": ""})
    status = adapter.status()
    assert status["ready"] is False
    assert "sağlayıcısı seçilmemiş" in status["error"]


def test_status_reports_missing_api_key():
    adapter = make_adapter([], {"llm_provider": "deepseek", "deepseek_api_key": ""})
    status = adapter.status()
    assert status["ready"] is False
    assert "API anahtarı" in status["error"]


def test_ollama_needs_no_api_key():
    """Ollama yerel çalışır; anahtar istememeli."""
    adapter = make_adapter([], {"llm_provider": "ollama", "ollama_api_key": ""})
    assert adapter.status()["ready"] is True


def test_missing_generate_response_gives_clear_error():
    """MPT sürümü değişirse sessizce bozulmamalı."""

    class Broken:
        pass

    adapter = MPTLLMAdapter()
    adapter._llm = None

    import tablo.llm.mpt_llm_adapter as module

    original = module.import_mpt
    module.import_mpt = lambda path: Broken()
    try:
        with pytest.raises(LLMNotConfiguredError, match="_generate_response"):
            adapter._load()
    finally:
        module.import_mpt = original


# ============================== Üretim ======================================


def test_complete_returns_text():
    adapter = make_adapter(["merhaba"])
    assert adapter.complete("selam") == "merhaba"


def test_complete_rejects_empty_response():
    adapter = make_adapter(["   "])
    with pytest.raises(LLMResponseError):
        adapter.complete("selam")


def test_complete_detects_mpt_error_string():
    """MPT hataları metin olarak döndürebiliyor; sessizce geçmemeli."""
    adapter = make_adapter(["Error: api key invalid"])
    with pytest.raises(LLMResponseError, match="hata döndürdü"):
        adapter.complete("selam")


def test_complete_json_retries_on_bad_json():
    adapter = make_adapter(["bu json değil", '{"ok": true}'])
    assert adapter.complete_json("prompt") == {"ok": True}
    # İkinci istem düzeltme talimatı içermeli.
    assert "geçerli JSON değildi" in adapter._llm.prompts[1]


def test_complete_json_gives_up_after_retries():
    adapter = make_adapter(["yok", "yine yok", "hâlâ yok"])
    with pytest.raises(LLMResponseError, match="geçerli JSON üretemedi"):
        adapter.complete_json("prompt", retries=2)
