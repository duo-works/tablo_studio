from __future__ import annotations

from pathlib import Path

import tablo.config as config_module
from tablo.config import load_config, reset_config_cache


def _load_from(tmp_path: Path, monkeypatch, toml: str):
    config_file = tmp_path / "config.toml"
    config_file.write_text(toml, encoding="utf-8")
    monkeypatch.setattr(config_module, "CONFIG_FILE", config_file)
    reset_config_cache()
    try:
        return load_config()
    finally:
        reset_config_cache()


def test_auto_topics_are_read_from_the_search_section(tmp_path: Path, monkeypatch) -> None:
    """config.toml'da auto_topics [search] İÇİNDE duruyor.

    Yalnızca kök seviyeye bakmak kullanıcının düzenlediği listeyi sessizce
    yok sayıyor, hep gömülü varsayılanlar kullanılıyordu.
    """
    cfg = _load_from(
        tmp_path,
        monkeypatch,
        '[search]\nauto_topics = ["kendi konum", "ikinci konu"]\n',
    )

    assert cfg.auto_topics == ["kendi konum", "ikinci konu"]


def test_root_level_auto_topics_still_work(tmp_path: Path, monkeypatch) -> None:
    cfg = _load_from(tmp_path, monkeypatch, 'auto_topics = ["kok seviye"]\n')

    assert cfg.auto_topics == ["kok seviye"]


def test_missing_auto_topics_falls_back_to_defaults(tmp_path: Path, monkeypatch) -> None:
    cfg = _load_from(tmp_path, monkeypatch, "[search]\ndisplay_count = 4\n")

    assert cfg.auto_topics == config_module.DEFAULT_AUTO_TOPICS
    assert cfg.search.display_count == 4
