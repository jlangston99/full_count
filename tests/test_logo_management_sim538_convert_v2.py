"""SIM-538 Convert v2 — PSD/SVG(/HTML) loaders, watch path, delete-original audit."""

from __future__ import annotations

import gzip
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import config, convert_png, image_loader, operations
from backend.main import app


@pytest.fixture
def convert_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    data_dir.mkdir()
    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", data_dir / "thumbs")
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", tmp_path / "library")
    return {"db_path": db_path, "root": tmp_path, "data_dir": data_dir}


def _mini_svg() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
        '<rect width="64" height="64" fill="#c41e3a"/>'
        '<circle cx="32" cy="32" r="18" fill="#fff"/>'
        "</svg>"
    )


def test_convert_svg_to_png(convert_env):
    env = convert_env
    svg = env["root"] / "mark.svg"
    svg.write_text(_mini_svg(), encoding="utf-8")

    result = convert_png.convert_paths([str(svg)], db_path=env["db_path"])
    assert result["converted"] == 1
    out = Path(result["items_converted"][0]["output_path"])
    assert out.exists() and out.suffix.lower() == ".png"
    assert svg.exists(), "default must keep original"
    assert result["delete_original"] is False
    ops = operations.list_operations(action_type=operations.ACTION_CONVERT_PNG, db_path=env["db_path"])
    assert ops["total"] >= 1


def test_convert_svgz_and_html_embedded_svg(convert_env):
    env = convert_env
    svgz = env["root"] / "mark.svgz"
    with gzip.open(svgz, "wb") as handle:
        handle.write(_mini_svg().encode("utf-8"))
    html = env["root"] / "badge.html"
    html.write_text(f"<html><body>{_mini_svg()}</body></html>", encoding="utf-8")

    result = convert_png.convert_paths([str(svgz), str(html)], db_path=env["db_path"])
    assert result["converted"] == 2
    assert result["failed"] == 0
    for item in result["items_converted"]:
        assert Path(item["output_path"]).exists()


def test_psd_extension_uses_loader(convert_env, monkeypatch):
    env = convert_env
    psd = env["root"] / "crest.psd"
    psd.write_bytes(b"not-a-real-psd")

    fake = Image.new("RGBA", (16, 16), (10, 20, 30, 255))

    def _fake_psd(_path):
        return fake.copy()

    monkeypatch.setattr(image_loader, "_load_psd", _fake_psd)
    result = convert_png.convert_paths([str(psd)], db_path=env["db_path"])
    assert result["converted"] == 1
    assert Path(result["items_converted"][0]["output_path"]).exists()


def test_delete_original_false_by_default_and_audited_when_true(convert_env):
    env = convert_env
    jpg = env["root"] / "photo.jpg"
    Image.new("RGB", (20, 20), (40, 80, 120)).save(jpg, "JPEG")

    keep = convert_png.convert_paths([str(jpg)], db_path=env["db_path"])
    assert keep["deleted_originals"] == 0
    assert jpg.exists()

    jpg2 = env["root"] / "photo2.jpg"
    Image.new("RGB", (20, 20), (40, 80, 120)).save(jpg2, "JPEG")
    deleted = convert_png.convert_paths(
        [str(jpg2)], delete_original=True, db_path=env["db_path"]
    )
    assert deleted["deleted_originals"] == 1
    assert not jpg2.exists()
    ops = operations.list_operations(action_type=operations.ACTION_CONVERT_PNG, db_path=env["db_path"])
    audited = [o for o in ops["items"] if o["meta"].get("delete_original") is True]
    assert audited
    assert audited[-1]["meta"].get("deleted_original_count", 0) >= 1


def test_rembg_policy_documented_in_capabilities():
    caps = convert_png.convert_png_capabilities()
    assert caps["rembg_default"] is False
    assert caps["delete_original_default"] is False
    assert "optional" in caps["rembg_policy"].lower()
    assert "psd" in " ".join(caps["supported_extensions"])
    assert "svg" in " ".join(caps["supported_extensions"])


def test_watch_converts_new_file(convert_env):
    env = convert_env
    watch_dir = env["root"] / "zzz toBePNGed"
    watch_dir.mkdir()
    service = convert_png.ConvertWatchService()
    try:
        started = service.start(
            watch_dir,
            remove_background=False,
            delete_original=False,
            scan_existing=False,
            db_path=env["db_path"],
        )
        assert started["running"] is True

        jpg = watch_dir / "drop.jpg"
        Image.new("RGB", (18, 18), (200, 10, 10)).save(jpg, "JPEG")
        # Drive enqueue directly (more reliable than waiting on Observer in CI).
        service.enqueue_path(jpg, delay=False)

        deadline = time.time() + 8
        while time.time() < deadline:
            status = service.status()
            if status["converted_count"] >= 1 and status["pending"] == 0 and not status["converting"]:
                break
            time.sleep(0.1)

        status = service.status()
        assert status["converted_count"] >= 1
        assert (watch_dir / "drop.png").exists()
        assert jpg.exists(), "watch must keep originals by default"
        ops = operations.list_operations(
            action_type=operations.ACTION_CONVERT_PNG, db_path=env["db_path"]
        )
        assert any(o["meta"].get("source") == "watch" for o in ops["items"])
    finally:
        service.stop()


def test_can_enqueue_known_extensions():
    assert image_loader.can_enqueue_for_conversion("x.psd")
    assert image_loader.can_enqueue_for_conversion("x.SVG")
    assert image_loader.can_enqueue_for_conversion("x.html")
    assert not image_loader.is_known_convert_extension("x.exe")


def test_api_convert_capabilities_and_watch(convert_env, monkeypatch):
    env = convert_env
    monkeypatch.setattr(config, "DATA_DIR", env["data_dir"])
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])

    # Isolate global watch service for API tests
    isolated = convert_png.ConvertWatchService()
    monkeypatch.setattr(convert_png, "_watch_service", isolated)

    api = TestClient(app)
    caps = api.get("/api/logo-management/convert-png")
    assert caps.status_code == 200
    body = caps.json()
    assert "rembg_policy" in body
    assert body["delete_original_default"] is False
    assert "loaders" in body

    watch_dir = env["root"] / "watch_api"
    watch_dir.mkdir()
    start = api.post(
        "/api/logo-management/convert-png/watch",
        json={
            "watch_path": str(watch_dir),
            "delete_original": False,
            "remove_background": False,
            "scan_existing": False,
        },
    )
    assert start.status_code == 200
    assert start.json()["running"] is True

    status = api.get("/api/logo-management/convert-png/watch")
    assert status.status_code == 200
    assert status.json()["running"] is True

    stop = api.post("/api/logo-management/convert-png/watch/stop")
    assert stop.status_code == 200
    assert stop.json()["running"] is False
