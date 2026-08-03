from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from tablo.audio.mpt_voice_adapter import MPTVoiceAdapter


class FakeVoiceModule:
    """MPT voice servisinin taklidi.

    Gerçeğinde olduğu gibi sub_maker süresi (konuşmanın bittiği an) dosya
    süresinden (encoder dolgusu dahil) KISADIR.
    """

    def __init__(self, file_duration: float = 3.65) -> None:
        self.calls = []
        self.file_duration = file_duration

    def parse_voice_name(self, name: str) -> str:
        return f"parsed:{name}"

    def tts(self, *, text: str, voice_name: str, voice_rate: float, voice_file: str, voice_volume: float):
        self.calls.append((text, voice_name, voice_rate, voice_file, voice_volume))
        Path(voice_file).write_bytes(b"fake audio")
        return SimpleNamespace(duration=2.75)

    def get_audio_duration(self, target) -> float:
        if isinstance(target, str):
            return self.file_duration
        return float(getattr(target, "duration", 0.0))


def test_mpt_voice_adapter_uses_existing_mpt_voice_service(monkeypatch, tmp_path: Path) -> None:
    fake = FakeVoiceModule()
    import tablo.audio.mpt_voice_adapter as module

    monkeypatch.setattr(module, "import_mpt", lambda name: fake)

    result = MPTVoiceAdapter().synthesize(
        "Merhaba tablo.",
        voice_name="tr-TR-AhmetNeural-Male",
        voice_rate=1.1,
        output_file=tmp_path / "scene_001.mp3",
        voice_volume=0.8,
    )

    assert fake.calls == [
        (
            "Merhaba tablo.",
            "parsed:tr-TR-AhmetNeural-Male",
            1.1,
            str(tmp_path / "scene_001.mp3"),
            0.8,
        )
    ]
    assert result.scene_id == "scene_001"
    assert result.audio_file.exists()


ALL_VOICES = [
    "tr-TR-AhmetNeural-Male",
    "tr-TR-EmelNeural-Female",
    "en-US-JennyNeural-Female",
    "de-DE-FlorianMultilingualNeural-Male",
    "en-US-AndrewMultilingualNeural-Male",
    "en-US-AndrewMultilingualNeural-V2-Male",
]


def _adapter_with_voices(monkeypatch, *, azure_v2: bool = False) -> MPTVoiceAdapter:
    fake = FakeVoiceModule()
    fake.get_all_azure_voices = lambda filter_locals=None: list(ALL_VOICES)
    import tablo.audio.mpt_voice_adapter as module

    monkeypatch.setattr(module, "import_mpt", lambda name: fake)
    adapter = MPTVoiceAdapter()
    monkeypatch.setattr(adapter, "_azure_v2_available", lambda: azure_v2)
    return adapter


def test_multilingual_voices_survive_the_locale_filter(monkeypatch) -> None:
    """Çok dilli sesler `en-US`/`de-DE` önekli olduğu için dil süzgecine takılıp
    gizleniyordu; oysa Türkçeyi de okuyorlar ve tonlamaları daha doğal."""
    adapter = _adapter_with_voices(monkeypatch)

    voices = adapter.available_voices(("tr-TR",))

    assert "de-DE-FlorianMultilingualNeural-Male" in voices
    assert "en-US-AndrewMultilingualNeural-Male" in voices
    assert "tr-TR-AhmetNeural-Male" in voices
    # Başka dilin TEK DİLLİ sesi listeye girmemeli.
    assert "en-US-JennyNeural-Female" not in voices
    # Çok dilliler başta listelenir.
    assert "Multilingual" in voices[0]


def test_v2_voices_are_hidden_without_an_azure_key(monkeypatch) -> None:
    """`-V2-` sesler Azure Speech anahtarı ister; anahtarsız seçilirse TTS düşer."""
    adapter = _adapter_with_voices(monkeypatch, azure_v2=False)

    assert "en-US-AndrewMultilingualNeural-V2-Male" not in adapter.available_voices(())

    with_key = _adapter_with_voices(monkeypatch, azure_v2=True)
    assert "en-US-AndrewMultilingualNeural-V2-Male" in with_key.available_voices(())


def test_empty_locale_returns_every_language(monkeypatch) -> None:
    adapter = _adapter_with_voices(monkeypatch)

    assert "en-US-JennyNeural-Female" in adapter.available_voices(())


def test_multilingual_can_be_excluded(monkeypatch) -> None:
    adapter = _adapter_with_voices(monkeypatch)

    voices = adapter.available_voices(("tr-TR",), include_multilingual=False)

    assert voices == ["tr-TR-AhmetNeural-Male", "tr-TR-EmelNeural-Female"]


def test_available_voices_returns_empty_when_mpt_cannot_list(monkeypatch) -> None:
    import tablo.audio.mpt_voice_adapter as module

    monkeypatch.setattr(module, "import_mpt", lambda name: FakeVoiceModule())

    # FakeVoiceModule'da get_all_azure_voices yok; arayüz elle girişe düşmeli.
    assert MPTVoiceAdapter().available_voices() == []


def test_duration_comes_from_the_file_not_the_submaker(monkeypatch, tmp_path: Path) -> None:
    """sub_maker süresi konuşmanın sonunu verir, dosyanınkini değil.

    Sahne başına ~0.9 sn eksik ölçüm 9 sahnede ~8 sn birikiyor, sahne videoları
    sesten kısa kalıyor ve `-shortest` son anlatımları kesiyordu.
    """
    fake = FakeVoiceModule(file_duration=3.65)
    import tablo.audio.mpt_voice_adapter as module

    monkeypatch.setattr(module, "import_mpt", lambda name: fake)

    result = MPTVoiceAdapter().synthesize(
        "Merhaba tablo.",
        voice_name="tr-TR-AhmetNeural-Male",
        voice_rate=1.0,
        output_file=tmp_path / "scene_001.mp3",
    )

    assert result.duration == 3.65


def test_falls_back_to_submaker_when_file_cannot_be_measured(monkeypatch, tmp_path: Path) -> None:
    fake = FakeVoiceModule(file_duration=0.0)
    import tablo.audio.mpt_voice_adapter as module

    monkeypatch.setattr(module, "import_mpt", lambda name: fake)

    result = MPTVoiceAdapter().synthesize(
        "Merhaba tablo.",
        voice_name="tr-TR-AhmetNeural-Male",
        voice_rate=1.0,
        output_file=tmp_path / "scene_001.mp3",
    )

    assert result.duration == 2.75
