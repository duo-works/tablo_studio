"""Senaryo stoğu — metni beklemek yerine hazır bulmak için.

Sorun ölçülmüş hâliyle şu: `tablo.cli basla` çağrısı arama + araştırma +
senaryo + bölge tespiti + eşleştirme adımlarını sırayla yapıyor ve bu
donanımda ~30 dk sürüyor (tek başına bölge tespiti ~3 dk, LLM eşleştirme
~1 dk, geri kalanı araştırma ve senaryo LLM çağrıları). Video üretmek
istendiği anda bu süre bekleniyor.

Çözüm yeni bir pipeline yazmak değil: **aynı pipeline'ı önceden çalıştırıp
sonucu rafta tutmak.** Bu modül yalnızca üç şey yapar:

1. Stokta kaç hazır proje olduğunu sayar.
2. Eksikse `run_auto_pipeline(..., stop_after="eslestirme")` çağırır.
3. İstendiğinde raftan bir proje alıp "rezerve" işaretler.

Rezervasyon şart, çünkü stok birden fazla tüketiciye açık: arka planda
zamanlayıcı üretirken siz metin alabilirsiniz. İşaret olmadan aynı proje
iki kez teslim edilir.

Durum, projenin kendi klasöründeki `stock.json` sidecar dosyasında tutulur.
`TabloProject` modeline alan eklenmedi — böylece stok katmanı kaldırılsa
projeler hâlâ geçerli kalır ve mevcut `project.json`'lar migrate edilmez.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from tablo.auto_pipeline import AutoPipelineError, run_auto_pipeline
from tablo.config import load_config
from tablo.models import ArtworkCandidate, utcnow_iso
from tablo.project_manager import TabloProjectManager
from tablo.research.artwork_search import (
    pick_auto_topic,
    search_candidates,
    used_artwork_ids,
)

ProgressCallback = Callable[[str, str], None]

STOCK_FILE = "stock.json"

# Sidecar durumları. "consumed" ayrı tutuluyor: rezerve edilmiş ama henüz
# seslendirilmemiş bir projeyle işi biten proje aynı şey değil, ve stok
# geçmişini silmek yerine işaretlemek geriye dönük bakmayı mümkün kılıyor.
STATUS_READY = "ready"
STATUS_RESERVED = "reserved"
STATUS_CONSUMED = "consumed"
STATUS_FAILED = "failed"

DEFAULT_TARGET = 3

# ElevenLabs paragraf aralarına doğal duraklama koyar; cli.py ile aynı ayraç.
SCENE_SEPARATOR = "\n\n"


class StockError(RuntimeError):
    """Stok katmanının kendi hatası (pipeline hatasından ayrı tutulur)."""


# --------------------------------------------------------------- sidecar


def stock_file(root: Path) -> Path:
    return root / STOCK_FILE


def read_stock(root: Path) -> Optional[dict]:
    path = stock_file(root)
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def write_stock(root: Path, **fields) -> dict:
    """Sidecar'ı atomik günceller (yarım JSON kalmasın)."""
    data = read_stock(root) or {}
    data.update(fields)
    data["updated_at"] = utcnow_iso()
    path = stock_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(path)
    return data


# ----------------------------------------------------------- hazır olma


def storyboard_is_ready(manager: TabloProjectManager) -> bool:
    """Senaryo teslim edilebilir mi?

    "storyboard.json var" yetmiyor: senaryo üretildikten sonra bölge
    eşleştirmesi yapılmamışsa sahnelerin kadrajı yok ve `bitir` adımı
    render aşamasında patlıyor. Teslim ölçütü bu yüzden eşleştirmenin
    tamamlanmış olması.
    """
    storyboard = manager.load_storyboard()
    if storyboard is None or not storyboard.scenes:
        return False
    return all(
        scene.region_id is not None and scene.camera.start_crop is not None
        for scene in storyboard.scenes
    )


@dataclass
class StockItem:
    slug: str
    status: str
    subject: str = ""
    title: str = ""
    scenes: int = 0
    duration: int = 0
    created_at: str = ""
    root: Optional[Path] = None
    managed: bool = True

    @property
    def is_available(self) -> bool:
        return self.status == STATUS_READY


@dataclass
class StockReport:
    ready: list[StockItem] = field(default_factory=list)
    reserved: list[StockItem] = field(default_factory=list)
    consumed: list[StockItem] = field(default_factory=list)
    failed: list[StockItem] = field(default_factory=list)
    # Stok sisteminin üretmediği ama teslime hazır projeler. Sayıma
    # katılmazlar; "elimde bunlar da var" bilgisi olarak gösterilir.
    unmanaged: list[StockItem] = field(default_factory=list)

    @property
    def ready_count(self) -> int:
        return len(self.ready)


def _describe(manager: TabloProjectManager, status: str, managed: bool) -> StockItem:
    storyboard = manager.load_storyboard()
    artwork = manager.project.selected_artwork
    return StockItem(
        slug=manager.project.slug,
        status=status,
        subject=manager.project.subject,
        title=artwork.title if artwork else "",
        scenes=len(storyboard.scenes) if storyboard else 0,
        duration=manager.project.target_duration_seconds,
        created_at=manager.project.created_at,
        root=manager.root,
        managed=managed,
    )


def survey() -> StockReport:
    """Diskteki tüm projeleri tarayıp stok tablosunu çıkarır.

    Tek doğruluk kaynağı disk: merkezî bir index dosyası tutulmuyor. Bir
    projeyi elle silmek stoktan da düşürür, index bozulmaz.
    """
    report = StockReport()
    projects_dir = load_config().paths.projects_dir
    if not projects_dir.exists():
        return report

    for child in sorted(projects_dir.iterdir()):
        if not (child / "project.json").is_file():
            continue
        try:
            manager = TabloProjectManager.load(child.name)
        except Exception:  # noqa: BLE001 - bozuk proje stoğu düşürmemeli
            continue

        sidecar = read_stock(child)
        ready = storyboard_is_ready(manager)

        if sidecar is None:
            if ready:
                report.unmanaged.append(_describe(manager, STATUS_READY, managed=False))
            continue

        status = str(sidecar.get("status", STATUS_READY))
        # Sidecar "ready" diyor ama senaryo eksikse yalan söylüyor demektir
        # (üretim yarıda kesilmiş olabilir). Diske inanılır, sidecar'a değil.
        if status == STATUS_READY and not ready:
            status = STATUS_FAILED

        item = _describe(manager, status, managed=True)
        if status == STATUS_READY:
            report.ready.append(item)
        elif status == STATUS_RESERVED:
            report.reserved.append(item)
        elif status == STATUS_CONSUMED:
            report.consumed.append(item)
        else:
            report.failed.append(item)

    # En eski hazır proje önce teslim edilsin: raf ömrü değil ama sıra adaleti.
    report.ready.sort(key=lambda i: i.created_at)
    return report


# ------------------------------------------------------------ konu seçimi


def pick_topic(seed: Optional[int] = None) -> str:
    """Henüz kullanılmamış bir auto_topic seçer.

    Kendi eleme mantığını yazmıyor: `pick_auto_topic` konu-slug karşılaştırmasını
    zaten önek duyarlı yapıyor ("judith beheading holofernes betrayal" konusu
    mevcut "judith-beheading-holofernes" projesiyle eşleşiyor). İki ayrı eleme
    mantığı olsaydı biri düzeltilip diğeri unutulurdu.
    """
    try:
        return pick_auto_topic(seed)
    except ValueError as exc:
        raise StockError(str(exc)) from exc


# ------------------------------------------------------------- üretim


def produce_one(
    subject: str = "",
    *,
    duration: int = 60,
    providers: Optional[list[str]] = None,
    on_progress: Optional[ProgressCallback] = None,
    seed: Optional[int] = None,
) -> TabloProjectManager:
    """Stoğa tek bir hazır senaryo ekler.

    Arama ve eser seçimi burada elle yapılır (auto_pipeline'a bırakılmaz),
    çünkü tekrarlanan eseri **seçim anında** elemek gerekiyor. Pipeline'a
    eseri seçilmiş bir manager verildiğinde ilk iki adımı zaten atlıyor —
    yani mantık kopyalanmıyor, sırası öne alınıyor.
    """

    def report(label: str, detail: str = "") -> None:
        if on_progress:
            on_progress(label, detail)

    topic = subject.strip() or pick_topic(seed)
    report("Konu seçildi", topic)

    manager = TabloProjectManager.create(
        name=topic,
        subject=topic,
        target_duration_seconds=duration,
        auto_topic=not subject.strip(),
    )
    write_stock(
        manager.root,
        status=STATUS_FAILED,  # üretim bitene kadar hazır sayılmaz
        created_by="stock",
        topic=topic,
        created_at=utcnow_iso(),
    )

    try:
        report("Tablo adayları aranıyor")
        search = search_candidates(topic, providers=providers or None)
        manager.project.subject = search.query
        manager.save_candidates(search)

        chosen = _choose_unused(search.top(20), exclude_slug=manager.project.slug)
        if chosen is None:
            raise StockError(
                f"'{topic}' için daha önce kullanılmamış, lisansı doğrulanmış "
                "aday bulunamadı"
            )
        manager.select_artwork(chosen)
        manager.save()
        report("Eser seçildi", chosen.title)

        run_auto_pipeline(
            manager=manager,
            duration=duration,
            stop_after="eslestirme",
            on_progress=on_progress,
        )
    except Exception as exc:  # noqa: BLE001 - hata sidecar'a yazılıp yükseltilir
        write_stock(manager.root, status=STATUS_FAILED, error=f"{type(exc).__name__}: {exc}")
        raise

    if not storyboard_is_ready(manager):
        write_stock(manager.root, status=STATUS_FAILED, error="senaryo veya kadraj eksik")
        raise StockError(f"{manager.project.slug}: senaryo eşleştirmesi tamamlanmadı")

    storyboard = manager.load_storyboard()
    write_stock(
        manager.root,
        status=STATUS_READY,
        error="",
        scenes=len(storyboard.scenes),
        ready_at=utcnow_iso(),
    )
    report("Stoğa eklendi", manager.project.slug)
    return manager


def _choose_unused(
    candidates: list[ArtworkCandidate], exclude_slug: str = ""
) -> Optional[ArtworkCandidate]:
    """Daha önce anlatılmamış ilk (yani en yüksek puanlı) eseri döndürür.

    Konu süzgeci bunu yakalayamıyor: iki farklı arama aynı popüler tabloya
    çıkabiliyor. Ölçüt eserdir.
    """
    used = used_artwork_ids(exclude_slug)
    for candidate in candidates:
        if candidate.source_id not in used:
            return candidate
    return None


def refill(
    target: int = DEFAULT_TARGET,
    *,
    max_new: int = 1,
    duration: int = 60,
    providers: Optional[list[str]] = None,
    on_progress: Optional[ProgressCallback] = None,
) -> list[str]:
    """Stok hedefin altındaysa üretim yapar; döndürdüğü liste yeni sluglar.

    `max_new` varsayılan olarak 1: zamanlayıcı sık çalışıp her seferinde tek
    senaryo üretsin diye. Tek koşuda üçünü birden üretmek 90 dk boyunca
    GPU'yu meşgul eder ve o sırada elle video üretmek imkânsızlaşır.
    """

    def report(label: str, detail: str = "") -> None:
        if on_progress:
            on_progress(label, detail)

    created: list[str] = []
    for _ in range(max(0, max_new)):
        report_now = survey()
        eksik = target - report_now.ready_count
        if eksik <= 0:
            report("Stok yeterli", f"{report_now.ready_count}/{target}")
            break
        report("Stok eksik", f"{report_now.ready_count}/{target} — üretiliyor")
        try:
            manager = produce_one(
                duration=duration, providers=providers, on_progress=on_progress
            )
        except (AutoPipelineError, StockError) as exc:
            report("Üretim başarısız", str(exc))
            break
        created.append(manager.project.slug)
    return created


# --------------------------------------------------------------- teslim


def script_text(storyboard) -> str:
    scenes = sorted(storyboard.scenes, key=lambda item: item.order)
    return SCENE_SEPARATOR.join(scene.narration.strip() for scene in scenes)


@dataclass
class Delivery:
    manager: TabloProjectManager
    text: str
    script_file: Path
    remaining: int


def take(slug: Optional[str] = None, *, reserve: bool = True) -> Delivery:
    """Stoktan bir senaryo alır ve rezerve eder."""
    report = survey()
    if slug:
        matches = [i for i in report.ready if i.slug == slug]
        if not matches:
            raise StockError(f"'{slug}' stokta hazır değil.")
        item = matches[0]
    else:
        if not report.ready:
            raise StockError(
                "Stok boş. `tablo.cli stok-doldur` çalıştırın veya zamanlayıcının "
                "üretmesini bekleyin."
            )
        item = report.ready[0]

    manager = TabloProjectManager.load(item.slug)
    storyboard = manager.load_storyboard()
    if storyboard is None:
        raise StockError(f"{item.slug}: storyboard.json okunamadı.")

    text = script_text(storyboard)
    target = manager.root / "storyboard" / "elevenlabs.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")

    if reserve:
        write_stock(manager.root, status=STATUS_RESERVED, reserved_at=utcnow_iso())

    return Delivery(
        manager=manager,
        text=text,
        script_file=target,
        remaining=max(0, report.ready_count - (1 if reserve else 0)),
    )


def release(slug: str) -> None:
    """Rezervasyonu geri alır (metni aldınız ama kullanmayacaksınız)."""
    manager = TabloProjectManager.load(slug)
    if not storyboard_is_ready(manager):
        raise StockError(f"{slug}: senaryo hazır değil, stoğa geri konamaz.")
    write_stock(manager.root, status=STATUS_READY, reserved_at="")


def mark_consumed(slug: str) -> None:
    """Video üretildi; proje stok sayımından tamamen düşer."""
    manager = TabloProjectManager.load(slug)
    write_stock(manager.root, status=STATUS_CONSUMED, consumed_at=utcnow_iso())


def adopt(slug: str) -> None:
    """Stok dışında üretilmiş hazır bir projeyi stoğa dahil eder."""
    manager = TabloProjectManager.load(slug)
    if not storyboard_is_ready(manager):
        raise StockError(f"{slug}: senaryo veya kadraj eksik, stoğa alınamaz.")
    write_stock(
        manager.root,
        status=STATUS_READY,
        created_by="adopt",
        adopted_at=utcnow_iso(),
    )


def copy_to_clipboard(text: str) -> bool:
    """Metni panoya kopyalar. Başarısızlık akışı durdurmaz — metin zaten ekranda."""
    try:
        import subprocess

        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
            input=text.encode("utf-8"),
            capture_output=True,
            timeout=15,
        )
        return proc.returncode == 0
    except Exception:  # noqa: BLE001 - pano yoksa (Linux/CI) sessizce geç
        return False


def age_hours(iso_text: str) -> float:
    try:
        stamp = datetime.fromisoformat(iso_text)
    except (TypeError, ValueError):
        return 0.0
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - stamp).total_seconds() / 3600
