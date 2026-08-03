from __future__ import annotations

from pathlib import Path

from tablo.project_manager import TabloProjectManager


def test_project_manager_saves_render_stage_outputs(tmp_path: Path) -> None:
    manager = TabloProjectManager.create("Render Testi", overwrite=True)
    manager.root = tmp_path / "render-testi"
    manager.ensure_dirs()
    scene = manager.root / "scenes" / "scene_001.mp4"
    combined = manager.root / "output" / "combined.mp4"
    final = manager.root / "output" / "final.mp4"
    for path in (scene, combined, final):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"mp4")

    manager.save_render_stage([scene], combined, final)

    data = manager.load_render_manifest()
    assert data["scene_files"] == [str(scene)]
    assert data["combined_video"] == str(combined)
    assert data["final_video"] == str(final)
    assert manager.project.stage == "completed"


def test_render_stage_stays_incomplete_when_final_video_missing(tmp_path: Path) -> None:
    """Diskte olmayan final video 'tamamlandı' diye kaydedilmemeli."""
    manager = TabloProjectManager.create("Render Testi Eksik", overwrite=True)
    manager.root = tmp_path / "render-testi-eksik"
    manager.ensure_dirs()
    scene = manager.root / "scenes" / "scene_001.mp4"
    combined = manager.root / "output" / "combined.mp4"
    for path in (scene, combined):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"mp4")
    silinmis_final = manager.root / "output" / "final.mp4"

    manager.save_render_stage([scene], combined, silinmis_final)

    assert manager.load_render_manifest()["final_video"] == ""
    assert manager.project.stage == "scenes_rendered"
