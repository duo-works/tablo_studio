"""MoneyPrinterTurbo mevcut ses altyapısına ince adapter.

Yeni TTS sağlayıcısı eklemez; MPT'nin app.services.voice fonksiyonlarını import
edip kullanır. Bu dosya yalnızca Tablo Modu'na sahne bazlı çıktı sözleşmesi verir.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tablo.audio.timeline_builder import SceneAudioResult
from tablo.mpt_bridge import MPTNotFoundError, import_mpt


class MPTVoiceError(RuntimeError):
    """MPT voice servisi çalışmadığında kullanıcıya anlaşılır hata."""


class MPTVoiceAdapter:
    def __init__(self) -> None:
        self._voice: Any = None

    def _load_voice(self) -> Any:
        if self._voice is not None:
            return self._voice
        try:
            self._voice = import_mpt("app.services.voice")
        except MPTNotFoundError:
            raise
        except Exception as exc:  # noqa: BLE001 - MPT import zinciri geniş
            raise MPTVoiceError(
                f"MoneyPrinterTurbo voice servisi import edilemedi: {type(exc).__name__}: {exc}"
            ) from exc
        for name in ("tts", "parse_voice_name", "get_audio_duration"):
            if not hasattr(self._voice, name):
                raise MPTVoiceError(
                    f"MoneyPrinterTurbo app.services.voice içinde `{name}` bulunamadı. "
                    "MPT sürümü değişmiş olabilir."
                )
        return self._voice

    def status(self) -> dict[str, Any]:
        info = {"ready": False, "error": ""}
        try:
            self._load_voice()
        except Exception as exc:  # noqa: BLE001 - UI durum raporu
            info["error"] = str(exc)
            return info
        info["ready"] = True
        return info

    def _azure_v2_available(self) -> bool:
        """`-V2-` sesler Azure Speech anahtarı ister; yoksa TTS sessizce düşer."""
        try:
            from tablo.mpt_bridge import import_mpt

            config = import_mpt("app.config.config")
            azure = getattr(config, "azure", {}) or {}
            return bool(azure.get("speech_key") and azure.get("speech_region"))
        except Exception:  # noqa: BLE001 - okunamıyorsa güvenli taraf: yok say
            return False

    def available_voices(
        self,
        locales: tuple[str, ...] = ("tr-TR",),
        *,
        include_multilingual: bool = True,
    ) -> list[str]:
        """MPT'nin kendi ses listesi. Elle yazılan hatalı voice adı TTS'i düşürüyordu.

        Boş `locales` tüm dilleri döner.

        `include_multilingual`: Microsoft'un "…MultilingualNeural" serisi tek dile
        bağlı değil ve Türkçeyi de okuyabiliyor — tonlaması `tr-TR-AhmetNeural`e
        göre belirgin şekilde daha doğal. Bu sesler `en-US`/`de-DE` önekiyle
        listelendiği için dil süzgecine takılıp gizleniyorlardı.
        """
        try:
            voice = self._load_voice()
            everything = [str(name) for name in voice.get_all_azure_voices()]
        except Exception:  # noqa: BLE001 - liste alınamazsa arayüz elle girişe döner
            return []

        allow_v2 = self._azure_v2_available()
        names: list[str] = []
        for name in everything:
            if "-V2-" in name and not allow_v2:
                continue
            multilingual = "Multilingual" in name
            if not locales or any(name.startswith(prefix) for prefix in locales):
                names.append(name)
            elif include_multilingual and multilingual:
                names.append(name)

        # Çok dilli sesler başa: aranan şey "daha insansı ses".
        names.sort(key=lambda n: (0 if "Multilingual" in n else 1, n))
        return names

    @staticmethod
    def _safe_duration(voice: Any, target: Any) -> float:
        try:
            return float(voice.get_audio_duration(target))
        except Exception:  # noqa: BLE001 - ölçüm başarısızsa diğer yöntem denenir
            return 0.0

    def _measure_duration(self, voice: Any, output_file: Path, sub_maker: Any) -> float:
        """Sahne süresini ölç. ÖNCE dosya, sonra sub_maker.

        Sıralama kritik: `get_audio_duration(sub_maker)` KONUŞMANIN bittiği anı
        döner, mp3 dosyasının gerçek uzunluğunu değil. Edge-TTS çıktısında her
        sahnenin sonunda ~0.9 sn sessizlik/encoder dolgusu kalıyor. Sahne başına
        bu kadar eksik ölçüm 9 sahnelik bir videoda ~8 sn birikiyordu: sahne
        videoları sesten kısa kalıyor, `-shortest` son sahnelerin anlatımını
        tamamen kesiyor ve altyazılar giderek öne kayıyordu.
        """
        duration = self._safe_duration(voice, str(output_file))
        if duration <= 0:
            duration = self._safe_duration(voice, sub_maker)
        return duration

    def synthesize(
        self,
        text: str,
        voice_name: str,
        voice_rate: float,
        output_file: Path,
        voice_volume: float = 1.0,
    ) -> SceneAudioResult:
        if not text.strip():
            raise MPTVoiceError("Sahne anlatımı boş; ses üretilemez")
        voice = self._load_voice()
        output_file.parent.mkdir(parents=True, exist_ok=True)
        parsed_voice = voice.parse_voice_name(voice_name)
        sub_maker = voice.tts(
            text=text,
            voice_name=parsed_voice,
            voice_rate=voice_rate,
            voice_file=str(output_file),
            voice_volume=voice_volume,
        )
        if sub_maker is None:
            raise MPTVoiceError(
                "MoneyPrinterTurbo TTS ses üretemedi. Seçili voice, internet veya TTS ayarlarını kontrol edin."
            )
        if not output_file.exists() or output_file.stat().st_size == 0:
            raise MPTVoiceError(f"TTS çıktı dosyası oluşmadı veya boş: {output_file}")
        duration = self._measure_duration(voice, output_file, sub_maker)
        if duration <= 0:
            raise MPTVoiceError(f"TTS çıktı süresi ölçülemedi: {output_file}")
        return SceneAudioResult(
            scene_id=output_file.stem,
            audio_file=output_file,
            duration=round(duration, 3),
            sub_maker=sub_maker,
        )
