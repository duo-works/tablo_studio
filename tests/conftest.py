"""pytest ortak yapılandırması: proje kökünü import yoluna ekler."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_projects_dir(tmp_path, monkeypatch):
    """Testler kullanıcının gerçek proje klasörüne yazmamalı.

    `TabloProjectManager.create()` yolu `load_config()`ten alır; load_config
    lru_cache'li olduğu için dönen nesnenin alanını değiştirmek her yerde geçerli
    olur. (Dataclass'ın SINIF özniteliğini yamamak işe yaramaz: varsayılan değer
    `__init__` imzasına gömülüdür.)
    """
    from tablo.config import load_config

    projects_dir = tmp_path / "tablo_projects"
    projects_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(load_config().paths, "projects_dir", projects_dir)
    yield
