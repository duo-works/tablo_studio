"""Senaryo stoğu — sayım, rezervasyon ve tekrar önleme.

Testler ağa/LLM'e çıkmaz: `produce_one` içindeki arama ve pipeline çağrıları
sahtelenir. Denetlenen şey stok muhasebesidir, üretimin kendisi değil —
üretim akışı zaten `test_auto_pipeline.py` içinde kilitli.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import tablo.stock as stock
from tablo.models import ArtworkCandidate, CandidateSearchResult, ImageInfo, LicenseInfo
from tablo.project_manager import TabloProjectManager
from tablo.research_models import Camera, Crop, Scene, Storyboard


def _candidate(source_id: str = "met:1", title: str = "Test Tablosu") -> ArtworkCandidate:
    return ArtworkCandidate(
        source_id=source_id,
        provider="met",
        object_id=source_id.split(":")[1],
        title=title,
        image=ImageInfo(url="https://example.test/a.jpg", width=3000, height=2000),
        license=LicenseInfo(is_public_domain=True, license_name="CC0", evidence="test"),
        score=90.0,
    )


def _crop() -> Crop:
    return Crop(x=0.1, y=0.1, width=0.3, height=0.5)


def _storyboard(matched: bool = True) -> Storyboard:
    scenes = []
    for i in (1, 2):
        camera = Camera(start_crop=_crop(), end_crop=_crop()) if matched else Camera()
        scenes.append(
            Scene(
                scene_id=f"scene_{i:03d}",
                order=i,
                narration=f"{i}. sahne anlatımı.",
                claim_type="visual_observation",
                region_id=f"region_{i:02d}" if matched else None,
                camera=camera,
            )
        )
    return Storyboard(title="Test", artwork_id="met:1", scenes=scenes)


def _make_project(slug: str, *, matched: bool = True, source_id: str = "met:1"):
    manager = TabloProjectManager.create(name=slug, subject=slug)
    manager.select_artwork(_candidate(source_id))
    manager.save_storyboard(_storyboard(matched))
    manager.save()
    return manager


# ------------------------------------------------------------- hazır olma


def test_eslestirilmemis_senaryo_hazir_sayilmaz():
    """Kadrajsız senaryo teslim edilirse `bitir` render'da patlar."""
    manager = _make_project("yarim", matched=False)
    assert stock.storyboard_is_ready(manager) is False

    stock.write_stock(manager.root, status=stock.STATUS_READY, created_by="stock")
    report = stock.survey()
    assert report.ready_count == 0
    assert [i.slug for i in report.failed] == ["yarim"]


def test_hazir_proje_stokta_gorunur():
    manager = _make_project("hazir")
    stock.write_stock(manager.root, status=stock.STATUS_READY, created_by="stock")
    report = stock.survey()
    assert [i.slug for i in report.ready] == ["hazir"]
    assert report.ready[0].scenes == 2


def test_sidecarsiz_proje_sayima_girmez_ama_gorunur():
    """Elle üretilmiş projeler stoğu şişirmemeli; yoksa zamanlayıcı hiç üretmez."""
    _make_project("elle-uretilmis")
    report = stock.survey()
    assert report.ready_count == 0
    assert [i.slug for i in report.unmanaged] == ["elle-uretilmis"]


def test_stok_ekle_sidecarsiz_projeyi_dahil_eder():
    _make_project("elle-uretilmis")
    stock.adopt("elle-uretilmis")
    assert stock.survey().ready_count == 1


def test_stok_ekle_yarim_projeyi_reddeder():
    _make_project("yarim", matched=False)
    with pytest.raises(stock.StockError):
        stock.adopt("yarim")


# ------------------------------------------------------------ rezervasyon


def test_take_rezerve_eder_ve_stoktan_duser():
    manager = _make_project("hazir")
    stock.write_stock(manager.root, status=stock.STATUS_READY, created_by="stock")

    delivery = stock.take()
    assert delivery.manager.project.slug == "hazir"
    assert "1. sahne anlatımı." in delivery.text
    assert delivery.script_file.is_file()
    assert delivery.remaining == 0
    assert stock.survey().ready_count == 0
    assert [i.slug for i in stock.survey().reserved] == ["hazir"]


def test_ayni_senaryo_iki_kez_teslim_edilmez():
    """Rezervasyonun tek varlık sebebi bu: arka plan üretimi sürerken metin alınabiliyor."""
    for slug in ("bir", "iki"):
        manager = _make_project(slug, source_id=f"met:{slug}")
        stock.write_stock(manager.root, status=stock.STATUS_READY, created_by="stock")

    first = stock.take()
    second = stock.take()
    assert first.manager.project.slug != second.manager.project.slug

    with pytest.raises(stock.StockError):
        stock.take()


def test_birak_rezervasyonu_geri_alir():
    manager = _make_project("hazir")
    stock.write_stock(manager.root, status=stock.STATUS_READY, created_by="stock")
    stock.take()
    stock.release("hazir")
    assert stock.survey().ready_count == 1


def test_kullanildi_isaretlenen_proje_stoktan_duser():
    manager = _make_project("hazir")
    stock.write_stock(manager.root, status=stock.STATUS_READY, created_by="stock")
    stock.mark_consumed("hazir")
    report = stock.survey()
    assert report.ready_count == 0
    assert [i.slug for i in report.consumed] == ["hazir"]


def test_bos_stoktan_almak_hata_verir():
    with pytest.raises(stock.StockError):
        stock.take()


# ------------------------------------------------------------ konu seçimi


def test_pick_topic_kullanilmis_konuyu_atlar(monkeypatch):
    monkeypatch.setattr(stock.load_config(), "auto_topics", ["konu bir", "konu iki"])
    TabloProjectManager.create(name="konu bir", subject="konu bir")
    assert stock.pick_topic(0) == "konu iki"


def test_pick_topic_hepsi_kullanilmissa_yine_de_doner(monkeypatch):
    """Konu listesi tükendi diye stok üretimi durmamalı."""
    monkeypatch.setattr(stock.load_config(), "auto_topics", ["konu bir"])
    TabloProjectManager.create(name="konu bir", subject="konu bir")
    assert stock.pick_topic(0) == "konu bir"


def test_konu_listesi_bossa_stok_hatasi(monkeypatch):
    monkeypatch.setattr(stock.load_config(), "auto_topics", [])
    with pytest.raises(stock.StockError):
        stock.pick_topic(0)


def test_kullanilmis_eser_secilmez():
    """Farklı konular aynı popüler tabloya çıkabiliyor; eser tekrarı elenmeli."""
    _make_project("eski", source_id="met:99")
    aday_eski = _candidate("met:99")
    aday_yeni = _candidate("met:100", title="Yeni Tablo")
    assert stock._choose_unused([aday_eski, aday_yeni]).source_id == "met:100"
    assert stock._choose_unused([aday_eski]) is None


# ---------------------------------------------------------------- refill


@pytest.fixture
def sahte_uretim(monkeypatch):
    """produce_one'ı ağa çıkmadan çalıştırır."""
    sayac = {"n": 0}

    def fake_search(query, providers=None, per_provider=None):
        sayac["n"] += 1
        return CandidateSearchResult(
            query=query,
            candidates=[_candidate(f"met:{sayac['n']}", f"Tablo {sayac['n']}")],
            providers_used=["met"],
        )

    def fake_pipeline(*args, manager=None, **kwargs):
        manager.save_storyboard(_storyboard(matched=True))
        manager.save()
        return None

    monkeypatch.setattr(stock, "search_candidates", fake_search)
    monkeypatch.setattr(stock, "run_auto_pipeline", fake_pipeline)
    monkeypatch.setattr(
        stock.load_config(), "auto_topics", ["konu bir", "konu iki", "konu uc", "konu dort"]
    )
    return sayac


def test_refill_hedefe_kadar_uretir(sahte_uretim):
    created = stock.refill(target=3, max_new=5)
    assert len(created) == 3
    assert stock.survey().ready_count == 3


def test_refill_stok_yeterliyse_uretmez(sahte_uretim):
    stock.refill(target=3, max_new=5)
    assert stock.refill(target=3, max_new=5) == []


def test_refill_adet_sinirina_uyar(sahte_uretim):
    """Tek koşuda üçünü birden üretmek GPU'yu 90 dk kilitler; sınır kasıtlı."""
    assert len(stock.refill(target=3, max_new=1)) == 1
    assert stock.survey().ready_count == 1


def test_uretim_hatasi_sidecara_yazilir(monkeypatch):
    monkeypatch.setattr(stock.load_config(), "auto_topics", ["konu bir"])

    def fake_search(query, providers=None, per_provider=None):
        return CandidateSearchResult(query=query, candidates=[], providers_used=["met"])

    monkeypatch.setattr(stock, "search_candidates", fake_search)
    with pytest.raises(stock.StockError):
        stock.produce_one()

    report = stock.survey()
    assert report.ready_count == 0
    assert len(report.failed) == 1
    assert "aday bulunamadı" in stock.read_stock(Path(report.failed[0].root))["error"]
