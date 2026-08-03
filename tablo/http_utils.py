"""Ortak HTTP yardımcıları: retry'lı istek, disk cache ve görsel boyut ölçümü."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

import requests
from PIL import ImageFile

from tablo.config import load_config

USER_AGENT = "TabloModu/0.1 (MoneyPrinterTurbo eklentisi; egitim/arastirma amacli)"


class ProviderError(RuntimeError):
    """Sağlayıcıya ulaşılamadığında veya cevap ayrıştırılamadığında."""


class NotFoundError(ProviderError):
    """Kaynak yok (HTTP 404).

    Met arama sonuçları, koleksiyondan kaldırılmış objectID'ler döndürebiliyor;
    bu bir arıza değil, veri tutarsızlığıdır ve sessizce atlanmalıdır.
    """


# requests.Session thread-safe DEĞİLDİR. Met sağlayıcısı eser çekmeyi ve görsel
# ölçümünü paralel yaptığı için her iş parçacığına kendi session'ı verilir; tek
# session paylaşıldığında eşzamanlı stream istekleri rastgele başarısız oluyordu.
_thread_local = threading.local()


def get_session() -> requests.Session:
    session: Optional[requests.Session] = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        # Accept başlığı BİLEREK burada ayarlanmıyor: session geneline
        # "application/json" konduğunda Met'in görsel sunucusu 406 döndürüyor.
        # Her istek kendi Accept değerini verir.
        session.headers.update(
            {
                "User-Agent": USER_AGENT,
                # Art Institute of Chicago'nun IIIF görsel sunucusu bu başlığı
                # ZORUNLU kılıyor: olmadan HER boyut 403 döner (tarayıcı
                # User-Agent'ı da kurtarmıyor). Diğer sunucular yok sayar.
                "AIC-User-Agent": USER_AGENT,
            }
        )
        _thread_local.session = session
    return session


def _cache_path(key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return load_config().paths.cache_dir / f"{digest}.json"


def _cache_read(key: str) -> Optional[Any]:
    path = _cache_path(key)
    if not path.exists():
        return None
    ttl_seconds = load_config().search.cache_ttl_hours * 3600
    if ttl_seconds > 0 and (time.time() - path.stat().st_mtime) > ttl_seconds:
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _cache_write(key: str, value: Any) -> None:
    path = _cache_path(key)
    try:
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(value, f)
        tmp.replace(path)
    except OSError:
        pass  # Cache yazılamazsa akış devam etmeli.


def get_json(
    url: str,
    params: Optional[dict[str, Any]] = None,
    *,
    headers: Optional[dict[str, str]] = None,
    use_cache: bool = True,
    timeout: Optional[int] = None,
) -> Any:
    """GET + JSON. Ağ hatalarında üstel bekleyerek yeniden dener."""
    cfg = load_config().search
    timeout = timeout or cfg.request_timeout
    cache_key = f"{url}?{json.dumps(params or {}, sort_keys=True)}"

    if use_cache:
        cached = _cache_read(cache_key)
        if cached is not None:
            return cached

    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)

    last_error: Optional[Exception] = None
    for attempt in range(cfg.max_retries):
        try:
            resp = get_session().get(url, params=params, headers=request_headers, timeout=timeout)
            # 404 kalıcıdır; yeniden denemenin anlamı yok.
            if resp.status_code == 404:
                raise NotFoundError(f"Bulunamadı: {url}")
            # 429/5xx geçici; bekleyip tekrar dene.
            if resp.status_code == 429 or resp.status_code >= 500:
                raise ProviderError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            data = resp.json()
            if use_cache:
                _cache_write(cache_key, data)
            return data
        except NotFoundError:
            raise
        except Exception as exc:  # noqa: BLE001 - tüm ağ/parse hataları retry'a girer
            last_error = exc
            if attempt < cfg.max_retries - 1:
                time.sleep(1.5 * (attempt + 1))

    raise ProviderError(f"İstek başarısız: {url} ({last_error})")


def probe_image_size(url: str, timeout: Optional[int] = None) -> tuple[Optional[int], Optional[int]]:
    """Görselin ilk baytlarını okuyup (genişlik, yükseklik) döner.

    Tüm dosyayı indirmemek için akış hâlinde okur ve PIL parser boyutu
    çözer çözmez bağlantıyı kapatır. Met API boyut vermediği için gerekli.
    """
    cfg = load_config().search
    timeout = timeout or cfg.probe_timeout
    cache_key = f"imgsize::{url}"
    cached = _cache_read(cache_key)
    if cached is not None:
        return cached.get("width"), cached.get("height")

    # Geçici ağ hatası bir adayı boş yere elemesin diye bir kez yeniden denenir.
    for attempt in range(2):
        parser = ImageFile.Parser()
        try:
            with get_session().get(
                url, stream=True, timeout=timeout, headers={"Accept": "image/*,*/*"}
            ) as resp:
                resp.raise_for_status()
                read = 0
                for chunk in resp.iter_content(chunk_size=8192):
                    if not chunk:
                        break
                    parser.feed(chunk)
                    read += len(chunk)
                    if parser.image is not None:
                        size = parser.image.size
                        _cache_write(cache_key, {"width": size[0], "height": size[1]})
                        return size[0], size[1]
                    # 512 KB'a kadar boyut çözülmediyse görsel bozuk/desteklenmiyor.
                    if read > 512 * 1024:
                        return None, None
        except Exception:  # noqa: BLE001 - ölçüm başarısızsa aday boyutsuz elenir
            if attempt == 0:
                time.sleep(0.5)
                continue
            return None, None
    return None, None
