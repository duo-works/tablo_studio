"""Tablo Modu komut satırı — seslendirmesi dışarıda yapılan akış için.

Üç adımlık kullanım:

    python -m tablo.cli basla "gladiator arena"     # senaryo + kadrajlar
    #  → çıkan metni ElevenLabs'a yapıştır, mp3'ü indir
    python -m tablo.cli bitir <slug> --ses indirilen.mp3

Arayüzdeki akışın aynısını çalıştırır; yalnızca TTS adımı devre dışıdır.

`basla` bu donanımda ~30 dk sürdüğü için stok komutları var: arka planda
önceden üretilmiş senaryolar rafta bekler, `stok-al` anında metni verir.

    python -m tablo.cli stok-durum
    python -m tablo.cli stok-doldur --hedef 3
    python -m tablo.cli stok-al                    # metni ver + rezerve et
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tablo import stock
from tablo.auto_pipeline import AutoPipelineError, run_auto_pipeline
from tablo.project_manager import TabloProjectManager

# ElevenLabs paragraf aralarına doğal bir duraklama koyar. Sahneleri boş satırla
# ayırmak hem okumayı iyileştiriyor hem de sahne sınırlarının seste fiziksel bir
# karşılığı olmasını sağlıyor — hizalama tam oraya oturuyor.
SCENE_SEPARATOR = "\n\n"


def _progress(label: str, detail: str = "") -> None:
    print(f"  → {label}{': ' + detail if detail else ''}", flush=True)


def _script_text(storyboard) -> str:
    scenes = sorted(storyboard.scenes, key=lambda item: item.order)
    return SCENE_SEPARATOR.join(scene.narration.strip() for scene in scenes)


def _write_script_file(manager: TabloProjectManager, storyboard) -> Path:
    target = manager.root / "storyboard" / "elevenlabs.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_script_text(storyboard), encoding="utf-8")
    return target


def _print_handoff(manager: TabloProjectManager, storyboard) -> None:
    script_file = _write_script_file(manager, storyboard)
    scenes = sorted(storyboard.scenes, key=lambda item: item.order)
    print()
    print("=" * 70)
    print(f"PROJE: {manager.project.slug}")
    print(f"ESER : {manager.project.selected_artwork.title}")
    print(f"SAHNE: {len(scenes)}")
    print("=" * 70)
    print()
    print(_script_text(storyboard))
    print()
    print("=" * 70)
    print(f"Metin dosyası : {script_file}")
    print("Sonraki adım  : bu metni ElevenLabs'a yapıştır, mp3'ü indir, sonra:")
    print(f"  python -m tablo.cli bitir {manager.project.slug} --ses <indirilen.mp3>")
    print("=" * 70)


def cmd_basla(args: argparse.Namespace) -> int:
    # Yarım kalmış bir projeye devam etmek yeni proje açmaktan farklı: araştırma
    # ve senaryo diskte varsa yeniden üretilmez, LLM parası ikinci kez harcanmaz.
    manager = TabloProjectManager.load(args.proje) if args.proje else None
    if manager is not None:
        print(f"Proje: {manager.project.slug} (aşama: {manager.project.stage})")
    else:
        print(f"Konu: {args.konu or '(otomatik)'}")
    try:
        result = run_auto_pipeline(
            args.konu,
            duration=args.sure,
            providers=args.saglayici,
            on_progress=_progress,
            stop_after="eslestirme",
            force=args.bastan,
            manager=manager,
        )
    except AutoPipelineError as exc:
        print(f"\nHATA ({exc.step}): {exc}", file=sys.stderr)
        return 1

    storyboard = result.manager.load_storyboard()
    if storyboard is None:
        print("\nHATA: senaryo üretilemedi.", file=sys.stderr)
        return 1
    for warning in result.warnings:
        print(f"  ! {warning}")
    _print_handoff(result.manager, storyboard)
    return 0


def cmd_metin(args: argparse.Namespace) -> int:
    manager = TabloProjectManager.load(args.slug)
    storyboard = manager.load_storyboard()
    if storyboard is None:
        print(f"HATA: {args.slug} projesinde senaryo yok.", file=sys.stderr)
        return 1
    _print_handoff(manager, storyboard)
    return 0


def cmd_bitir(args: argparse.Namespace) -> int:
    source = Path(args.ses).expanduser()
    if not source.exists():
        print(f"HATA: ses dosyası bulunamadı: {source}", file=sys.stderr)
        return 1
    manager = TabloProjectManager.load(args.slug)
    print(f"Proje: {args.slug}")
    print(f"Ses  : {source}")
    try:
        result = run_auto_pipeline(
            manager=manager,
            on_progress=_progress,
            external_audio=source,
            external_align=args.hizalama,
            whisper_model=args.whisper_modeli,
            burn_subtitles=not args.altyazisiz,
            fps=args.fps,
        )
    except AutoPipelineError as exc:
        print(f"\nHATA ({exc.step}): {exc}", file=sys.stderr)
        return 1

    storyboard = manager.load_storyboard()
    print()
    for warning in result.warnings:
        print(f"  ! {warning}")
    if storyboard is not None:
        print("\nSahne süreleri:")
        for scene in sorted(storyboard.scenes, key=lambda item: item.order):
            print(
                f"  {scene.scene_id}  {scene.start_time:7.2f} → {scene.end_time:7.2f}"
                f"  ({scene.audio_duration:5.2f} sn)  {scene.narration[:48]}…"
            )
    print(f"\nHAZIR: {result.final_video}")
    # Video çıktıysa bu proje stok sayımından düşmeli; yoksa raf dolu
    # görünüp zamanlayıcı yeni senaryo üretmez.
    try:
        stock.mark_consumed(args.slug)
    except Exception:  # noqa: BLE001 - stok dışı proje olabilir
        pass

    if not args.drivesiz and result.final_video:
        _drive_yukle(manager, Path(result.final_video))
    return 0


def cmd_uret(args: argparse.Namespace) -> int:  # noqa: C901
    """Uçtan uca üretim: senaryo (varsa rafta) → ElevenLabs sesi → video → Drive.

    `bitir`den farkı seslendirmeyi KENDİSİ yapması. Dışarıdan mp3 beklemez,
    dolayısıyla whisper hizalaması da devrede değil: sahne süreleri ölçülüyor.
    """
    from tablo.audio.elevenlabs_voice_adapter import ElevenLabsError, ElevenLabsVoiceAdapter

    try:
        adapter = ElevenLabsVoiceAdapter(on_event=lambda m: print(f"  ! {m}"))
    except ElevenLabsError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1

    manager = TabloProjectManager.load(args.slug)
    storyboard = manager.load_storyboard()
    if storyboard is None:
        print(f"HATA: {args.slug} projesinde senaryo yok.", file=sys.stderr)
        return 1

    # Kota önden kontrol edilir: yarıda kalan bir seslendirme kotayı harcadığı
    # hâlde kullanılabilir video üretmez.
    gereken = sum(len(s.narration) for s in storyboard.scenes)
    kalan = adapter.total_remaining()
    print(f"Proje : {args.slug}")
    print(f"Dil   : {storyboard.language}")
    print(f"Kota  : {gereken} karakter gerekiyor, {kalan} kaldı")
    if gereken > kalan:
        print(
            f"HATA: kota yetersiz ({gereken} > {kalan}). Plan yükseltilmeli "
            "veya .env'e başka bir hesabın anahtarı eklenmeli.",
            file=sys.stderr,
        )
        return 1

    try:
        result = run_auto_pipeline(
            manager=manager,
            on_progress=_progress,
            voice_adapter=adapter,
            # Boş bırakılırsa pipeline Edge-TTS adını koyuyor; adapter onu
            # tanımayıp kendi sesine düşüyor. Açıkça boş geçmek daha dürüst.
            voice_name="",
            burn_subtitles=not args.altyazisiz,
            fps=args.fps,
        )
    except AutoPipelineError as exc:
        print(f"\nHATA ({exc.step}): {exc}", file=sys.stderr)
        return 1

    print(f"\nHAZIR: {result.final_video}")
    try:
        stock.mark_consumed(args.slug)
    except Exception:  # noqa: BLE001 - stok dışı proje olabilir
        pass

    if not args.drivesiz and result.final_video:
        # `uret` otomasyon yolu: yukleme dogrulandiktan sonra yerel kopya
        # siliniyor. `--sakla` ile kapatilir.
        _drive_yukle(manager, Path(result.final_video), temizle=not args.sakla)
    return 0


def cmd_gece(args: argparse.Namespace) -> int:
    """Gece koşusu: senaryo yoksa üret, sonra videoyu sonuna kadar götür.

    `stok-doldur` tek başına yeterli DEĞİL — o yalnızca senaryo üretir. Gece
    otomasyonunun istenen çıktısı Drive'da video; bu komut zinciri kapatıyor.

    Kota bitmişse hata değil: senaryo üretimi yine de yapılır (kota harcamaz)
    ve video adımı atlanır. Böylece kota yenilendiğinde raf dolu olur.
    """
    from tablo.audio.elevenlabs_voice_adapter import ElevenLabsError, ElevenLabsVoiceAdapter

    print(f"[gece] hedef stok {args.hedef}, bu koşuda en fazla {args.adet} video")

    # 1) Raf boşsa senaryo üret. Kota harcamaz, her koşuda güvenle çalışır.
    eklenen = stock.refill(target=args.hedef, max_new=args.senaryo, on_progress=_progress)
    print(f"[gece] yeni senaryo: {len(eklenen)}" + (f" ({', '.join(eklenen)})" if eklenen else ""))

    try:
        adapter = ElevenLabsVoiceAdapter(on_event=lambda m: print(f"  ! {m}"))
        kalan = adapter.total_remaining()
    except ElevenLabsError as exc:
        print(f"[gece] seslendirme kullanılamıyor, video adımı atlandı: {exc}", file=sys.stderr)
        return 0
    print(f"[gece] kota: {kalan} karakter")

    istenen = (args.dil or "").lower()
    uretilen = 0
    islenen: set[str] = set()
    for _ in range(max(1, args.adet)):
        # Dil süzgeci ELEME yapar, durdurmaz. Rafın başında yanlış dilde bir
        # senaryo durduğunda `break` etmek, gece koşusunun her gece hiçbir şey
        # üretmemesi demekti: eski Türkçe senaryolar kalıcı olarak önü tıkıyordu.
        secilen = None
        for item in stock.survey().ready:
            if item.slug in islenen:
                continue
            aday = TabloProjectManager.load(item.slug)
            sb = aday.load_storyboard()
            if sb is None:
                print(f"[gece] {item.slug}: senaryo okunamadı, atlandı", file=sys.stderr)
                islenen.add(item.slug)
                continue
            if istenen and (sb.language or "").lower() != istenen:
                print(f"[gece] {item.slug}: dil {sb.language}, beklenen {istenen} — atlandı")
                islenen.add(item.slug)
                continue
            secilen = (item.slug, aday, sb)
            break

        if secilen is None:
            print(f"[gece] rafta {istenen or 'uygun'} dilinde hazır senaryo yok")
            break

        slug, manager, storyboard = secilen
        islenen.add(slug)
        gereken = sum(len(s.narration) for s in storyboard.scenes)
        if gereken > kalan:
            print(f"[gece] kota yetmiyor ({gereken} > {kalan}); video adımı durdu")
            break

        print(f"\n[gece] üretiliyor: {slug} ({gereken} karakter)")
        try:
            sonuc = run_auto_pipeline(
                manager=manager,
                on_progress=_progress,
                voice_adapter=adapter,
                voice_name="",
                burn_subtitles=True,
                fps=args.fps,
            )
        except AutoPipelineError as exc:
            print(f"[gece] {slug} başarısız ({exc.step}): {exc}", file=sys.stderr)
            break

        try:
            stock.mark_consumed(slug)
        except Exception:  # noqa: BLE001
            pass
        if sonuc.final_video:
            _drive_yukle(manager, Path(sonuc.final_video), temizle=not args.sakla)
        uretilen += 1
        kalan -= gereken

    print(f"\n[gece] bitti — {uretilen} video üretildi, kalan kota ~{kalan}")
    return 0


def _drive_yukle(manager, video: Path, *, temizle: bool = False) -> bool:
    """Final videoyu Drive'a yükler. Hata video üretimini GEÇERSİZ KILMAZ.

    Render dakikalarca sürüyor; ağ hatası yüzünden tamamlanmış bir işi
    başarısız saymak yanlış olur. Yükleme başarısızsa uyarı yazılır, dosya
    diskte durur ve elle yüklenebilir.

    `temizle` verilirse yükleme DOĞRULANDIKTAN sonra yerel video ve ara
    dosyalar silinir. Doğrulama boyut karşılaştırmasıdır: "istek hata vermedi"
    ile "dosya karşıda eksiksiz duruyor" aynı şey değil, ve silme geri
    alınamıyor.
    """
    from tablo.publish.drive_uploader import DriveError, upload_file, verify_upload, video_name

    artwork = getattr(manager.project, "selected_artwork", None)
    baslik = ""
    if artwork:
        parcalar = [getattr(artwork, "title", "") or "", getattr(artwork, "artist", "") or ""]
        baslik = " — ".join(p for p in parcalar if p)
    ad = video_name(manager.project.slug, baslik)

    print(f"\nDrive'a yükleniyor: {ad}")
    try:
        sonuc = upload_file(video, name=ad)
    except DriveError as exc:
        print(f"  ! Drive yüklemesi başarısız: {exc}", file=sys.stderr)
        print("    Video diskte duruyor; sorunu giderip elle yükleyebilirsin.", file=sys.stderr)
        return False
    print(f"  Drive: {sonuc.link}")

    if not temizle:
        return True

    yerel = video.stat().st_size
    try:
        uzak = verify_upload(sonuc.file_id, yerel)
    except DriveError as exc:
        print(f"  ! Doğrulama yapılamadı, yerel dosya SİLİNMEDİ: {exc}", file=sys.stderr)
        return True
    if not uzak:
        print(
            f"  ! Drive'daki boyut yerelle uyuşmuyor ({yerel} byte); yerel dosya SİLİNMEDİ.",
            file=sys.stderr,
        )
        return True

    _yerel_temizle(manager, video)
    return True


def _yerel_temizle(manager, video: Path) -> None:
    """Yüklemesi doğrulanmış videonun yerel kopyasını ve ara dosyalarını siler.

    `artwork/` ve `audio/` KORUNUR: orijinal görsel olmadan yeniden render
    edilemez, anlatım sesini yeniden üretmek ise ElevenLabs kotası harcar.
    Silinenlerin hepsi bu ikisinden yeniden üretilebilir.
    """
    silinen = 0
    hedefler = [video, video.parent / "combined.mp4", video.parent / "scene_concat.txt"]
    hedefler += sorted((manager.root / "scenes").glob("*.mp4"))
    for hedef in hedefler:
        try:
            if hedef.is_file():
                silinen += hedef.stat().st_size
                hedef.unlink()
        except OSError as exc:  # noqa: PERF203 - tek dosya hatasi akisi kesmemeli
            print(f"  ! Silinemedi {hedef.name}: {exc}", file=sys.stderr)
    print(f"  Yerel temizlik: {silinen / 1e6:.1f} MB serbest (artwork ve audio korundu)")


# --------------------------------------------------------------- stok


def cmd_stok_durum(args: argparse.Namespace) -> int:
    report = stock.survey()
    hedef = args.hedef
    print()
    print(f"STOK: {report.ready_count}/{hedef} hazır")
    print("=" * 70)
    if report.ready:
        for item in report.ready:
            yas = stock.age_hours(item.created_at)
            print(
                f"  ✓ {item.slug:<45} {item.scenes} sahne  {yas:.0f} sa önce"
            )
    else:
        print("  (boş)")
    for label, items in (
        ("rezerve", report.reserved),
        ("kullanıldı", report.consumed),
        ("başarısız", report.failed),
    ):
        if items:
            print(f"\n  {label}: " + ", ".join(i.slug for i in items))
    if report.unmanaged:
        print(
            "\n  stok dışı hazır projeler (stok-ekle ile dahil edilebilir): "
            + ", ".join(i.slug for i in report.unmanaged)
        )
    print("=" * 70)
    return 0


def cmd_stok_doldur(args: argparse.Namespace) -> int:
    print(f"Hedef stok: {args.hedef} · bu koşuda en fazla {args.adet} üretim")
    created = stock.refill(
        target=args.hedef,
        max_new=args.adet,
        duration=args.sure,
        providers=args.saglayici,
        on_progress=_progress,
    )
    if created:
        print("\nEklenen: " + ", ".join(created))
    else:
        print("\nYeni senaryo üretilmedi.")
    return 0


def cmd_stok_al(args: argparse.Namespace) -> int:
    try:
        delivery = stock.take(args.slug, reserve=not args.rezervesiz)
    except stock.StockError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    _print_handoff(delivery.manager, delivery.manager.load_storyboard())
    if stock.copy_to_clipboard(delivery.text):
        print("Metin panoya kopyalandı.")
    print(f"Stokta kalan  : {delivery.remaining}")
    return 0


def cmd_stok_ekle(args: argparse.Namespace) -> int:
    try:
        stock.adopt(args.slug)
    except stock.StockError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    print(f"{args.slug} stoğa eklendi.")
    return 0


def cmd_stok_birak(args: argparse.Namespace) -> int:
    try:
        stock.release(args.slug)
    except stock.StockError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    print(f"{args.slug} rezervasyonu kaldırıldı, stoğa geri kondu.")
    return 0


def cmd_liste(_: argparse.Namespace) -> int:
    projects = TabloProjectManager.list_projects()
    if not projects:
        print("Kayıtlı proje yok.")
        return 0
    for item in projects:
        print(f"  {item.get('slug', '?'):<45} {item.get('stage', '?')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tablo",
        description="Tablo Modu — seslendirmesi dışarıda yapılan video üretimi",
    )
    subparsers = parser.add_subparsers(dest="komut", required=True)

    start = subparsers.add_parser("basla", help="Senaryo ve kadrajları üret, metni ver")
    start.add_argument("konu", nargs="?", default="", help="Video konusu (boşsa otomatik)")
    start.add_argument("--sure", type=int, default=60, help="Hedef süre (sn)")
    start.add_argument(
        "--saglayici", nargs="*", default=None, help="Müze kaynakları (met artic)"
    )
    start.add_argument(
        "--proje", default=None, help="Yarım kalmış bir projeye devam et (slug)"
    )
    start.add_argument(
        "--bastan", action="store_true", help="Kayıtlı çıktıları yok say, her şeyi yeniden üret"
    )
    start.set_defaults(func=cmd_basla)

    text = subparsers.add_parser("metin", help="Var olan projenin anlatım metnini yazdır")
    text.add_argument("slug")
    text.set_defaults(func=cmd_metin)

    finish = subparsers.add_parser("bitir", help="Dış sesi hizala ve final.mp4 üret")
    finish.add_argument("slug")
    finish.add_argument("--ses", required=True, help="ElevenLabs'tan inen mp3/wav")
    finish.add_argument(
        "--hizalama",
        choices=("auto", "whisper", "silence"),
        default="auto",
        help="Sahne sınırı bulma yöntemi. auto: whisper dener, olmazsa sessizliğe düşer",
    )
    finish.add_argument("--whisper-modeli", default="small", dest="whisper_modeli")
    finish.add_argument("--fps", type=int, default=30)
    finish.add_argument("--altyazisiz", action="store_true", help="Altyazıyı videoya gömme")
    finish.add_argument(
        "--drivesiz", action="store_true", help="Videoyu Google Drive'a yükleme"
    )
    finish.set_defaults(func=cmd_bitir)

    produce = subparsers.add_parser(
        "uret", help="Uçtan uca: ElevenLabs sesi + video + Drive (dış mp3 gerekmez)"
    )
    produce.add_argument("slug")
    produce.add_argument("--fps", type=int, default=30)
    produce.add_argument("--altyazisiz", action="store_true", help="Altyazıyı videoya gömme")
    produce.add_argument("--drivesiz", action="store_true", help="Drive'a yükleme")
    produce.add_argument(
        "--sakla",
        action="store_true",
        help="Drive'a yükledikten sonra yerel videoyu silme (varsayılan: sil)",
    )
    produce.set_defaults(func=cmd_uret)

    night = subparsers.add_parser(
        "gece", help="Gece koşusu: senaryo üret + video + Drive + yerel temizlik"
    )
    night.add_argument("--hedef", type=int, default=3, help="Raftaki hedef senaryo sayısı")
    night.add_argument("--senaryo", type=int, default=1, help="Bu koşuda en fazla kaç senaryo üretilsin")
    night.add_argument("--adet", type=int, default=1, help="Bu koşuda en fazla kaç video üretilsin")
    night.add_argument("--dil", default="en", help="Yalnızca bu dildeki senaryoları işle (boş = hepsi)")
    night.add_argument("--fps", type=int, default=30)
    night.add_argument("--sakla", action="store_true", help="Drive'a yükledikten sonra yerel videoyu silme")
    night.set_defaults(func=cmd_gece)

    listing = subparsers.add_parser("liste", help="Projeleri listele")
    listing.set_defaults(func=cmd_liste)

    # ------------------------------------------------------------- stok
    status = subparsers.add_parser("stok-durum", help="Rafta kaç senaryo hazır")
    status.add_argument("--hedef", type=int, default=stock.DEFAULT_TARGET)
    status.set_defaults(func=cmd_stok_durum)

    fill = subparsers.add_parser(
        "stok-doldur", help="Stok hedefin altındaysa yeni senaryo üret"
    )
    fill.add_argument("--hedef", type=int, default=stock.DEFAULT_TARGET)
    fill.add_argument(
        "--adet", type=int, default=1, help="Bu koşuda en fazla kaç senaryo üretilsin"
    )
    fill.add_argument("--sure", type=int, default=60, help="Hedef video süresi (sn)")
    fill.add_argument("--saglayici", nargs="*", default=None)
    fill.set_defaults(func=cmd_stok_doldur)

    take = subparsers.add_parser("stok-al", help="Hazır senaryoyu ver ve rezerve et")
    take.add_argument("slug", nargs="?", default=None, help="Belirli bir proje (boşsa en eski)")
    take.add_argument(
        "--rezervesiz", action="store_true", help="Rezerve etme, yalnızca göster"
    )
    take.set_defaults(func=cmd_stok_al)

    adopt = subparsers.add_parser("stok-ekle", help="Var olan hazır projeyi stoğa dahil et")
    adopt.add_argument("slug")
    adopt.set_defaults(func=cmd_stok_ekle)

    release = subparsers.add_parser("stok-birak", help="Rezervasyonu geri al")
    release.add_argument("slug")
    release.set_defaults(func=cmd_stok_birak)
    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows konsolu varsayılan olarak cp1254 kullanıyor ve anlatım metnindeki
    # Türkçe harfleri bozuyordu. Metin buradan kopyalanıp ElevenLabs'a
    # yapıştırılacağı için bu kozmetik değil, çıktıyı bozan bir hata.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
