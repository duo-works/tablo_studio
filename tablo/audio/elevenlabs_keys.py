"""ElevenLabs API anahtar havuzu: sıra, yedeğe geçiş, ölü anahtarı devre dışı bırakma.

Ücretsiz plan aylık 10.000 karakter veriyor; bir senaryo ~750 karakter. Tek
anahtarla gecede 3 video dört gün sürer. Bu yüzden `.env` birden çok anahtar
tutabiliyor ve kota biten anahtardan sırada bekleyene geçiliyor.

`.env` biçimi (sıra dosyadaki sıradır):

    ELEVENLABS_API_KEY=...
    ELEVENLABS_API_KEY_2=...
    ELEVENLABS_API_KEY_3=...

**Kota bitmesi ile geçersizlik ayrı şeylerdir.** 402 (kota) anahtarı ÖLDÜRMEZ —
ay başında sıfırlanır ve tekrar kullanılır; yalnızca o koşuda atlanır. 401/403
(geçersiz/iptal) ise iki denemeden sonra anahtarı devre dışı bırakır.

Devre dışı bırakmak dosyadan SİLMEK değildir: satır yorum hâline getirilir ve
gerekçesi yazılır. Geçici bir ağ hatası yüzünden geçerli bir anahtarın kaybolması,
ölü bir anahtarın bir gece daha denenmesinden çok daha pahalıdır.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# Hem `ELEVENLABS_API_KEY_2` hem `ELEVENLABS_API_KEY2` kabul edilir; elle
# yazarken alt çizgi kolayca atlanıyor ve sessizce yok sayılan bir anahtar,
# "yedek ekledim ama çalışmıyor" olarak geri dönüyor. Büyük/küçük harf de
# önemsenmiyor (`Elevenlabs_API_KEY` yazılmıştı).
KEY_PATTERN = re.compile(r"^ELEVENLABS_API_KEY_?\d*$", re.IGNORECASE)

# Bir anahtar bu kadar başarısız denemeden sonra devre dışı bırakılır.
MAX_ATTEMPTS = 2


@dataclass
class ApiKey:
    name: str
    value: str

    def masked(self) -> str:
        """Log'a ve ekrana yazılabilir hâli. Tam anahtar asla yazılmaz."""
        if len(self.value) <= 8:
            return "***"
        return f"{self.value[:4]}…{self.value[-4:]}"


def find_env_file(start: Path | None = None) -> Path | None:
    """`.env`i yukarı doğru arar (vid/ kökünde durur)."""
    base = start or Path(__file__).resolve()
    for parent in base.parents:
        candidate = parent / ".env"
        if candidate.is_file():
            return candidate
    return None


def load_keys(env_file: Path | None = None) -> list[ApiKey]:
    """Etkin anahtarları dosyadaki sırayla döndürür.

    Ortam değişkeni de okunur ama dosya önceliklidir: otomasyon `.env`i
    güncelliyor, ortam değişkeni eski değerde kalabilir.
    """
    keys: list[ApiKey] = []
    seen: set[str] = set()

    path = env_file or find_env_file()
    if path and path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            name, value = stripped.split("=", 1)
            name = name.strip()
            value = value.strip().strip('"').strip("'")
            if value and KEY_PATTERN.match(name) and value not in seen:
                keys.append(ApiKey(name=name, value=value))
                seen.add(value)

    for name, value in os.environ.items():
        if KEY_PATTERN.match(name) and value and value not in seen:
            keys.append(ApiKey(name=name, value=value))
            seen.add(value)

    return keys


def disable_key(key: ApiKey, reason: str, env_file: Path | None = None) -> bool:
    """Anahtarı `.env`de yorum satırına çevirir. Döndürdüğü değer: değişti mi.

    Silmek yerine yorumlamanın sebebi geri alınabilirlik. Satır şuna dönüşür:

        # [devre disi 2026-08-06: 401 gecersiz] ELEVENLABS_API_KEY_2=...
    """
    path = env_file or find_env_file()
    if not path or not path.is_file():
        return False

    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    changed = False
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not changed and stripped and not stripped.startswith("#") and "=" in stripped:
            name, value = stripped.split("=", 1)
            if name.strip() == key.name and value.strip().strip('"').strip("'") == key.value:
                ek = "\n" if line.endswith("\n") else ""
                out.append(f"# [devre disi {date.today().isoformat()}: {reason}] {stripped}{ek}")
                changed = True
                continue
        out.append(line)

    if not changed:
        return False

    # Aynı klasöre yazıp değiştirmek, yarıda kesilen bir yazmada .env'in
    # bozulmasını önler.
    temp = path.with_suffix(path.suffix + ".yeni")
    temp.write_text("".join(out), encoding="utf-8")
    temp.replace(path)
    return True
