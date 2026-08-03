"""MoneyPrinterTurbo köprüsü.

Tablo Modu, MPT'yi bir KÜTÜPHANE gibi kullanır: MPT klasöründe hiçbir dosya
değiştirilmez, sadece sys.path'e eklenip ilgili servisler import edilir.

Aşama 1'de yalnızca köprünün varlığı doğrulanır; LLM / ses / video adaptörleri
sonraki aşamalarda bu modülün üzerine kurulacak.
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from tablo.config import PROJECT_ROOT, load_config


class MPTNotFoundError(RuntimeError):
    """MPT kurulumu bulunamadığında, ne yapılacağını anlatan hata."""


# MPT kökünü tanıyan imza dosyaları.
_MARKERS = ("app/services/voice.py", "app/models/schema.py", "webui/Main.py")


def _looks_like_mpt(path: Path) -> bool:
    return all((path / m).exists() for m in _MARKERS)


def _candidate_roots() -> list[Path]:
    """Yapılandırılmış yol + tipik komşu klasörler."""
    roots: list[Path] = []

    configured = load_config().mpt.root.strip()
    if configured:
        roots.append(Path(configured).expanduser())

    # tablo_studio ile aynı seviyedeki ve bir üstteki olası kurulumlar.
    search_bases = [PROJECT_ROOT.parent, PROJECT_ROOT.parent.parent]
    for base in search_bases:
        if not base.exists():
            continue
        roots.append(base / "MoneyPrinterTurbo")
        try:
            for child in base.iterdir():
                if child.is_dir():
                    roots.append(child / "MoneyPrinterTurbo")
        except OSError:
            continue

    # Aynı yolu iki kez denemeyelim.
    seen: set[Path] = set()
    unique: list[Path] = []
    for r in roots:
        try:
            resolved = r.resolve()
        except OSError:
            continue
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


@lru_cache(maxsize=1)
def find_mpt_root() -> Optional[Path]:
    for candidate in _candidate_roots():
        if _looks_like_mpt(candidate):
            return candidate
    return None


def require_mpt_root() -> Path:
    root = find_mpt_root()
    if root is None:
        raise MPTNotFoundError(
            "MoneyPrinterTurbo kurulumu bulunamadı.\n"
            "Çözüm: tablo_studio/config.toml içine yolu yazın:\n\n"
            '  [mpt]\n  root = "C:/Users/.../MoneyPrinterTurbo"\n\n'
            "veya MPT_ROOT ortam değişkenini ayarlayın."
        )
    return root


def ensure_mpt_importable() -> Path:
    """MPT kökünü sys.path'e ekler ve kökü döner. Idempotent."""
    root = require_mpt_root()
    root_str = str(root)
    if root_str not in sys.path:
        # MPT'nin kendi paketleri bizimkileri gölgelememeli -> sona ekliyoruz.
        sys.path.append(root_str)
    return root


def import_mpt(module_path: str) -> Any:
    """'app.services.voice' gibi bir MPT modülünü güvenle import eder."""
    ensure_mpt_importable()
    import importlib

    return importlib.import_module(module_path)


def mpt_status() -> dict[str, Any]:
    """UI'da gösterilecek köprü durumu. Hiçbir zaman exception fırlatmaz."""
    root = find_mpt_root()
    status: dict[str, Any] = {
        "found": root is not None,
        "root": str(root) if root else "",
        "importable": False,
        "error": "",
    }
    if root is None:
        status["error"] = "MoneyPrinterTurbo klasörü bulunamadı."
        return status
    try:
        import_mpt("app.models.schema")
        status["importable"] = True
    except Exception as exc:  # noqa: BLE001 - durum raporu, akışı kesmemeli
        status["error"] = f"{type(exc).__name__}: {exc}"
    return status
