"""Tablo Modu komut satırı — seslendirmesi dışarıda yapılan akış için.

Üç adımlık kullanım:

    python -m tablo.cli basla "gladiator arena"     # senaryo + kadrajlar
    #  → çıkan metni ElevenLabs'a yapıştır, mp3'ü indir
    python -m tablo.cli bitir <slug> --ses indirilen.mp3

Arayüzdeki akışın aynısını çalıştırır; yalnızca TTS adımı devre dışıdır.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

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
    finish.set_defaults(func=cmd_bitir)

    listing = subparsers.add_parser("liste", help="Projeleri listele")
    listing.set_defaults(func=cmd_liste)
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
