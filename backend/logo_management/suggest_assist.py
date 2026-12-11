"""
FILE GUIDE — logo_management/suggest_assist.py
==============================================
SIM-537 / SIM-542: CLIP/OCR organize assist for proposal generation.

Ports standalone suggest.py heuristics (OCR letter/location, opaque-name
rename, visual folder ranking) into Full Count category IDs. Optional LLM
refine (SIM-542) is behind a feature flag default OFF and only runs when
the flag is on, an API key is configured, and callers pass llm_refine=True.

Graceful degrade: missing Tesseract / onnxruntime / embed index → empty
visual/OCR fields; callers still get heuristic-only proposals. Cloud LLM
is never required for core Organize.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from backend.logo_management import config, folder_embed_index as embed_index

DEFAULT_TOP_K = 8
DEFAULT_PRECHECK_THRESHOLD = 0.55
LOW_CONFIDENCE_GAP = 0.08
LOW_CONFIDENCE_TOP = 0.50

_OPAQUE_STEM_RE = re.compile(
    r"^(?:"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|[0-9a-f]{16,}"
    r"|\d{5,}"
    r"|img[_-]?\d+"
    r"|image[_-]?\d+"
    r"|logo[_-]?\d+"
    r"|download"
    r"|untitled.*"
    r"|copy\s+of\s+.*"
    r")$",
    re.IGNORECASE,
)

_LETTER_TAG = re.compile(r"^![A-Za-z]$")

_FOLDER_CATEGORY_HINTS: dict[str, tuple[str, str]] = {
    "!! location": ("location", "Cities"),
    "!! location nickname": ("location", "Nicknames"),
    "!! nickname": ("location", "Nicknames"),
    "!! leagues": ("object", "Themes"),
    "birds": ("object", "Birds"),
    "bird": ("object", "Birds"),
    "mammals": ("object", "Mammals"),
    "animals": ("object", "Animals"),
    "themes": ("object", "Themes"),
    "objects": ("object", "Objects"),
}


@dataclass
class FolderSuggestion:
    folder: str
    score: float
    reason: str = "visual"
    precheck: bool = False


@dataclass
class SuggestConfig:
    top_k: int = DEFAULT_TOP_K
    precheck_threshold: float = DEFAULT_PRECHECK_THRESHOLD
    llm_refine: bool = False
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_base_url: str = "https://api.openai.com/v1"


@dataclass
class AssistResult:
    suggested_name: str = ""
    ocr_text: str = ""
    folders: list[FolderSuggestion] = field(default_factory=list)
    category_ids: list[str] = field(default_factory=list)
    category_notes: list[str] = field(default_factory=list)
    low_confidence: bool = True
    llm_used: bool = False
    backend: str = "none"
    degraded: list[str] = field(default_factory=list)
    applied_name: bool = False

    def to_meta(self) -> dict[str, Any]:
        return {
            "suggested_name": self.suggested_name,
            "ocr_text": self.ocr_text,
            "folders": [asdict(f) for f in self.folders],
            "category_ids": list(self.category_ids),
            "low_confidence": self.low_confidence,
            "llm_used": self.llm_used,
            "backend": self.backend,
            "degraded": list(self.degraded),
            "applied_name": self.applied_name,
        }


def is_opaque_stem(stem: str) -> bool:
    value = (stem or "").strip()
    if not value:
        return True
    if _OPAQUE_STEM_RE.match(value):
        return True
    alnum = re.sub(r"[^A-Za-z0-9]", "", value)
    if len(alnum) >= 8 and sum(c.isalpha() for c in alnum) < 3:
        return True
    return False


def sanitize_logo_name(text: str, *, max_len: int = 80) -> str:
    words = re.findall(r"[A-Za-z0-9]+", text or "")
    if not words:
        return ""
    words = [w for w in words if len(w) > 1 or w.isupper()]
    if not words:
        return ""
    name = "_".join(words)
    name = re.sub(r"_+", "_", name).strip("_")
    if len(name) > max_len:
        name = name[:max_len].rstrip("_")
    return name


def try_ocr(image_path: str | Path) -> tuple[str, list[str]]:
    """Best-effort OCR; returns (text, degrade_reasons)."""
    path = Path(image_path)
    if not path.is_file():
        return "", ["missing_file"]
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return "", ["no_tesseract"]

    try:
        with Image.open(path) as img:
            if img.mode == "RGBA":
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[3])
                rgb = bg
            else:
                rgb = img.convert("RGB")
            text = pytesseract.image_to_string(rgb, config="--psm 6")
        return " ".join(text.split()), []
    except Exception:
        return "", ["ocr_failed"]


def _letter_from_ocr(text: str) -> str | None:
    cleaned = re.sub(r"[^A-Za-z]", "", text or "")
    if len(cleaned) == 1:
        return cleaned.upper()
    tokens = re.findall(r"[A-Za-z]+", text or "")
    if len(tokens) == 1 and len(tokens[0]) == 1:
        return tokens[0].upper()
    return None


def _looks_like_location(text: str) -> bool:
    if not text:
        return False
    words = re.findall(r"[A-Za-z][A-Za-z'.-]+", text)
    if not words:
        return False
    joined = " ".join(words)
    if len(joined) < 3:
        return False
    if len(words) >= 2:
        return True
    return words[0][:1].isupper() and len(words[0]) >= 4


def _looks_like_nickname(text: str) -> bool:
    if not text:
        return False
    words = re.findall(r"[A-Za-z][A-Za-z'.-]+", text)
    if len(words) != 1:
        return False
    w = words[0]
    return len(w) >= 4 and w[:1].isupper()


def _folder_exists(tags_root: Path, name: str) -> bool:
    if not tags_root.is_dir():
        return False
    if (tags_root / name).is_dir():
        return True
    # Case-insensitive match for Windows library trees.
    target = name.lower()
    try:
        for entry in tags_root.iterdir():
            if entry.is_dir() and entry.name.lower() == target:
                return True
    except OSError:
        return False
    return False


def special_suggestions(tags_root: str | Path, ocr_text: str) -> list[FolderSuggestion]:
    out: list[FolderSuggestion] = []
    root = Path(tags_root)

    letter = _letter_from_ocr(ocr_text)
    if letter:
        folder = f"!{letter}"
        if _folder_exists(root, folder):
            out.append(
                FolderSuggestion(
                    folder=folder,
                    score=0.9,
                    reason="ocr_letter",
                    precheck=True,
                )
            )

    if _looks_like_location(ocr_text):
        for name, score in (
            ("!! LOCATION", 0.78),
            ("!! LOCATION NICKNAME", 0.55),
        ):
            if _folder_exists(root, name):
                out.append(
                    FolderSuggestion(
                        folder=name,
                        score=score,
                        reason="ocr_location",
                        precheck=name == "!! LOCATION",
                    )
                )
    elif _looks_like_nickname(ocr_text):
        name = "!! NICKNAME"
        if _folder_exists(root, name):
            out.append(
                FolderSuggestion(
                    folder=name,
                    score=0.72,
                    reason="ocr_nickname",
                    precheck=True,
                )
            )
    return out


def suggest_filename(
    path: Path,
    ocr_text: str,
    folders: list[FolderSuggestion],
) -> str:
    stem = path.stem
    from_ocr = sanitize_logo_name(ocr_text)
    opaque = is_opaque_stem(stem)

    if from_ocr and (opaque or len(from_ocr) >= 4):
        if opaque or from_ocr.lower() not in stem.lower().replace(" ", "_"):
            return from_ocr

    if opaque:
        themes = [s for s in folders if embed_index.is_theme_folder(s.folder)]
        if themes:
            token = sanitize_logo_name(themes[0].folder.replace("!", ""))
            if token:
                short = re.sub(r"[^A-Za-z0-9]", "", stem)[:8] or "logo"
                return f"{token}_{short}"
    return ""


def _merge_suggestions(
    visual: list[tuple[str, float]],
    specials: list[FolderSuggestion],
    *,
    threshold: float,
    top_k: int,
) -> list[FolderSuggestion]:
    by_folder: dict[str, FolderSuggestion] = {}
    for folder, score in visual:
        by_folder[folder] = FolderSuggestion(
            folder=folder,
            score=score,
            reason="visual",
            precheck=False,
        )
    for spec in specials:
        existing = by_folder.get(spec.folder)
        if existing is None or spec.score > existing.score:
            by_folder[spec.folder] = spec
        elif existing is not None:
            existing.precheck = existing.precheck or spec.precheck

    merged = sorted(by_folder.values(), key=lambda s: s.score, reverse=True)
    theme: list[FolderSuggestion] = []
    special_kept: list[FolderSuggestion] = []
    for s in merged:
        if embed_index.is_letter_folder(s.folder) or embed_index.is_text_special_folder(
            s.folder
        ):
            special_kept.append(s)
        else:
            theme.append(s)
    theme = theme[:top_k]

    if theme:
        top = theme[0]
        second = theme[1].score if len(theme) > 1 else 0.0
        gap = top.score - second
        top.precheck = top.score >= threshold or (
            top.score >= threshold * 0.75 and gap >= 0.08
        )
        for s in theme[1:]:
            s.precheck = s.score >= max(threshold + 0.08, 0.7)

    combined = theme + special_kept
    combined.sort(key=lambda s: s.score, reverse=True)
    return combined


def _is_low_confidence(folders: list[FolderSuggestion]) -> bool:
    themes = [s for s in folders if embed_index.is_theme_folder(s.folder)]
    if not themes:
        return True
    top = themes[0].score
    second = themes[1].score if len(themes) > 1 else 0.0
    gap = top - second
    if top >= LOW_CONFIDENCE_TOP and gap >= LOW_CONFIDENCE_GAP:
        return False
    if top >= 0.45 and gap >= 0.12:
        return False
    if top < LOW_CONFIDENCE_TOP:
        return True
    if gap < LOW_CONFIDENCE_GAP:
        return True
    return False


def _image_data_url(path: str | Path) -> str:
    data = Path(path).read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    suffix = Path(path).suffix.lower().lstrip(".") or "png"
    mime = "image/png" if suffix == "png" else f"image/{suffix}"
    return f"data:{mime};base64,{b64}"


def suggest_config_from_env(*, llm_refine: bool = False) -> SuggestConfig:
    """Build SuggestConfig from SIM-542 env defaults (flag/key/model)."""
    return SuggestConfig(
        llm_refine=bool(llm_refine),
        llm_api_key=config.LLM_API_KEY,
        llm_model=config.LLM_MODEL,
        llm_base_url=config.LLM_BASE_URL,
    )


def refine_with_llm(
    image_path: str | Path,
    candidates: list[FolderSuggestion],
    all_theme_folders: list[str],
    cfg: SuggestConfig,
) -> list[FolderSuggestion] | None:
    """Optional vision LLM refine — off unless llm_refine + key (SIM-542)."""
    api_key = (
        cfg.llm_api_key
        or config.LLM_API_KEY
        or os.environ.get("OPENAI_API_KEY", "")
    )
    if not api_key or not cfg.llm_refine:
        return None

    candidate_names = [c.folder for c in candidates[:12]]
    theme_sample = candidate_names + [
        n for n in all_theme_folders if n not in candidate_names
    ][:40]

    prompt = (
        "You classify baseball/sports logos into existing folder tags.\n"
        "Pick up to 3 folders from this list that best fit the logo.\n"
        'Return JSON only: {"folders":[{"folder":"name","score":0.0-1.0,"reason":"..."}]}\n'
        f"Allowed folders:\n{json.dumps(theme_sample)}\n"
    )
    body = {
        "model": cfg.llm_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": _image_data_url(image_path)},
                    },
                ],
            }
        ],
        "max_tokens": 300,
        "temperature": 0.1,
    }
    req = urllib.request.Request(
        f"{cfg.llm_base_url.rstrip('/')}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        content = payload["choices"][0]["message"]["content"]
        content = content.strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)
        parsed = json.loads(content)
        allowed = set(theme_sample)
        out: list[FolderSuggestion] = []
        for item in parsed.get("folders", []):
            name = str(item.get("folder", "")).strip()
            if name not in allowed:
                continue
            score = float(item.get("score", 0.7))
            out.append(
                FolderSuggestion(
                    folder=name,
                    score=max(0.0, min(1.0, score)),
                    reason=str(item.get("reason", "llm")),
                    precheck=score >= cfg.precheck_threshold,
                )
            )
        return out or None
    except (
        urllib.error.URLError,
        urllib.error.HTTPError,
        KeyError,
        ValueError,
        json.JSONDecodeError,
        OSError,
    ):
        return None


def _resolve_category(
    category_index: dict[str, list[dict[str, str]]],
    *,
    family: str | None,
    name: str,
) -> dict[str, str] | None:
    matches = category_index.get(name.strip().lower()) or []
    if family:
        matches = [m for m in matches if m["family"] == family]
    return matches[0] if matches else None


def map_folders_to_categories(
    folders: list[FolderSuggestion],
    category_index: dict[str, list[dict[str, str]]],
) -> tuple[list[str], list[str]]:
    """Map suggested folder tags to existing category IDs (no inventing)."""
    ids: list[str] = []
    notes: list[str] = []
    for suggestion in folders:
        folder = suggestion.folder
        tag_key = folder.lower()
        hit = None
        if _LETTER_TAG.match(folder):
            hit = _resolve_category(category_index, family="letter", name=folder.upper())
            if not hit:
                hit = _resolve_category(
                    category_index, family="letter", name="Single letter"
                )
        else:
            hit = _resolve_category(category_index, family=None, name=folder)
            if not hit:
                cleaned = re.sub(r"^!+", "", folder).strip()
                if cleaned:
                    hit = _resolve_category(category_index, family=None, name=cleaned)
            if not hit and tag_key in _FOLDER_CATEGORY_HINTS:
                family, cat_name = _FOLDER_CATEGORY_HINTS[tag_key]
                hit = _resolve_category(category_index, family=family, name=cat_name)

        if hit and hit["category_id"] not in ids:
            ids.append(hit["category_id"])
            notes.append(
                f"assist {suggestion.reason} '{folder}' "
                f"({suggestion.score:.2f}) → {hit['family']}/{hit['name']}"
            )
    return ids, notes


def assist_for_image(
    image_path: str | Path,
    *,
    tags_root: str | Path | None = None,
    category_index: dict[str, list[dict[str, str]]] | None = None,
    index: embed_index.FolderEmbedIndex | None = None,
    config_assist: SuggestConfig | None = None,
) -> AssistResult:
    """Run visual + OCR assist for one logo. Never raises for missing deps."""
    cfg = config_assist or SuggestConfig()
    path = Path(image_path)
    root = Path(tags_root) if tags_root is not None else Path(config.NEW_LIBRARY_ROOT)
    result = AssistResult()
    cat_index = category_index or {}

    visual: list[tuple[str, float]] = []
    embed = index
    if embed is None:
        embed = embed_index.EmbedIndex(tags_root=root)
    try:
        if not embed.prototypes:
            embed.load()
        if embed.prototypes:
            visual = embed.rank(path, top_k=cfg.top_k)
            result.backend = embed.backend or "visual"
        else:
            result.degraded.append("no_embed_index")
    except Exception:
        result.degraded.append("embed_rank_failed")

    ocr_text, ocr_degraded = try_ocr(path)
    result.ocr_text = ocr_text
    result.degraded.extend(ocr_degraded)

    specials = special_suggestions(root, ocr_text) if ocr_text else []
    folders = _merge_suggestions(
        visual,
        specials,
        threshold=cfg.precheck_threshold,
        top_k=cfg.top_k,
    )
    low = _is_low_confidence(folders)
    llm_used = False

    if low and cfg.llm_refine:
        theme_names_str: list[str] = []
        if root.is_dir():
            try:
                theme_names_str = [
                    p.name
                    for p in sorted(root.iterdir(), key=lambda x: x.name.lower())
                    if p.is_dir() and embed_index.is_theme_folder(p.name)
                ]
            except OSError:
                theme_names_str = []
        refined = refine_with_llm(path, folders, theme_names_str, cfg)
        if refined:
            special_keep = [
                s
                for s in folders
                if embed_index.is_letter_folder(s.folder)
                or embed_index.is_text_special_folder(s.folder)
            ]
            folders = _merge_suggestions(
                [(s.folder, s.score) for s in refined],
                special_keep,
                threshold=cfg.precheck_threshold,
                top_k=cfg.top_k,
            )
            llm_used = True
            low = _is_low_confidence(folders)
        else:
            result.degraded.append("llm_refine_skipped_or_failed")

    suggested_name = suggest_filename(path, ocr_text, folders)
    cat_ids, cat_notes = map_folders_to_categories(folders, cat_index)

    if not result.backend or result.backend == "none":
        if ocr_text:
            result.backend = "ocr"
        elif folders:
            result.backend = "heuristic"

    result.suggested_name = suggested_name
    result.folders = folders
    result.category_ids = cat_ids
    result.category_notes = cat_notes
    result.low_confidence = low
    result.llm_used = llm_used
    return result


def capability_status() -> dict[str, Any]:
    folder_caps = embed_index.capability_status()
    ocr_ok = False
    try:
        import pytesseract  # noqa: F401
        from PIL import Image  # noqa: F401

        ocr_ok = True
    except ImportError:
        ocr_ok = False
    from backend.logo_management import suggestion_store

    llm = suggestion_store.llm_refine_settings()
    return {
        **folder_caps,
        "ocr": ocr_ok,
        **llm,
    }
