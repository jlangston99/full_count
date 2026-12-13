"""
FILE GUIDE — logo_management/name_index.py
==========================================
SIM-565: name list + fuzzy match for text read from logo images.

Builds a searchable list from the live game DB (teams, nicknames, cities,
abbreviations, leagues, tournaments) plus tag-folder names. Matching uses
image OCR text only — filenames are not an input.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

_ABBREV_MAX = 3
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_SLIP_TABLE = str.maketrans(
    {
        "0": "O",
        "1": "I",
        "L": "I",
        "|": "I",
    }
)


@dataclass
class NameEntry:
    kind: str
    value: str
    display: str
    team_name: str = ""
    nickname: str = ""
    city: str = ""
    abbreviation: str = ""


@dataclass
class NameIndex:
    entries: list[NameEntry] = field(default_factory=list)
    folder_names: list[str] = field(default_factory=list)

    def match_text(self, ocr_text: str) -> dict[str, Any]:
        return match_image_text(ocr_text, self)


def normalize_ocr_token(token: str) -> str:
    """Fold common OCR slips: 0/O and 1/I/l."""
    return (token or "").upper().translate(_SLIP_TABLE)


def _tokens(text: str) -> list[str]:
    return [tok for tok in _TOKEN_RE.findall(text or "") if tok]


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            ins = curr[j - 1] + 1
            delete = prev[j] + 1
            sub = prev[j - 1] + (ca != cb)
            curr.append(min(ins, delete, sub))
        prev = curr
    return prev[-1]


def tokens_match(ocr_token: str, candidate: str) -> bool:
    """Fuzzy token match. Short abbreviations must match exactly (casefold)."""
    left = (ocr_token or "").strip()
    right = (candidate or "").strip()
    if not left or not right:
        return False
    if len(right) <= _ABBREV_MAX or len(left) <= _ABBREV_MAX:
        return left.casefold() == right.casefold() or normalize_ocr_token(left) == normalize_ocr_token(
            right
        ) and len(right) > _ABBREV_MAX
    if left.casefold() == right.casefold():
        return True
    n_left = normalize_ocr_token(left)
    n_right = normalize_ocr_token(right)
    if n_left == n_right:
        return True
    max_dist = 1 if min(len(n_left), len(n_right)) >= 5 else 0
    if max_dist and abs(len(n_left) - len(n_right)) <= max_dist:
        return _levenshtein(n_left, n_right) <= max_dist
    return False


def _phrase_match(ocr_tokens: list[str], phrase: str) -> bool:
    want = _tokens(phrase)
    if not want or not ocr_tokens:
        return False
    if len(want) == 1:
        return any(tokens_match(tok, want[0]) for tok in ocr_tokens)
    # Require every phrase token to appear, order-insensitive.
    used = [False] * len(ocr_tokens)
    for need in want:
        hit = False
        for i, tok in enumerate(ocr_tokens):
            if used[i]:
                continue
            if tokens_match(tok, need):
                used[i] = True
                hit = True
                break
        if not hit:
            return False
    return True


def _folder_words(folder: str) -> list[str]:
    cleaned = re.sub(r"^!+", "", folder or "").replace("_", " ")
    return [w for w in _tokens(cleaned) if len(w) >= 3]


def load_game_name_entries(session: Any | None = None) -> list[NameEntry]:
    """Read team / league / tournament names from the game DB. Never writes."""
    owns = False
    db = session
    if db is None:
        try:
            from backend.database import SessionLocal

            db = SessionLocal()
            owns = True
        except Exception:
            return []
    entries: list[NameEntry] = []
    try:
        from backend.models import League, Team, Tournament
        from backend.team_location import team_home_cities

        teams = db.query(Team).all()
        for team in teams:
            display = (team.name or "").strip()
            nick = (team.nick_name or "").strip()
            abbr = (team.abbreviation or "").strip()
            cities = []
            try:
                cities = [c.strip() for c in team_home_cities(team) if c and str(c).strip()]
            except Exception:
                if team.city:
                    cities = [str(team.city).strip()]
            if not cities and team.city:
                cities = [str(team.city).strip()]
            city = cities[0] if cities else (str(team.city).strip() if team.city else "")
            if display:
                entries.append(
                    NameEntry(
                        kind="team",
                        value=display,
                        display=display,
                        team_name=display,
                        nickname=nick,
                        city=city,
                        abbreviation=abbr,
                    )
                )
            if nick:
                entries.append(
                    NameEntry(
                        kind="nickname",
                        value=nick,
                        display=display or nick,
                        team_name=display,
                        nickname=nick,
                        city=city,
                        abbreviation=abbr,
                    )
                )
            for home in cities:
                entries.append(
                    NameEntry(
                        kind="city",
                        value=home,
                        display=display or home,
                        team_name=display,
                        nickname=nick,
                        city=home,
                        abbreviation=abbr,
                    )
                )
            if abbr:
                entries.append(
                    NameEntry(
                        kind="abbreviation",
                        value=abbr,
                        display=display or abbr,
                        team_name=display,
                        nickname=nick,
                        city=city,
                        abbreviation=abbr,
                    )
                )
        for league in db.query(League).all():
            name = (league.name or "").strip()
            abbr = (league.abbreviation or "").strip()
            if name:
                entries.append(NameEntry(kind="league", value=name, display=name))
            if abbr:
                entries.append(NameEntry(kind="abbreviation", value=abbr, display=name or abbr))
        for tourney in db.query(Tournament).all():
            name = (tourney.name or "").strip()
            abbr = (tourney.abbreviation or "").strip() if tourney.abbreviation else ""
            if name:
                entries.append(NameEntry(kind="tournament", value=name, display=name))
            if abbr:
                entries.append(
                    NameEntry(kind="abbreviation", value=abbr, display=name or abbr)
                )
    except Exception:
        return entries
    finally:
        if owns and db is not None:
            try:
                db.close()
            except Exception:
                pass
    return entries


def folder_entries(tags_root: str | Path | None) -> list[NameEntry]:
    root = Path(tags_root) if tags_root else None
    if root is None or not root.is_dir():
        return []
    out: list[NameEntry] = []
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for entry in children:
        if not entry.is_dir():
            continue
        name = entry.name
        out.append(NameEntry(kind="folder", value=name, display=name))
        for word in _folder_words(name):
            out.append(NameEntry(kind="folder_word", value=word, display=name))
    return out


def build_name_index(
    *,
    tags_root: str | Path | None = None,
    extra_entries: Iterable[NameEntry] | None = None,
    session: Any | None = None,
    include_game_db: bool = True,
) -> NameIndex:
    entries: list[NameEntry] = []
    if include_game_db:
        entries.extend(load_game_name_entries(session))
    folders = folder_entries(tags_root)
    entries.extend(folders)
    if extra_entries:
        entries.extend(list(extra_entries))
    folder_names = [e.value for e in folders if e.kind == "folder"]
    return NameIndex(entries=entries, folder_names=folder_names)


def match_image_text(ocr_text: str, index: NameIndex) -> dict[str, Any]:
    """Match OCR text against the name index. Filename is not used."""
    text = " ".join((ocr_text or "").split())
    tokens = _tokens(text)
    empty = {
        "ocr_text": text,
        "matched": False,
        "label": "",
        "team_name": "",
        "nickname": "",
        "city": "",
        "kind": "",
        "matched_value": "",
        "matched_city": False,
        "matched_nickname": False,
        "folders": [],
        "suggested_name": "",
        "line": f"Text reads: {text}" if text else "",
    }
    if not text or not tokens:
        return empty

    best: NameEntry | None = None
    best_score = -1
    matched_city = False
    matched_nickname = False
    city_hit: NameEntry | None = None
    nick_hit: NameEntry | None = None

    for entry in index.entries:
        if entry.kind == "folder":
            continue
        value = entry.value
        if not value:
            continue
        if entry.kind == "abbreviation":
            if not any(tokens_match(tok, value) for tok in tokens):
                continue
            score = 40 + len(value)
        elif not _phrase_match(tokens, value):
            continue
        else:
            score = 10 * len(_tokens(value)) + len(value)
            if entry.kind == "team":
                score += 30
            elif entry.kind == "nickname":
                score += 18
            elif entry.kind == "city":
                score += 12
            elif entry.kind in {"league", "tournament"}:
                score += 8
            elif entry.kind == "folder_word":
                score += 6
        if entry.kind == "city":
            matched_city = True
            city_hit = city_hit or entry
        if entry.kind == "nickname":
            matched_nickname = True
            nick_hit = nick_hit or entry
        if score > best_score:
            best_score = score
            best = entry

    # City + nickname of the same team is a stronger team match.
    if city_hit and nick_hit and city_hit.team_name and city_hit.team_name == nick_hit.team_name:
        best = NameEntry(
            kind="team",
            value=city_hit.team_name,
            display=city_hit.team_name,
            team_name=city_hit.team_name,
            nickname=nick_hit.nickname or nick_hit.value,
            city=city_hit.city or city_hit.value,
            abbreviation=city_hit.abbreviation,
        )
        matched_city = True
        matched_nickname = True

    folders: list[str] = []
    matched_words = set()
    if best:
        matched_words.update(t.casefold() for t in _tokens(best.value))
        matched_words.update(t.casefold() for t in _tokens(best.nickname))
        matched_words.update(t.casefold() for t in _tokens(best.city))
        matched_words.update(t.casefold() for t in tokens)
    else:
        matched_words.update(t.casefold() for t in tokens)

    for folder in index.folder_names:
        words = [w.casefold() for w in _folder_words(folder)]
        if not words:
            continue
        folder_norm = {normalize_ocr_token(w) for w in words}
        token_norm = {normalize_ocr_token(t) for t in tokens}
        word_hit = False
        for word in words:
            if any(tokens_match(tok, word) for tok in tokens):
                word_hit = True
                break
            if normalize_ocr_token(word) in token_norm:
                word_hit = True
                break
        if word_hit or (matched_words & set(words)) or (folder_norm & token_norm):
            if folder not in folders:
                folders.append(folder)

    suggested = ""
    label = ""
    if best:
        label = best.display or best.team_name or best.value
        if best.team_name:
            suggested = best.team_name
        elif best.kind in {"league", "tournament", "folder_word", "folder"}:
            suggested = best.display or best.value
        else:
            suggested = best.display or best.value
        if best.city and best.nickname and best.team_name:
            suggested = best.team_name
        line = f"Text reads: {text} → {label}"
    else:
        line = f"Text reads: {text}"

    from backend.logo_management.suggest_assist import sanitize_logo_name

    return {
        "ocr_text": text,
        "matched": bool(best),
        "label": label,
        "team_name": (best.team_name if best else "") or "",
        "nickname": (best.nickname if best else "") or "",
        "city": (best.city if best else "") or "",
        "kind": best.kind if best else "",
        "matched_value": best.value if best else "",
        "matched_city": matched_city,
        "matched_nickname": matched_nickname,
        "folders": folders,
        "suggested_name": sanitize_logo_name(suggested) if suggested else "",
        "line": line,
    }
