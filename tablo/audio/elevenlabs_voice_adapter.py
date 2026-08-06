"""ElevenLabs TTS adapter — sahne bazlı seslendirme, çok anahtarlı.

Neden dış mp3 akışından (`external_audio.py`) daha iyi: orada tek parça ses
geliyor ve sahne sınırları whisper ile TAHMİN ediliyordu (en kötü 0.21 sn
sapma). Burada her sahne ayrı istekle üretiliyor, dolayısıyla süreler ölçülüyor
— tahmin yok, sapma yok, whisper bağımlılığı yok.

`MPTVoiceAdapter` ile aynı sözleşmeyi uygular, böylece `synthesize_storyboard_audio`
hiçbir şey bilmek zorunda kalmaz: sahne arası boşluk türetme, narration.mp3
birleştirme ve SRT üretimi olduğu gibi çalışır.

Anahtar yönetimi `elevenlabs_keys` modülünde; kota biten anahtardan yedeğe
geçiş ve ölü anahtarı devre dışı bırakma orada anlatılıyor.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from tablo.audio.elevenlabs_keys import MAX_ATTEMPTS, ApiKey, disable_key, load_keys
from tablo.audio.timeline_builder import SceneAudioResult, probe_audio_duration

API_ROOT = "https://api.elevenlabs.io/v1"

# Ücretsiz planda kütüphane ("professional") sesleri API'den KULLANILAMIYOR:
# istek 402 "Free users cannot use library voices via the API" döner. Türkçe
# seslerin tamamı o kategoride. İngilizce üretime geçilmesinin sebebi de bu.
# Brian premade ve ücretsiz planda çalışıyor (test edildi), tınısı Ömer'in
# beğendiği "deep, mature" karaktere en yakın olanı.
DEFAULT_VOICE_ID = "nPczCjzI2devNBz1zQrb"  # Brian - Deep, Resonant and Confident

DEFAULT_MODEL_ID = "eleven_multilingual_v2"

# 44.1 kHz/128 kbps: final videoda zaten 192k AAC'ye yeniden kodlanıyor,
# daha yükseği çıktıya hiçbir şey katmaz.
OUTPUT_FORMAT = "mp3_44100_128"

REQUEST_TIMEOUT = 180

# Kota bitti. Anahtar GEÇERLİ, ay başında sıfırlanacak — devre dışı bırakılmaz.
QUOTA_CODES = {402}
# Anahtar gerçekten geçersiz: iptal edilmiş veya yanlış yazılmış.
DEAD_CODES = {401, 403}


class ElevenLabsError(RuntimeError):
    """ElevenLabs seslendirmesi başarısız."""


class AllKeysExhausted(ElevenLabsError):
    """Havuzdaki anahtarların hiçbiri kullanılabilir değil."""


def _http(url: str, api_key: str, *, payload: dict | None = None, accept: str = "application/json") -> bytes:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"xi-api-key": api_key, "Accept": accept}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    return urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT).read()


class ElevenLabsVoiceAdapter:
    """`MPTVoiceAdapter` ile aynı sözleşme; sahne başına bir istek."""

    def __init__(
        self,
        *,
        keys: list[ApiKey] | None = None,
        voice_id: str = DEFAULT_VOICE_ID,
        model_id: str = DEFAULT_MODEL_ID,
        stability: float = 0.5,
        similarity_boost: float = 0.75,
        style: float = 0.0,
        use_speaker_boost: bool = True,
        on_event=None,
        env_file: Path | None = None,
    ) -> None:
        self._env_file = env_file
        self._keys = keys if keys is not None else load_keys(env_file)
        if not self._keys:
            raise ElevenLabsError(
                "Kullanılabilir ELEVENLABS_API_KEY yok (ortam değişkeni veya vid/.env)."
            )
        self._voice_id = voice_id
        self.model_id = model_id
        self._settings = {
            "stability": stability,
            "similarity_boost": similarity_boost,
            "style": style,
            "use_speaker_boost": use_speaker_boost,
        }
        self._on_event = on_event
        # Ad → voice_id önbelleği. None = bu ad çözülemedi (tekrar denenmez).
        self._voice_cache: dict[str, str | None] = {}
        # Aynı uyarı sahne başına bir kez değil, koşu başına bir kez yazılsın.
        self._uyarilanlar: set[str] = set()

    def _say(self, message: str) -> None:
        if self._on_event:
            self._on_event(message)

    def _call(self, url: str, *, payload: dict | None = None, accept: str = "application/json") -> bytes:
        """İstek at; anahtar sırayla denenir, gerekirse yedeğe geçilir.

        Hata tipine göre davranış farklı, çünkü "çalışmıyor" tek bir şey değil:
        kotası bitmiş bir anahtar geçerlidir ve saklanır, geçersiz olan atılır,
        geçici hata ise aynı anahtarla tekrar denenir.
        """
        son_hata = ""
        for key in list(self._keys):
            for deneme in range(1, MAX_ATTEMPTS + 1):
                try:
                    return _http(url, key.value, payload=payload, accept=accept)
                except urllib.error.HTTPError as exc:
                    detay = exc.read().decode("utf-8", "replace")[:300]
                    son_hata = f"{exc.code}: {detay}"
                    if exc.code in QUOTA_CODES:
                        # Kota veya plan kısıtı. Anahtar sağlam, sıradakine geç.
                        self._say(f"{key.name} ({key.masked()}) kullanılamıyor ({exc.code}) — yedeğe geçiliyor")
                        break
                    if exc.code in DEAD_CODES:
                        if deneme >= MAX_ATTEMPTS:
                            # Olay, dosya düzenlemesi başarısız olsa da yazılır:
                            # anahtar her hâlükârda havuzdan düşüyor ve gece
                            # koşusunun log'unda bunun görünmesi gerekiyor.
                            yazildi = disable_key(key, f"{exc.code} gecersiz", self._env_file)
                            nerede = ".env'de devre dışı bırakıldı" if yazildi else "havuzdan düşürüldü (.env'de bulunamadı)"
                            self._say(f"{key.name} ({key.masked()}) GEÇERSİZ ({exc.code}) — {nerede}")
                            self._keys = [k for k in self._keys if k.value != key.value]
                            break
                        continue
                    # 429 / 5xx: geçici. Aynı anahtarla bir kez daha.
                    if deneme >= MAX_ATTEMPTS:
                        break
                except urllib.error.URLError as exc:
                    son_hata = f"ağ hatası: {exc.reason}"
                    if deneme >= MAX_ATTEMPTS:
                        break
            else:
                continue
        raise AllKeysExhausted(
            f"Hiçbir ElevenLabs anahtarı çalışmadı ({len(self._keys)} anahtar denendi). Son hata — {son_hata}"
        )

    # ------------------------------------------------------------- bilgi

    def _subscriptions(self) -> list[tuple[ApiKey, dict | None]]:
        out: list[tuple[ApiKey, dict | None]] = []
        for key in self._keys:
            try:
                out.append((key, json.loads(_http(f"{API_ROOT}/user/subscription", key.value))))
            except Exception:  # noqa: BLE001 - okunamayan anahtar raporu bozmasın
                out.append((key, None))
        return out

    @staticmethod
    def _account_key(data: dict) -> tuple:
        """Aynı hesabın iki anahtarını ayırt etmek için imza.

        ElevenLabs kotayı HESAP başına sayar, anahtar başına değil. Aynı hesaptan
        üretilmiş iki anahtar ayrı ayrı toplanırsa kota iki katı görünür ve
        otomasyon yetmeyeceği bir işe başlar (ölçüldü: gerçek 2626 iken 5252).
        Abonelik cevabındaki limit + kullanım + sıfırlanma zamanı üçlüsü pratikte
        hesabı tekilleştiriyor.
        """
        return (
            data.get("character_limit"),
            data.get("character_count"),
            data.get("next_character_count_reset_unix"),
        )

    def quota(self) -> list[tuple[str, int, int]]:
        """Anahtar başına (ad, kalan, limit). Geçersizse kalan = -1."""
        rapor: list[tuple[str, int, int]] = []
        for key, data in self._subscriptions():
            if data is None:
                rapor.append((key.name, -1, -1))
                continue
            limit = int(data.get("character_limit", 0))
            used = int(data.get("character_count", 0))
            rapor.append((key.name, limit - used, limit))
        return rapor

    def total_remaining(self) -> int:
        """Toplam kullanılabilir karakter — aynı hesabı BİR KEZ sayar."""
        hesaplar: dict[tuple, int] = {}
        for _, data in self._subscriptions():
            if data is None:
                continue
            kalan = int(data.get("character_limit", 0)) - int(data.get("character_count", 0))
            hesaplar[self._account_key(data)] = max(kalan, 0)
        return sum(hesaplar.values())

    def status(self) -> dict:
        try:
            kalan = self.total_remaining()
        except Exception as exc:  # noqa: BLE001
            return {"ready": False, "error": str(exc), "remaining": 0}
        return {"ready": kalan > 0, "error": "", "remaining": kalan, "keys": len(self._keys)}

    def resolve_voice_id(self, name_or_id: str) -> str:
        """Ses adını voice_id'ye çevirir. Zaten id ise olduğu gibi döner.

        Sonuç (başarısızlık dahil) önbelleğe alınır: sahne başına çağrıldığı için
        9 sahnelik bir videoda 9 kez /voices isteği atılıyordu ve pipeline'ın
        geçirdiği Edge-TTS adı her seferinde yeniden çözülmeye çalışılıyordu.
        """
        if name_or_id in self._voice_cache:
            çözülen = self._voice_cache[name_or_id]
            if çözülen is None:
                raise ElevenLabsError(f"Ses bulunamadı: {name_or_id}")
            return çözülen
        try:
            çözülen = self._resolve_uncached(name_or_id)
        except ElevenLabsError:
            self._voice_cache[name_or_id] = None
            raise
        self._voice_cache[name_or_id] = çözülen
        return çözülen

    def _resolve_uncached(self, name_or_id: str) -> str:
        data = json.loads(self._call(f"{API_ROOT}/voices"))
        voices = data.get("voices", [])
        for voice in voices:
            if voice.get("voice_id") == name_or_id:
                return name_or_id
        needle = name_or_id.casefold()
        for voice in voices:
            if needle in str(voice.get("name", "")).casefold():
                return str(voice["voice_id"])
        raise ElevenLabsError(f"Ses bulunamadı: {name_or_id}")

    # ---------------------------------------------------------- üretim

    def synthesize(
        self,
        text: str,
        voice_name: str = "",
        voice_rate: float = 1.0,
        output_file: Path | None = None,
        voice_volume: float = 1.0,
    ) -> SceneAudioResult:
        if not text.strip():
            raise ElevenLabsError("Sahne anlatımı boş; ses üretilemez")
        if output_file is None:
            raise ElevenLabsError("output_file zorunlu")

        # `voice_name` pipeline'dan geliyor ve orada Edge-TTS adı olabiliyor
        # ("de-DE-FlorianMultilingualNeural-Male"). Böyle bir ad ElevenLabs'ta
        # yok; çözülemiyorsa adapter kendi sesine düşer. Alternatif, akışın
        # ortasında hata verip render'ı durdurmaktı — ses seçimi bu adapter'ın
        # sorumluluğu olduğu için düşmek doğrusu.
        voice_id = self._voice_id
        if voice_name:
            try:
                voice_id = self.resolve_voice_id(voice_name)
            except ElevenLabsError:
                if voice_name not in self._uyarilanlar:
                    self._uyarilanlar.add(voice_name)
                    self._say(f"'{voice_name}' ElevenLabs'ta yok; varsayılan ses kullanılıyor")

        # NOT: eleven_multilingual_v2 `speed` parametresini KABUL ETMEZ; gönderilirse
        # istek 422 döner. Bu modelde hız ayarı yok, voice_rate yok sayılır.
        payload = {
            "text": text,
            "model_id": self.model_id,
            "voice_settings": dict(self._settings),
        }
        url = f"{API_ROOT}/text-to-speech/{voice_id}?output_format={OUTPUT_FORMAT}"
        audio = self._call(url, payload=payload, accept="audio/mpeg")
        if not audio:
            raise ElevenLabsError("ElevenLabs boş ses döndürdü")

        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(audio)

        # Süre DOSYADAN ölçülür. TTS yolunda "konuşmanın bittiği an"ı süre sanmak
        # 9 sahnede ~8 sn birikip son sahneleri kestirmişti; aynı hataya düşülmez.
        duration = probe_audio_duration(output_file)
        if duration <= 0:
            raise ElevenLabsError(f"Ses süresi ölçülemedi: {output_file}")
        return SceneAudioResult(
            scene_id=output_file.stem,
            audio_file=output_file,
            duration=round(duration, 3),
            sub_maker=None,
        )
