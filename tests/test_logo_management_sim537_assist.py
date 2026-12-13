"""FILE GUIDE
SIM-537 — Organize assist (CLIP/OCR) into proposal generation.

Covers OCR/name suggestions, folder→category mapping, graceful degrade
without Tesseract/embed index, LLM refine off by default, and Organize
assist payload on proposals.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.logo_management import (
    classify,
    config,
    db,
    proposal_generation,
    proposals,
    scanner,
    suggest_assist,
)
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def logo_mgmt_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    thumbs = data_dir / "thumbs"
    game_root = tmp_path / "static" / "logos"
    new_root = tmp_path / "new_library"
    (game_root / "teams").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    (new_root / "!! LOCATION").mkdir(parents=True)
    (new_root / "birds").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255), text: str | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGBA", (96, 96), color)
        if text:
            draw = ImageDraw.Draw(img)
            draw.text((12, 36), text, fill=(255, 255, 255, 255))
        img.save(path)

    opaque = new_root / "!A" / "Copy of Unsorted Mark (1).png"
    letter_like = new_root / "!A" / "img_9999.png"
    birds = new_root / "birds" / "blue_heron_logo.png"
    _write_png(opaque, (40, 160, 60, 255), text="Alpha")
    _write_png(letter_like, (200, 40, 40, 255), text="A")
    _write_png(birds, (40, 120, 200, 255))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "opaque": opaque,
        "letter_like": letter_like,
        "birds": birds,
        "data_dir": data_dir,
        "thumbs": thumbs,
    }


def _scan(env, monkeypatch):
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    return scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def test_opaque_stem_and_sanitize():
    assert suggest_assist.is_opaque_stem("Copy of Unsorted Mark (1)")
    assert suggest_assist.is_opaque_stem("img_9999")
    assert not suggest_assist.is_opaque_stem("blue_heron_logo")
    assert suggest_assist.sanitize_logo_name("Twin City Marks") == "Twin_City_Marks"


def test_ocr_letter_and_location_specials(logo_mgmt_env):
    env = logo_mgmt_env
    folders = suggest_assist.special_suggestions(env["new_root"], "A")
    assert any(f.folder == "!A" and f.reason == "ocr_letter" for f in folders)

    loc = suggest_assist.special_suggestions(env["new_root"], "Twin City")
    assert any(f.folder.upper() == "!! LOCATION" for f in loc)


def test_assist_degrades_without_tesseract(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(
        suggest_assist,
        "read_image_text",
        lambda path: ("", [], "none", ["no_tesseract"]),
    )
    result = suggest_assist.assist_for_image(
        env["opaque"],
        tags_root=env["new_root"],
        category_index={},
    )
    assert "no_tesseract" in result.degraded or "no_embed_index" in result.degraded
    assert result.llm_used is False


def test_map_folders_to_categories(logo_mgmt_env):
    env = logo_mgmt_env
    conn = db.connect(env["db_path"])
    from backend.logo_management.proposal_generation import _load_category_index

    index = _load_category_index(conn)
    conn.close()

    folders = [
        suggest_assist.FolderSuggestion("!A", 0.9, reason="ocr_letter", precheck=True),
        suggest_assist.FolderSuggestion("birds", 0.7, reason="visual", precheck=True),
        suggest_assist.FolderSuggestion("!! LOCATION", 0.78, reason="ocr_location"),
    ]
    ids, notes = suggest_assist.map_folders_to_categories(folders, index)
    assert len(ids) >= 2
    assert notes


def test_generation_with_mocked_ocr_populates_assist(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    conn = db.connect(env["db_path"])
    from backend.logo_management.proposal_generation import _load_category_index

    index = _load_category_index(conn)
    conn.close()
    cities = None
    for hits in index.values():
        for hit in hits:
            if hit["name"] == "Cities" and hit["family"] == "location":
                cities = hit["category_id"]
                break

    def _assist(*args, **kwargs):
        return suggest_assist.AssistResult(
            suggested_name="Twin_City",
            ocr_text="Twin City",
            folders=[
                suggest_assist.FolderSuggestion(
                    "!! LOCATION", 0.78, reason="ocr_location", precheck=True
                )
            ],
            category_ids=[cities] if cities else [],
            category_notes=["assist ocr_location → location/Cities"],
            low_confidence=False,
            llm_used=False,
            backend="ocr",
            degraded=[],
        )

    monkeypatch.setattr(
        "backend.logo_management.suggest_assist.assist_for_image", _assist
    )

    result = proposal_generation.run_proposal_generation(
        status="New",
        include_protected=False,
        visual_assist=True,
        llm_refine=False,
        db_path=env["db_path"],
    )
    assert result["running"] is False
    assert result["proposals_upserted"] >= 1
    assert result.get("llm_refine") is False

    listed = proposals.list_proposals(status="pending_review", db_path=env["db_path"])
    with_assist = [item for item in listed["items"] if item.get("assist")]
    assert with_assist
    sample = with_assist[0]
    assert sample["assist"]["ocr_text"] == "Twin City"
    assert sample["assist"]["suggested_name"] == "Twin_City"
    assert sample["assist"]["llm_used"] is False
    assert "Twin_City" in sample["proposed_filename"]


def test_llm_refine_off_by_default(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    called = {"llm": 0}

    def _fake_refine(*args, **kwargs):
        called["llm"] += 1
        return None

    monkeypatch.setattr(suggest_assist, "refine_with_llm", _fake_refine)
    monkeypatch.setattr(
        suggest_assist, "read_image_text", lambda path: ("", [], "none", ["no_tesseract"])
    )

    suggest_assist.assist_for_image(
        env["birds"],
        tags_root=env["new_root"],
        category_index={},
        config_assist=suggest_assist.SuggestConfig(llm_refine=False),
    )
    assert called["llm"] == 0


def test_api_generate_accepts_assist_flags(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    monkeypatch.setattr(
        "backend.logo_management.proposal_generation.config.DB_PATH", env["db_path"]
    )
    monkeypatch.setattr("backend.logo_management.proposals.config.DB_PATH", env["db_path"])

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    body = overview.json()
    assert "organize_assist" in body
    assert body["organize_assist"].get("llm_refine_default") is False

    started = client.post(
        "/api/logo-management/proposals/generate",
        json={
            "status": "New",
            "include_protected": False,
            "visual_assist": True,
            "llm_refine": False,
        },
    )
    assert started.status_code in (200, 409)
    client.post("/api/logo-management/proposals/generate/cancel")
