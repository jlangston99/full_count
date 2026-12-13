"""FILE GUIDE
SIM-565 — Read logo image text and match it to team / tag folder names.

Covers RapidOCR reads, white-on-transparent lettering, OCR slips,
exact abbreviations, no-text logos, filename isolation, and Organize
assist payload fields shown on the review card.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from backend.logo_management import config, name_index, suggest_assist


def _font(size: int = 28):
    for candidate in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        path = Path(candidate)
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _write_text_png(
    path: Path,
    text: str,
    *,
    bg=(255, 255, 255, 255),
    fill=(0, 0, 0, 255),
    size=(280, 90),
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", size, bg)
    draw = ImageDraw.Draw(img)
    draw.text((16, 28), text, fill=fill, font=_font())
    img.save(path)
    return path


@pytest.fixture
def tags_root(tmp_path, monkeypatch):
    root = tmp_path / "new_library"
    (root / "knights").mkdir(parents=True)
    (root / "man knights").mkdir(parents=True)
    (root / "!A").mkdir(parents=True)
    (root / "!! LOCATION").mkdir(parents=True)
    (root / "!! NICKNAME").mkdir(parents=True)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", root)
    return root


@pytest.fixture
def fixture_index(tags_root):
    extras = [
        name_index.NameEntry(
            kind="team",
            value="Andover Knights",
            display="Andover Knights",
            team_name="Andover Knights",
            nickname="Knights",
            city="Andover",
            abbreviation="AND",
        ),
        name_index.NameEntry(
            kind="nickname",
            value="Knights",
            display="Andover Knights",
            team_name="Andover Knights",
            nickname="Knights",
            city="Andover",
            abbreviation="AND",
        ),
        name_index.NameEntry(
            kind="city",
            value="Andover",
            display="Andover Knights",
            team_name="Andover Knights",
            nickname="Knights",
            city="Andover",
            abbreviation="AND",
        ),
        name_index.NameEntry(
            kind="abbreviation",
            value="BOS",
            display="Boston",
            team_name="Boston",
            abbreviation="BOS",
        ),
        name_index.NameEntry(kind="league", value="Atlantic League", display="Atlantic League"),
        name_index.NameEntry(kind="tournament", value="Gold Cup", display="Gold Cup"),
    ]
    return name_index.build_name_index(
        tags_root=tags_root,
        extra_entries=extras,
        include_game_db=False,
    )


def test_clean_text_matches_team_and_knights_folder(tags_root, fixture_index, tmp_path):
    path = _write_text_png(tmp_path / "clean.png", "ANDOVER KNIGHTS")
    text, words, backend, degraded = suggest_assist.read_image_text(path)
    assert backend == "rapidocr"
    assert not degraded
    assert "KNIGHT" in text.upper() or "ANDOVER" in text.upper()
    assert words

    match = name_index.match_image_text(text, fixture_index)
    assert match["matched"] is True
    assert "Andover Knights" in (match["label"] or match["team_name"])
    assert any("knight" in folder.lower() for folder in match["folders"])
    assert match["suggested_name"] == "Andover_Knights"
    assert "→" in match["line"]


def test_white_on_transparent_text_is_read(tmp_path):
    path = _write_text_png(
        tmp_path / "white_on_clear.png",
        "KNIGHTS",
        bg=(0, 0, 0, 0),
        fill=(255, 255, 255, 255),
    )
    text, _words, backend, degraded = suggest_assist.read_image_text(path)
    assert backend == "rapidocr"
    assert not degraded
    assert "KNIGHT" in text.upper()


def test_ocr_slip_zero_and_one_still_match(fixture_index):
    match = name_index.match_image_text("AND0VER KN1GHTS", fixture_index)
    assert match["matched"] is True
    assert match["team_name"] == "Andover Knights" or match["matched_nickname"]


def test_abbreviation_requires_exact_match(fixture_index):
    hit = name_index.match_image_text("BOS", fixture_index)
    assert hit["matched"] is True
    assert hit["kind"] == "abbreviation" or hit["matched_value"] == "BOS"

    miss = name_index.match_image_text("B0S", fixture_index)
    # Short abbreviations must match exactly — a 0/O slip is not enough.
    assert miss["matched"] is False or miss["matched_value"] != "BOS"


def test_no_text_logo_has_empty_read(tags_root, tmp_path):
    path = tmp_path / "blank.png"
    Image.new("RGBA", (64, 64), (20, 80, 160, 255)).save(path)
    text, words, backend, degraded = suggest_assist.read_image_text(path)
    assert backend == "rapidocr"
    assert text == ""
    assert words == []
    result = suggest_assist.assist_for_image(
        path,
        tags_root=tags_root,
        name_index=name_index.build_name_index(tags_root=tags_root, include_game_db=False),
    )
    assert result.ocr_text == ""
    assert not (result.text_match or {}).get("matched")


def test_filename_is_not_used_by_image_text_matcher(fixture_index, tmp_path):
    path = _write_text_png(tmp_path / "andover_knights.png", "HELLO")
    text, _words, _backend, _deg = suggest_assist.read_image_text(path)
    match = name_index.match_image_text(text or "HELLO", fixture_index)
    assert match["matched"] is False
    result = suggest_assist.assist_for_image(
        path,
        tags_root=fixture_index and Path(config.NEW_LIBRARY_ROOT),
        name_index=fixture_index,
    )
    assert result.ocr_text
    assert "HELLO" in result.ocr_text.upper()
    assert not (result.text_match or {}).get("matched")
    # Suggested name must not be taken from the filename.
    assert "andover" not in (result.suggested_name or "").lower()


def test_assist_payload_shows_read_text_and_match(tags_root, fixture_index, tmp_path):
    path = _write_text_png(tmp_path / "img_0042.png", "ANDOVER KNIGHTS")
    result = suggest_assist.assist_for_image(
        path,
        tags_root=tags_root,
        name_index=fixture_index,
    )
    meta = result.to_meta()
    assert meta["ocr_text"]
    assert meta["ocr_backend"] == "rapidocr"
    assert meta["text_match"]["line"].startswith("Text reads:")
    assert meta["suggested_name"] == "Andover_Knights"
    assert any(f["reason"] == "image_text" for f in meta["folders"])
    assert any("knight" in f["folder"].lower() for f in meta["folders"])


def test_capability_status_reports_ocr_backend():
    caps = suggest_assist.capability_status()
    assert caps["ocr"] is True
    assert caps["ocr_backend"] == "rapidocr"
    assert caps["ocr_rapidocr"] is True


def test_measure_text_match_share_on_sample(tags_root, fixture_index, tmp_path):
    good = _write_text_png(tmp_path / "knights.png", "KNIGHTS")
    blank = tmp_path / "blank.png"
    Image.new("RGBA", (48, 48), (10, 10, 10, 255)).save(blank)
    report = suggest_assist.measure_text_match_share(
        [
            {
                "source_path": str(good),
                "filename": "andover_knights.png",
                "applied_folders": ["knights"],
            },
            {"source_path": str(blank), "filename": "blank.png", "applied_folders": []},
        ],
        name_index=fixture_index,
        tags_root=tags_root,
    )
    assert report["sampled"] >= 1
    assert report["share"] > 0
