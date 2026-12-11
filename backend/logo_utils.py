"""
FILE GUIDE — logo file matching and colors
==========================================
What this file does:
    Finds PNG logo files on disk for leagues, teams, nations, and tournaments.
    Matches entity names to filenames, extracts brand colors from filenames, and
    returns URLs for the frontend.

Who calls it:
    seed.py, serializers.py, national_branding.py, and creation.py when assigning logos.

Key concepts:
    - Variants: main, small, insig (insignia), wordmark, alt, throwback.
    - Venue tags: home / away may suffix a type (wordmark_away) or stand alone.
    - Token matching: compares normalized name tokens to filename stems.
    - Fallback colors: deterministic hash colors when no hex is in the filename.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from backend.config import get_settings

# Display preference when a specific variant is requested.
BASE_VARIANTS = ("main", "small", "insig", "wordmark", "alt", "throwback")
VENUE_TAGS = ("home", "away")
VENUE_TOKEN_ALIASES = {"home": "home", "away": "away"}
VARIANT_TOKEN_ALIASES = {
    "throwback": "throwback",
    "tb": "throwback",
    "alt": "alt",
    "secondary": "alt",
    "wordmark": "wordmark",
    "wm": "wordmark",
    "insig": "insig",
    "small": "small",
}
# Compact UI never falls back to alt/throwback/home/away — those are extra looks,
# not substitutes for the current mark.
COMPACT_VARIANTS = ("main", "small", "insig", "wordmark")
LOGO_VARIANTS = (
    *BASE_VARIANTS,
    *VENUE_TAGS,
    *(f"{base}_{venue}" for base in BASE_VARIANTS if base != "main" for venue in VENUE_TAGS),
)


def _preference_map() -> dict[str, tuple[str, ...]]:
    compact = COMPACT_VARIANTS
    prefs: dict[str, tuple[str, ...]] = {
        "main": compact,
        "small": ("small", "insig", "main", "wordmark"),
        "insig": ("insig", "small", "main", "wordmark"),
        "wordmark": ("wordmark", "main", "small", "insig"),
        "alt": ("alt", "main", "small", "insig", "wordmark"),
        "throwback": ("throwback", "main", "small", "insig", "wordmark"),
        "home": ("home", "main", "small", "insig", "wordmark"),
        "away": ("away", "main", "small", "insig", "wordmark"),
    }
    for base in BASE_VARIANTS:
        if base == "main":
            continue
        for venue in VENUE_TAGS:
            key = f"{base}_{venue}"
            prefs[key] = (key, base, "main", "small", "insig", "wordmark")
    return prefs


VARIANT_PREFERENCE = _preference_map()
HEX_PAIR = re.compile(r"^[0-9A-Fa-f]{6}$")
ABBR_MATCH_FOLDERS = frozenset({"leagues", "tournaments", "nations"})
NAME_STOPWORDS = frozenset({"the", "of", "and"})
SAINT_PREFIX = re.compile(r"^st\.?$", re.I)
LOGO_ABBR_TOKEN_ALIASES: dict[str, frozenset[str]] = {
    "ald": frozenset({"ald", "alnd"}),
    "nzl": frozenset({"nzl", "nz"}),
    "tal": frozenset({"tal", "asia"}),
    "asia": frozenset({"tal", "asia"}),
    "cta": frozenset({"cta", "car"}),
    "car": frozenset({"cta", "car"}),
    "cod": frozenset({"cod", "cgo"}),
    "cgo": frozenset({"cod", "cgo"}),
    "sth": frozenset({"sth", "sthl"}),
    "sthl": frozenset({"sth", "sthl"}),
    "lca": frozenset({"lca", "slu"}),
    "slu": frozenset({"lca", "slu"}),
    # Nation ISO VIR vs logo files that use USVI
    "vir": frozenset({"vir", "usvi"}),
    "usvi": frozenset({"vir", "usvi"}),
}
LOGO_NAME_TOKEN_ALIASES: dict[str, frozenset[str]] = {
    "saint": frozenset({"saint", "st", "ste"}),
    "st": frozenset({"saint", "st", "ste"}),
    "african": frozenset({"african", "africa"}),
    "africa": frozenset({"african", "africa"}),
}


@lru_cache(maxsize=8192)
def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return "".join(char.lower() for char in stripped if char.isalnum())


def derive_fallback_colors(key: str) -> tuple[str, str]:
    """Generate deterministic primary/secondary hex colors from a string key."""
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    primary = f"#{digest[:6]}".upper()
    secondary = f"#{digest[6:12]}".upper()
    return primary, secondary


def _is_variant_or_venue_token(token: str) -> bool:
    return token in VARIANT_TOKEN_ALIASES or token in VENUE_TOKEN_ALIASES


def _detect_venue(stem: str) -> str | None:
    tokens = [_normalize(part) for part in stem.replace("-", "_").split("_") if part.strip()]
    if "away" in tokens:
        return "away"
    if "home" in tokens:
        return "home"
    return None


def _detect_base_variant(stem: str) -> str | None:
    lowered = stem.lower()
    tokens = [_normalize(part) for part in stem.replace("-", "_").split("_") if part.strip()]
    if "throwback" in tokens or "tb" in tokens:
        return "throwback"
    if "alt" in tokens or "secondary" in tokens:
        return "alt"
    if "wm" in tokens or "wordmark" in tokens:
        return "wordmark"
    if "insig" in tokens:
        return "insig"
    if "small" in tokens:
        return "small"
    if "throwback" in lowered:
        return "throwback"
    if "wordmark" in lowered:
        return "wordmark"
    return None


def _detect_variant(stem: str) -> str | None:
    """Return a logo_paths key: wordmark, home, wordmark_away, etc."""
    base = _detect_base_variant(stem)
    venue = _detect_venue(stem)
    if base and venue:
        return f"{base}_{venue}"
    return venue or base


def _is_main_logo(stem: str) -> bool:
    if _detect_variant(stem) is not None:
        return False
    parts = stem.split("_")
    hex_parts = [part.strip() for part in parts if HEX_PAIR.match(part.strip())]
    return len(hex_parts) >= 2


def logo_palette(filename: str, limit: int = 4) -> list[str]:
    """Hex colours from a logo filename, first to last, unique, capped at `limit`.

    Order is importance: slot 0 is primary, 1 secondary, 2 tertiary, 3 quaternary.
    Repeats are skipped so a dump like `..._419C22_000000_FECE2E_419C22` still
    yields four distinct brand colours instead of collapsing primary==secondary.
    """
    stem = Path(filename).stem
    seen: set[str] = set()
    palette: list[str] = []
    for part in stem.split("_"):
        token = part.strip()
        if not HEX_PAIR.match(token):
            continue
        hex_value = f"#{token.upper()}"
        if hex_value in seen:
            continue
        seen.add(hex_value)
        palette.append(hex_value)
        if len(palette) >= limit:
            break
    return palette


def parse_logo_filename(filename: str) -> tuple[str | None, str | None]:
    """Extract #RRGGBB primary and secondary from the first two unique hex groups."""
    palette = logo_palette(filename, limit=2)
    if len(palette) >= 2:
        return palette[0], palette[1]
    return None, None


def _name_variants(name: str) -> list[str]:
    normalized = _normalize(name)
    if normalized.startswith("the") and len(normalized) > 3:
        return [normalized, normalized[3:]]
    return [normalized]


# Cached because every logo lookup re-tokenizes every filename in the folder;
# without the cache a 300-file folder costs ~75ms per entity.
@lru_cache(maxsize=8192)
def _stem_tokens(stem: str) -> list[str]:
    return [_normalize(part) for part in stem.replace("-", "_").split("_") if part.strip()]


def _league_abbr_matches(stem: str, abbr: str) -> bool:
    token = _normalize(abbr)
    if not token:
        return False
    stem_tokens = _stem_tokens(stem)
    allowed = LOGO_ABBR_TOKEN_ALIASES.get(token, frozenset({token}))
    return any(alias in stem_tokens for alias in allowed)


def _nick_matches(normalized_stem: str, nick_name: str) -> bool:
    nick_norm = _normalize(nick_name)
    if not nick_norm:
        return True
    if nick_norm in normalized_stem:
        return True
    for length in range(len(nick_norm), max(3, len(nick_norm) - 3), -1):
        if nick_norm[:length] in normalized_stem:
            return True
    return False


def _token_in_stem(token: str, stem_tokens: list[str]) -> bool:
    aliases = LOGO_NAME_TOKEN_ALIASES.get(token, frozenset({token}))
    return any(alias in stem_tokens for alias in aliases)


def _allowed_stem_tokens(name: str, abbr: str | None = None) -> set[str]:
    allowed = set(_name_tokens(name))
    for variant in _name_variants(name):
        if variant:
            allowed.add(variant)
    if abbr:
        allowed |= LOGO_ABBR_TOKEN_ALIASES.get(_normalize(abbr), frozenset({_normalize(abbr)}))
    expanded: set[str] = set()
    for token in allowed:
        expanded |= LOGO_NAME_TOKEN_ALIASES.get(token, frozenset({token}))
    return expanded


def _has_extra_stem_tokens(name: str, stem: str, abbr: str | None = None) -> bool:
    """True when the stem includes name-like tokens not accounted for by the entity."""
    allowed = _allowed_stem_tokens(name, abbr)
    for token in _stem_tokens(stem):
        if HEX_PAIR.match(token):
            continue
        if _is_variant_or_venue_token(token):
            continue
        if token in allowed:
            continue
        if _token_in_stem(token, list(allowed)):
            continue
        if any(_token_in_stem(allowed_token, [token]) for allowed_token in allowed):
            continue
        return True
    return False


def _name_tokens(name: str) -> list[str]:
    parts = re.split(r"[\s&\-]+", name)
    tokens: list[str] = []
    for part in parts:
        stripped = part.strip()
        if not stripped:
            continue
        if SAINT_PREFIX.match(stripped):
            tokens.append("saint")
            continue
        norm = _normalize(stripped)
        if not norm:
            continue
        if norm in NAME_STOPWORDS:
            continue
        # Keep uppercase abbreviations (DR, FC) and short place particles (La, El, De).
        # Dropping title-case "La"/"El" left only "paz"/"paso" and then rejected
        # stems that still contained the particle as an "extra" token.
        if len(norm) <= 2:
            if stripped.isupper() or (len(norm) == 2 and norm.isalpha()):
                tokens.append(norm)
            continue
        tokens.append(norm)
    return tokens


def _entity_name_matches_stem(name: str, stem: str, abbr: str | None = None) -> bool:
    """Match entity names on underscore-separated logo tokens, not loose substrings."""
    stem_tokens = _stem_tokens(stem)
    if not stem_tokens:
        return False

    for variant in _name_variants(name):
        if variant and variant in stem_tokens:
            return True

    name_tokens = _name_tokens(name)
    if not name_tokens:
        return False
    if not all(_token_in_stem(token, stem_tokens) for token in name_tokens):
        return False
    if len(name_tokens) == 1 and _has_extra_stem_tokens(name, stem, abbr):
        return False
    return True


def _matches_entity_tokens(stem: str, name: str, abbr: str | None = None) -> bool:
    stem_tokens = _stem_tokens(stem)
    tokens = _name_tokens(name)
    if not tokens:
        return False
    if not all(_token_in_stem(token, stem_tokens) for token in tokens):
        return False
    if len(tokens) == 1 and _has_extra_stem_tokens(name, stem, abbr):
        return False
    return True


def _logo_match_nick(folder: str, nick_name: str | None) -> str | None:
    return nick_name


def _matches_entity(
    stem: str,
    name: str,
    nick_name: str | None = None,
    *,
    is_league: bool = False,
) -> bool:
    abbr = nick_name if is_league else None
    name_hits = _entity_name_matches_stem(name, stem, abbr)

    if is_league:
        if nick_name and _league_abbr_matches(stem, nick_name):
            return True
        return name_hits

    if not name_hits:
        return False
    if nick_name:
        normalized_stem = _normalize(stem)
        return _nick_matches(normalized_stem, nick_name)
    return True


def _logo_url(folder: str, path: Path) -> str:
    return f"/static/logos/{folder}/{path.name}"


def _resolve_colors(path: Path, fallback_key: str) -> tuple[str, str]:
    primary, secondary = parse_logo_filename(path.name)
    if primary and secondary:
        return primary, secondary
    return derive_fallback_colors(fallback_key)


def _match_score(stem: str, name: str, nick_name: str | None, *, is_league: bool) -> int:
    score = 0
    stem_tokens = _stem_tokens(stem)
    normalized_stem = _normalize(stem)
    for variant in _name_variants(name):
        if variant and variant in stem_tokens:
            score += len(variant) * 2
    name_tokens = _name_tokens(name)
    if name_tokens and all(_token_in_stem(token, stem_tokens) for token in name_tokens):
        score += sum(len(token) for token in name_tokens)
    if is_league and nick_name and _league_abbr_matches(stem, nick_name):
        score += 100
    elif nick_name and _nick_matches(normalized_stem, nick_name):
        score += 50
    return score


def _classify_variant(stem: str) -> str:
    variant = _detect_variant(stem)
    if variant is not None:
        return variant
    if _is_main_logo(stem):
        return "main"
    return "main"


# Directory listings are cached for speed, but folders can change while the
# server is running (drop a PNG → expect the next API read to pick it up).
# Fingerprint = (mtime_ns, png_count); when it changes we invalidate listings
# and clear resolve_logo_variants so cached misses do not stick.
_logo_dir_fingerprints: dict[str, tuple[int, int]] = {}
_logo_dir_listings: dict[str, tuple[Path, ...]] = {}


def _logo_dir_key(base_dir: Path) -> str:
    try:
        return str(base_dir.resolve())
    except OSError:
        return str(base_dir)


def _logo_dir_fingerprint(base_dir: Path) -> tuple[int, int]:
    """Cheap change signal for a logo folder: mtime + PNG count."""
    try:
        if not base_dir.exists():
            return (0, 0)
        st = base_dir.stat()
        mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))
        png_count = sum(1 for entry in base_dir.iterdir() if entry.suffix.lower() == ".png")
        return (int(mtime_ns), png_count)
    except OSError:
        return (0, 0)


def clear_logo_caches() -> None:
    """Drop directory listings and variant resolution caches."""
    _logo_dir_fingerprints.clear()
    _logo_dir_listings.clear()
    _resolve_logo_variants_cached.cache_clear()


def _logo_dir_listing(base_dir: Path) -> tuple[Path, ...]:
    """Return cached PNG paths for a folder, refreshing when mtime/count changes."""
    key = _logo_dir_key(base_dir)
    fingerprint = _logo_dir_fingerprint(base_dir)
    previous = _logo_dir_fingerprints.get(key)
    if previous == fingerprint:
        return _logo_dir_listings.get(key, ())

    _logo_dir_fingerprints[key] = fingerprint
    if previous is not None:
        # Folder changed on disk — drop variant results that may have been misses.
        _resolve_logo_variants_cached.cache_clear()

    if not base_dir.exists():
        listing: tuple[Path, ...] = ()
    else:
        listing = tuple(sorted(base_dir.glob("*.png")))
    _logo_dir_listings[key] = listing
    return listing


def _clean_logo_label(value: str | None) -> str | None:
    """Trim entity labels so trailing/leading whitespace cannot cause false misses."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _collect_logo_candidates(
    base_dir: Path,
    name: str,
    nick_name: str | None = None,
    *,
    is_league: bool = False,
    allow_token_match: bool = False,
) -> list[tuple[str, int, Path]]:
    listing = _logo_dir_listing(base_dir)
    if not listing:
        return []

    candidates: list[tuple[str, int, Path]] = []
    seen_paths: set[Path] = set()

    for path in listing:
        # Filenames like `team_000000_FFFFFF .png` (space before .png) still match.
        stem = path.stem.strip()
        if not _matches_entity(stem, name, nick_name, is_league=is_league):
            continue

        variant = _classify_variant(stem)
        score = _match_score(stem, name, nick_name, is_league=is_league)
        candidates.append((variant, -score, path))
        seen_paths.add(path)

    if allow_token_match:
        for path in listing:
            if path in seen_paths:
                continue
            stem = path.stem.strip()
            if not _matches_entity_tokens(stem, name, nick_name if is_league else None):
                continue
            variant = _classify_variant(stem)
            score = _match_score(stem, name, None, is_league=False) + 10
            candidates.append((variant, -score, path))

    return candidates


@lru_cache(maxsize=512)
def _resolve_logo_variants_cached(
    folder: str,
    name: str,
    nick_name: str | None = None,
) -> dict[str, str]:
    """Cached variant map; call via resolve_logo_variants so folder mtime is checked first."""
    settings = get_settings()
    base_dir = settings.static_dir / "logos" / folder
    use_abbr_matching = folder in ABBR_MATCH_FOLDERS
    match_nick = _logo_match_nick(folder, nick_name)
    candidates = _collect_logo_candidates(
        base_dir,
        name,
        match_nick,
        is_league=use_abbr_matching,
        allow_token_match=folder == "nations",
    )

    by_variant: dict[str, tuple[int, Path]] = {}
    for variant, neg_score, path in candidates:
        current = by_variant.get(variant)
        if current is None or neg_score < current[0]:
            by_variant[variant] = (neg_score, path)

    return {
        variant: _logo_url(folder, path)
        for variant, (_, path) in by_variant.items()
    }


def resolve_logo_variants(
    folder: str,
    name: str,
    nick_name: str | None = None,
) -> dict[str, str]:
    """Return URL paths for each logo variant (main, small, etc.) found on disk."""
    settings = get_settings()
    base_dir = settings.static_dir / "logos" / folder
    # Must run outside the lru_cache so a newly dropped PNG can invalidate misses.
    _logo_dir_listing(base_dir)
    cleaned_name = _clean_logo_label(name) or ""
    cleaned_nick = _clean_logo_label(nick_name)
    return _resolve_logo_variants_cached(folder, cleaned_name, cleaned_nick)


resolve_logo_variants.cache_clear = clear_logo_caches  # type: ignore[attr-defined]


def _pick_logo(
    folder: str,
    name: str,
    nick_name: str | None,
    *,
    is_league: bool = False,
    prefer_variants: tuple[str, ...] = VARIANT_PREFERENCE["main"],
) -> tuple[str | None, str, str]:
    settings = get_settings()
    base_dir = settings.static_dir / "logos" / folder
    fallback_key = f"{folder}:{name}:{nick_name or ''}"
    variants = resolve_logo_variants(folder, name, nick_name)

    for variant in prefer_variants:
        path = variants.get(variant)
        if path is None:
            continue
        file_path = base_dir / Path(path).name
        primary, secondary = _resolve_colors(file_path, fallback_key)
        return path, primary, secondary

    main_path = variants.get("main")
    if main_path:
        file_path = base_dir / Path(main_path).name
        primary, secondary = _resolve_colors(file_path, fallback_key)
        return main_path, primary, secondary

    primary, secondary = derive_fallback_colors(fallback_key)
    return None, primary, secondary


def resolve_logo_path(folder: str, name: str, nick_name: str | None = None) -> tuple[str | None, str, str]:
    """Pick the best main logo URL plus primary and secondary colors."""
    return _pick_logo(folder, name, nick_name, is_league=folder in ABBR_MATCH_FOLDERS)


def logo_fully_missing(folder: str, name: str, nick_name: str | None = None) -> bool:
    """True when no logo variant files exist for the entity."""
    return not resolve_logo_variants(folder, name, nick_name)


def resolve_logo_path_for_variant(
    folder: str,
    name: str,
    nick_name: str | None = None,
    *,
    prefer_variants: tuple[str, ...] = VARIANT_PREFERENCE["main"],
) -> tuple[str | None, str, str]:
    return _pick_logo(
        folder,
        name,
        nick_name,
        is_league=folder in ABBR_MATCH_FOLDERS,
        prefer_variants=prefer_variants,
    )
