"""
FILE GUIDE — logo_management/naming_rules.py
============================================
SIM-396 / SIM-354 §9: configurable Naming Rules + live filename preview.

Defaults mirror docs/logos.md (underscores, lowercase hex, location+nickname
tokens, variant suffixes). Rules are versioned JSON in the metadata DB under
`.logo_management/`. Preview never writes the filesystem — collision helpers
only report competing indexed assets.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from backend.logo_management import config, db

META_KEY = "naming_rules"
RULES_VERSION = 1

# docs/logos.md variant table + common aliases (_wm, _tb, _secondary).
DEFAULT_VARIANT_MAP: dict[str, str] = {
    "small": "small",
    "insig": "insig",
    "wordmark": "wordmark",
    "wm": "wordmark",
    "alt": "alt",
    "secondary": "alt",
    "throwback": "throwback",
    "tb": "throwback",
    "home": "home",
    "away": "away",
}

# Ordered longest-first so wordmark_away matches before away.
_VARIANT_TOKENS = (
    "wordmark_away",
    "wordmark_home",
    "wm_away",
    "wm_home",
    "throwback_away",
    "throwback_home",
    "tb_away",
    "tb_home",
    "alt_away",
    "alt_home",
    "small_away",
    "small_home",
    "insig_away",
    "insig_home",
    "wordmark",
    "wm",
    "throwback",
    "tb",
    "secondary",
    "alt",
    "small",
    "insig",
    "home",
    "away",
)

HEX_TOKEN = re.compile(r"^[0-9A-Fa-f]{6}$")
_COPY_CLEANERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\.svg$", re.IGNORECASE), ""),
    (re.compile(r"\s*-\s*Copy(\s*\(\d+\))?$", re.IGNORECASE), ""),
    (re.compile(r"^Copy\s+of\s+", re.IGNORECASE), ""),
    (re.compile(r"\s*\(\d+\)$"), ""),
    (re.compile(r"_copy(\d*)$", re.IGNORECASE), ""),
    (re.compile(r"[\u2018\u2019\u201c\u201d]"), ""),
)
_ERA_TAIL = re.compile(r"_(19|20)\d{2}(_(19|20)\d{2}|_pres)?$", re.IGNORECASE)
_PUNCT = re.compile(r"[^\w\s\-]", re.UNICODE)
_SEP_RUN = re.compile(r"[\s\-]+")
_USCORE_RUN = re.compile(r"_{2,}")


def default_rules() -> dict[str, Any]:
    """Structured defaults aligned to docs/logos.md (SIM-354 §9)."""
    return {
        "version": RULES_VERSION,
        # Case for name tokens (hex always lowercased when include_color_tokens).
        "case_policy": "lowercase",  # lowercase | preserve | title
        "separator": "_",  # logos.md: underscores instead of spaces
        # Token order when optional identity fields are supplied for preview.
        "token_order": ["location", "nickname", "abbrev"],
        "strip_copy_markers": True,
        "strip_era_markers": True,
        "include_color_tokens": True,
        "lowercase_hex": True,
        "normalize_variant_aliases": True,  # wm→wordmark, tb→throwback, secondary→alt
        "preserve_extension": True,
        # Hard rule: never invent city/nick/abbrev solely to clean a name.
        "invent_identity": False,
        "variant_map": dict(DEFAULT_VARIANT_MAP),
        "help": (
            "Compatible with docs/logos.md: "
            "<location>_<nickname>[_<hex>…] for main; "
            "variants use _small, _insig, _wordmark/_wm, _alt, _throwback/_tb, "
            "_home/_away. Preview only — no disk renames."
        ),
    }


def _normalize_rules(raw: dict[str, Any] | None) -> dict[str, Any]:
    rules = default_rules()
    if not raw:
        return rules
    for key, value in raw.items():
        if key == "help":
            continue
        if key == "variant_map" and isinstance(value, dict):
            merged = dict(DEFAULT_VARIANT_MAP)
            merged.update({str(k).lower(): str(v).lower().lstrip("_") for k, v in value.items()})
            rules["variant_map"] = merged
        elif key in rules:
            rules[key] = value
    rules["version"] = RULES_VERSION
    rules["invent_identity"] = False  # never allow inventing identity
    sep = str(rules.get("separator") or "_")
    rules["separator"] = "_" if sep.strip() in ("", " ", "-") else sep
    case = str(rules.get("case_policy") or "lowercase").lower()
    if case not in {"lowercase", "preserve", "title"}:
        case = "lowercase"
    rules["case_policy"] = case
    return rules


def load_rules(db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        raw = db.get_meta(conn, META_KEY)
        if not raw:
            return default_rules()
        try:
            return _normalize_rules(json.loads(raw))
        except json.JSONDecodeError:
            return default_rules()
    finally:
        conn.close()


def save_rules(rules: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    normalized = _normalize_rules(rules)
    # Persist without the static help string to keep meta lean; re-attach on load.
    to_store = {k: v for k, v in normalized.items() if k != "help"}
    conn = db.connect(db_path)
    try:
        db.set_meta(conn, META_KEY, json.dumps(to_store, sort_keys=True))
        conn.commit()
    finally:
        conn.close()
    return load_rules(db_path)


def reset_rules(db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        conn.execute("DELETE FROM meta WHERE key = ?", (META_KEY,))
        conn.commit()
    finally:
        conn.close()
    return default_rules()


def _split_ext(filename: str) -> tuple[str, str]:
    path = Path(filename)
    suffix = path.suffix.lower() if path.suffix else ""
    stem = path.name[: -len(suffix)] if suffix else path.name
    return stem, suffix


def _split_variant(stem: str) -> tuple[str, str | None]:
    lower = stem.lower()
    for token in _VARIANT_TOKENS:
        suffix = f"_{token}"
        if lower.endswith(suffix):
            return stem[: -len(suffix)], token
    return stem, None


def _trailing_hexes(stem: str) -> list[str]:
    tokens = stem.split("_") if stem else []
    found: list[str] = []
    for token in reversed(tokens):
        if HEX_TOKEN.match(token):
            found.append(token)
        else:
            break
    return list(reversed(found))


def _strip_copy_markers(stem: str) -> str:
    working = stem
    for pattern, replacement in _COPY_CLEANERS:
        working = pattern.sub(replacement, working)
    return working.strip("_ ")


def _apply_separators(text: str, separator: str) -> str:
    working = text.replace("&", "and")
    working = _PUNCT.sub("", working)
    working = _SEP_RUN.sub(separator, working)
    if separator == "_":
        working = _USCORE_RUN.sub("_", working)
    return working.strip(separator + " ")


def _apply_case(token: str, case_policy: str) -> str:
    if case_policy == "lowercase":
        return token.lower()
    if case_policy == "title":
        return "_".join(part.capitalize() for part in token.split("_") if part)
    return token


def _normalize_variant(variant: str | None, rules: dict[str, Any]) -> str | None:
    if not variant:
        return None
    parts = [p for p in variant.lower().lstrip("_").split("_") if p]
    if not parts:
        return None
    mapping: dict[str, str] = rules.get("variant_map") or DEFAULT_VARIANT_MAP
    if rules.get("normalize_variant_aliases", True):
        parts = [mapping.get(p, p) for p in parts]
    # Drop accidental duplicates (wordmark_wordmark).
    deduped: list[str] = []
    for part in parts:
        if not deduped or deduped[-1] != part:
            deduped.append(part)
    return "_".join(deduped) if deduped else None


def _identity_from_tokens(
    tokens: dict[str, str] | None,
    token_order: list[str],
    separator: str,
    case_policy: str,
) -> list[str]:
    """Build identity pieces from optional preview tokens only — never invent."""
    if not tokens:
        return []
    pieces: list[str] = []
    for key in token_order:
        raw = (tokens.get(key) or "").strip()
        if not raw:
            continue
        cleaned = _apply_separators(raw, separator)
        if not cleaned:
            continue
        pieces.append(_apply_case(cleaned, case_policy))
    return pieces


def build_proposed_filename(
    *,
    filename: str,
    rules: dict[str, Any] | None = None,
    tokens: dict[str, str] | None = None,
    colors: list[str] | None = None,
    variant: str | None = None,
) -> dict[str, Any]:
    """
    Propose a docs/logos.md-compatible filename without writing disk.

    If optional identity tokens are incomplete, keep existing name tokens from
    the current filename rather than inventing city/nickname/abbrev.
    """
    rules = _normalize_rules(rules or default_rules())
    warnings: list[str] = []
    stem, extension = _split_ext(filename or "")
    original_stem = stem

    if rules.get("strip_copy_markers", True):
        stem = _strip_copy_markers(stem)

    stem = _apply_separators(stem, rules["separator"])

    base, detected_variant = _split_variant(stem)
    hexes = _trailing_hexes(base)
    if hexes:
        base = rules["separator"].join(base.split(rules["separator"])[: -len(hexes)])

    if rules.get("strip_era_markers", True):
        previous = None
        while previous != base:
            previous = base
            base = _ERA_TAIL.sub("", base)
        base = base.strip("_")

    # Existing identity tokens from the filename (never invent replacements).
    existing_parts = [p for p in base.split(rules["separator"]) if p]
    existing_parts = [_apply_case(p, rules["case_policy"]) for p in existing_parts]

    supplied = _identity_from_tokens(
        tokens,
        list(rules.get("token_order") or ["location", "nickname", "abbrev"]),
        rules["separator"],
        rules["case_policy"],
    )

    if supplied and len(supplied) >= 2:
        identity_parts = supplied
    elif supplied and len(existing_parts) >= 2:
        # Incomplete optional identity: never invent the missing half — keep file tokens.
        warnings.append(
            "Incomplete identity tokens; using existing filename tokens "
            "(rules never invent location/nickname)."
        )
        identity_parts = existing_parts
    elif supplied:
        # Prefer existing stem tokens over a partial optional identity.
        identity_parts = existing_parts if existing_parts else supplied
        warnings.append(
            "Filename lacks location and nickname tokens; rules will not invent them."
        )
    else:
        identity_parts = existing_parts
        if len(identity_parts) < 2:
            warnings.append(
                "Filename lacks location and nickname tokens; rules will not invent them."
            )

    # Variant: explicit override > detected from filename.
    chosen_variant = _normalize_variant(variant if variant is not None else detected_variant, rules)

    # Colors: explicit > existing hexes; only on main (no variant) when enabled.
    color_list: list[str] = []
    if rules.get("include_color_tokens", True) and not chosen_variant:
        source_colors = colors if colors is not None else hexes
        for color in source_colors or []:
            cleaned = re.sub(r"[^0-9A-Fa-f]", "", str(color))
            if len(cleaned) != 6:
                continue
            if rules.get("lowercase_hex", True):
                cleaned = cleaned.lower()
            if cleaned not in color_list:
                color_list.append(cleaned)
        color_list = color_list[:4]  # docs/logos.md: at most four unique colours

    parts = [*identity_parts, *color_list]
    if chosen_variant:
        parts.append(chosen_variant)

    proposed_stem = rules["separator"].join(p for p in parts if p)
    if not proposed_stem:
        proposed_stem = _apply_case(
            _apply_separators(original_stem or "untitled", rules["separator"]),
            rules["case_policy"],
        )
        warnings.append("Could not derive tokens; normalized stem only.")

    if rules.get("preserve_extension", True):
        proposed = f"{proposed_stem}{extension}" if extension else proposed_stem
    else:
        proposed = proposed_stem

    return {
        "original_filename": filename,
        "proposed_filename": proposed,
        "proposed_stem": proposed_stem,
        "extension": extension,
        "identity_tokens": identity_parts,
        "colors": color_list,
        "variant": chosen_variant,
        "warnings": warnings,
        "changed": proposed.lower() != (filename or "").lower(),
    }


def find_filename_collisions(
    proposed_filename: str,
    *,
    exclude_asset_id: str | None = None,
    db_path: Path | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Return indexed assets that already use this filename (collision awareness)."""
    name = Path(proposed_filename).name
    if not name:
        return []
    conn = db.connect(db_path)
    try:
        clauses = ["LOWER(current_filename) = LOWER(?)"]
        params: list[Any] = [name]
        if exclude_asset_id:
            clauses.append("asset_id != ?")
            params.append(exclude_asset_id)
        rows = conn.execute(
            f"""
            SELECT asset_id, repository, current_path, current_filename, status, folder_tag
            FROM assets
            WHERE {' AND '.join(clauses)}
            ORDER BY current_path COLLATE NOCASE
            LIMIT ?
            """,
            [*params, max(1, min(limit, 50))],
        ).fetchall()
        return [
            {
                "asset_id": row["asset_id"],
                "repository": row["repository"],
                "path": row["current_path"],
                "filename": row["current_filename"],
                "status": row["status"],
                "folder_tag": row["folder_tag"],
            }
            for row in rows
        ]
    finally:
        conn.close()


def preview_filename(
    *,
    filename: str | None = None,
    asset_id: str | None = None,
    tokens: dict[str, str] | None = None,
    colors: list[str] | None = None,
    variant: str | None = None,
    rules: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Live preview for Naming Rules UI / proposal siblings.

    Never renames or writes files. Uses persisted rules unless `rules` override
    is passed (unsaved editor draft).
    """
    active_rules = _normalize_rules(rules) if rules is not None else load_rules(db_path)
    source_filename = filename or ""
    exclude_id = asset_id
    asset = None

    if asset_id:
        conn = db.connect(db_path)
        try:
            row = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
            if row:
                asset = {
                    "asset_id": row["asset_id"],
                    "filename": row["current_filename"],
                    "path": row["current_path"],
                    "status": row["status"],
                    "repository": row["repository"],
                }
                if not source_filename:
                    source_filename = row["current_filename"]
        finally:
            conn.close()

    if not source_filename:
        return {
            "ok": False,
            "error": "Provide filename or asset_id for preview.",
            "rules_version": active_rules.get("version"),
        }

    proposal = build_proposed_filename(
        filename=source_filename,
        rules=active_rules,
        tokens=tokens,
        colors=colors,
        variant=variant,
    )
    collisions = find_filename_collisions(
        proposal["proposed_filename"],
        exclude_asset_id=exclude_id,
        db_path=db_path,
    )
    return {
        "ok": True,
        "asset": asset,
        "rules_version": active_rules.get("version"),
        "preview": proposal,
        "collisions": collisions,
        "collision": bool(collisions),
        "writes_disk": False,
    }


def rules_public_view(rules: dict[str, Any] | None = None) -> dict[str, Any]:
    """API payload including defaults marker for the editor."""
    current = _normalize_rules(rules) if rules is not None else load_rules()
    defaults = default_rules()
    comparable = {k: v for k, v in current.items() if k != "help"}
    default_cmp = {k: v for k, v in defaults.items() if k != "help"}
    return {
        "rules": current,
        "defaults": defaults,
        "is_default": comparable == default_cmp,
        "variant_options": sorted(
            {v for v in (current.get("variant_map") or DEFAULT_VARIANT_MAP).values()}
        ),
    }
