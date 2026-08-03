"""Proje kalıcılığı testleri: kaydet -> yeniden yükle -> devam et."""

from __future__ import annotations

import json

import pytest

from tablo.models import (
    ArtworkCandidate,
    CandidateSearchResult,
    ImageInfo,
    LicenseInfo,
    slugify,
)
from tablo.project_manager import TabloProjectManager


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    """Testler gerçek storage/ klasörünü kirletmesin."""
    from tablo import config as config_module

    cfg = config_module.load_config()
    monkeypatch.setattr(cfg.paths, "projects_dir", tmp_path / "tablo_projects")
    monkeypatch.setattr(cfg.paths, "cache_dir", tmp_path / "cache")
    (tmp_path / "tablo_projects").mkdir(parents=True, exist_ok=True)
    (tmp_path / "cache").mkdir(parents=True, exist_ok=True)
    yield


def make_candidate(source_id="met:1", public_domain=True) -> ArtworkCandidate:
    return ArtworkCandidate(
        source_id=source_id,
        provider="met",
        object_id=source_id.split(":")[1],
        title="The Battle",
        artist="Test Ressam",
        museum="The Metropolitan Museum of Art",
        source_url="https://example.com/art/1",
        image=ImageInfo(url="https://example.com/a.jpg", width=3000, height=3500),
        license=LicenseInfo(
            is_public_domain=public_domain,
            license_name="CC0 1.0 (Public Domain)" if public_domain else "",
            evidence="test",
        ),
    )


def test_slugify_handles_turkish_characters():
    assert slugify("Gladyatör Dövüşü") == "gladyator-dovusu"
    assert slugify("  Çok   Şık  Başlık ") == "cok-sik-baslik"
    assert slugify("!!!") == "proje"


def test_create_project_makes_all_subdirs():
    manager = TabloProjectManager.create("Gladyatör Dövüşü", subject="gladiator")
    assert manager.root.exists()
    for sub in ("artwork", "research", "storyboard", "audio", "subtitles", "scenes", "output", "logs"):
        assert (manager.root / sub).is_dir(), f"{sub} oluşmadı"
    assert manager.project_file.exists()
    assert manager.project.slug == "gladyator-dovusu"


def test_duplicate_name_does_not_overwrite():
    first = TabloProjectManager.create("Aynı İsim")
    second = TabloProjectManager.create("Aynı İsim")
    assert first.slug_root != second.root if hasattr(first, "slug_root") else first.root != second.root
    assert second.project.slug == "ayni-isim-2"


def test_save_and_load_candidates_roundtrip():
    manager = TabloProjectManager.create("Aday Testi")
    result = CandidateSearchResult(
        query="gladiator",
        providers_used=["met"],
        candidates=[make_candidate("met:1"), make_candidate("met:2")],
    )
    path = manager.save_candidates(result)

    assert path.exists()
    assert path.name == "candidates.json"
    # Dosya gerçekten okunabilir JSON olmalı.
    with path.open(encoding="utf-8") as f:
        raw = json.load(f)
    assert raw["query"] == "gladiator"
    assert len(raw["candidates"]) == 2

    loaded = manager.load_candidates()
    assert loaded is not None
    assert [c.source_id for c in loaded.candidates] == ["met:1", "met:2"]
    assert manager.project.stage == "candidates_found"


def test_project_resumes_after_reload():
    """Streamlit yeniden başlasa bile önceki aşama kaybolmamalı."""
    manager = TabloProjectManager.create("Devam Testi", subject="battle")
    manager.save_candidates(CandidateSearchResult(query="battle", candidates=[make_candidate()]))

    reloaded = TabloProjectManager.load(manager.project.slug)
    assert reloaded.project.subject == "battle"
    assert reloaded.project.stage == "candidates_found"
    assert "candidates_found" in reloaded.project.completed_stages
    assert reloaded.load_candidates().candidates[0].source_id == "met:1"


def test_select_artwork_writes_license_file():
    manager = TabloProjectManager.create("Lisans Testi")
    candidate = make_candidate()
    manager.select_artwork(candidate)

    assert manager.license_file.exists()
    with manager.license_file.open(encoding="utf-8") as f:
        data = json.load(f)
    assert data["source_id"] == "met:1"
    assert data["license"]["is_public_domain"] is True
    assert manager.project.stage == "artwork_selected"
    assert manager.project.selected_artwork.source_id == "met:1"


def test_select_artwork_refuses_unverified_license():
    """Kabul kriteri 6: yalnızca lisansı doğrulanmış tablo seçilebilir."""
    manager = TabloProjectManager.create("Reddetme Testi")
    with pytest.raises(ValueError, match="Lisansı doğrulanmamış"):
        manager.select_artwork(make_candidate(public_domain=False))
    assert not manager.license_file.exists()
    assert manager.project.selected_artwork is None


def test_list_projects_returns_created_projects():
    TabloProjectManager.create("Bir")
    TabloProjectManager.create("İki")
    items = TabloProjectManager.list_projects()
    slugs = {i["slug"] for i in items}
    assert {"bir", "iki"} <= slugs


def test_load_missing_project_raises():
    with pytest.raises(FileNotFoundError):
        TabloProjectManager.load("olmayan-proje")
