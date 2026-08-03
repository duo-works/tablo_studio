"""Canlı müze API'lerine çıkan entegrasyon testleri.

Çalıştırmak için:  pytest tests -m live
Varsayılan koşuda atlanır (ağ gerektirir, yavaştır).
"""

from __future__ import annotations

import pytest

from tablo.project_manager import TabloProjectManager
from tablo.providers.artic import ArticProvider
from tablo.providers.met_museum import MetMuseumProvider
from tablo.research.artwork_search import search_candidates

pytestmark = pytest.mark.live


def test_met_live_search_returns_paintings_with_verified_licenses():
    candidates, stats = MetMuseumProvider().search("gladiator", limit=12)
    assert stats["errors"] == [], stats["errors"]
    assert candidates, "Met'ten hiç aday gelmedi"

    for c in candidates:
        assert c.provider == "met"
        # Lisans her adayda kanıtıyla birlikte belirlenmiş olmalı.
        assert c.license.evidence
        if c.license.is_public_domain:
            assert c.license.license_name.startswith("CC0")
            assert c.image.url.startswith("http")
            # Met boyut vermiyor; kamu malı adaylarda ölçüm başarılı olmalı.
            assert c.image.width and c.image.height, f"{c.source_id} boyutu ölçülemedi"

    # Met'in isPublicDomain arama filtresi güvenilir olmadığı için sağlayıcı
    # katmanında telifli eser gelebilir; uygunluk filtresi bunları elemeli.
    from tablo.providers.base import apply_eligibility

    accepted, rejected = apply_eligibility(list(candidates))
    assert accepted, "Kamu malı hiç aday kalmadı"
    assert all(c.license.is_verified for c in accepted)
    for c in rejected:
        assert c.rejected_reasons


def test_met_query_is_actually_honoured():
    """Regresyon: q parametresi sonda değilse Met sorguyu yok sayıyordu.

    Farklı iki konu farklı eser kümeleri döndürmeli; aynı sonuçlar gelirse
    parametre sırası yine bozulmuş demektir.
    """
    gladiator, _ = MetMuseumProvider().search("gladiator", limit=15)
    shipwreck, _ = MetMuseumProvider().search("shipwreck", limit=15)

    gladiator_ids = {c.source_id for c in gladiator}
    shipwreck_ids = {c.source_id for c in shipwreck}

    assert gladiator_ids, "gladiator araması boş döndü"
    assert shipwreck_ids, "shipwreck araması boş döndü"
    assert gladiator_ids != shipwreck_ids, "İki farklı sorgu aynı sonucu verdi — q sırası bozuk"

    overlap = len(gladiator_ids & shipwreck_ids) / max(len(gladiator_ids), len(shipwreck_ids))
    assert overlap < 0.5, f"Sonuç kümeleri %{overlap * 100:.0f} örtüşüyor — sorgu yok sayılıyor olabilir"


def test_artic_images_are_actually_downloadable():
    """Regresyon: AIC-User-Agent başlığı olmadan ARTIC görselleri 403 dönüyordu.

    Aşama 1'de HEAD isteği 200 döndürdüğü için sorun Aşama 3'e kadar
    fark edilmemişti; burada gerçekten indirilebildiği doğrulanıyor.
    """
    from tablo.http_utils import get_session

    candidates, _ = ArticProvider().search("storm", limit=3)
    assert candidates, "ARTIC'ten aday gelmedi"

    for candidate in candidates[:2]:
        response = get_session().get(
            candidate.image.url, stream=True, timeout=60, headers={"Accept": "image/*,*/*"}
        )
        try:
            assert response.status_code == 200, (
                f"{candidate.source_id} indirilemedi: HTTP {response.status_code} "
                f"({candidate.image.url})"
            )
            first_chunk = next(response.iter_content(1024), b"")
            # JPEG imzası: dosya gerçekten görsel mi?
            assert first_chunk[:2] == b"\xff\xd8", "İndirilen içerik JPEG değil"
        finally:
            response.close()


def test_met_non_public_domain_results_are_flagged():
    """Met filtresinin sızdırdığı telifli eserler doğru işaretlenmeli."""
    candidates, _ = MetMuseumProvider().search("gladiator", limit=12)
    non_pd = [c for c in candidates if not c.license.is_public_domain]
    for c in non_pd:
        assert c.license.license_name == ""
        assert c.license.is_verified is False
        # Elenecek adaylar için görsel ölçümüne çıkılmamalı (boşa ağ maliyeti).
        assert c.image.measured is False


def test_artic_live_search_returns_paintings_with_dimensions():
    candidates, stats = ArticProvider().search("battle", limit=10)
    assert stats["errors"] == [], stats["errors"]
    assert candidates, "ARTIC'ten hiç aday gelmedi"
    for c in candidates:
        assert c.provider == "artic"
        assert c.license.is_public_domain is True
        # ARTIC boyutu doğrudan veriyor; ölçüme gerek kalmamalı.
        assert c.image.width and c.image.height
        assert c.image.url.endswith("/full/full/0/default.jpg")


def test_live_end_to_end_search_and_persist(tmp_path, monkeypatch):
    """Kabul kriteri 5: en az iki müze kaynağından aday getirilebilmeli."""
    from tablo import config as config_module

    cfg = config_module.load_config()
    monkeypatch.setattr(cfg.paths, "projects_dir", tmp_path / "projects")
    (tmp_path / "projects").mkdir(parents=True, exist_ok=True)

    result = search_candidates("gladiator", providers=["met", "artic"], per_provider=15)

    assert result.candidates, f"Aday bulunamadı. Hatalar: {result.errors}"
    providers_found = {c.provider for c in result.candidates}
    assert len(providers_found) >= 2, f"Tek kaynaktan aday geldi: {providers_found}"

    top5 = result.top(5)
    assert len(top5) >= 5, f"5 aday gösterilemedi, {len(top5)} tane var"
    # Puanlar azalan sırada olmalı.
    assert [c.score for c in top5] == sorted([c.score for c in top5], reverse=True)
    # Yalnızca lisansı doğrulanmış eserler gösterilmeli.
    assert all(c.license.is_verified for c in top5)

    manager = TabloProjectManager.create("Canlı Test")
    path = manager.save_candidates(result)
    assert path.exists()

    reloaded = TabloProjectManager.load(manager.project.slug).load_candidates()
    assert len(reloaded.candidates) == len(result.candidates)
    assert reloaded.top(5)[0].source_id == top5[0].source_id
