"""
FILE GUIDE — logo_management/proposal_generation.py
===================================================
SIM-397 / SIM-537: background/cancellable proposal generation job.

Fills the shared `proposals` table (SIM-398 review) using Naming Rules +
Folder Manager taxonomy heuristics, optionally enriched with CLIP/OCR
organize assist (SIM-537). Never renames/moves files on disk. Image bytes
are only read when visual_assist=True (OCR/embed). Active/Historical
excluded by default. LLM refine (SIM-542) off by default behind feature flag.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.logo_management import (
    config,
    db,
    naming_rules,
    proposals,
    suggestion_store,
)

SOURCE_RULE = "rule"
SOURCE_HEURISTIC = "heuristic"
SOURCE_VISUAL = "visual"
SOURCE_OCR = "ocr"

_LETTER_TAG = re.compile(r"^![A-Za-z]$")
_FOLDER_NAME_HINTS: dict[str, tuple[str, str, bool]] = {
    "!! location": ("location", "Cities", True),
    "!! location nickname": ("location", "Nicknames", True),
    "!! nickname": ("location", "Nicknames", True),
    "!! leagues": ("object", "Themes", True),
    "birds": ("object", "Birds", False),
    "bird": ("object", "Birds", False),
    "mammals": ("object", "Mammals", False),
    "animals": ("object", "Animals", False),
    "themes": ("object", "Themes", True),
    "objects": ("object", "Objects", True),
}

_job_lock = threading.Lock()
_job_state: dict[str, Any] = {
    "running": False,
    "cancel": False,
    "run_id": None,
    "operation_id": None,
    "phase": "idle",
    "assets_seen": 0,
    "proposals_upserted": 0,
    "proposals_skipped": 0,
    "collisions_flagged": 0,
    "message": None,
    "started_at": None,
    "finished_at": None,
    "scope_status": None,
    "scope_repository": None,
    "include_protected": False,
    "visual_assist": True,
    "llm_refine": False,
    "assist_applied": 0,
    "assist_degraded": 0,
    "writes_disk": False,
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_proposal_job_state() -> dict[str, Any]:
    with _job_lock:
        return dict(_job_state)


def request_cancel_proposals() -> bool:
    with _job_lock:
        if not _job_state["running"]:
            return False
        _job_state["cancel"] = True
        _job_state["message"] = "Cancel requested — stopping at next checkpoint."
        return True


def _update_job(**kwargs: Any) -> None:
    with _job_lock:
        _job_state.update(kwargs)


def _load_category_index(conn) -> dict[str, list[dict[str, str]]]:
    index: dict[str, list[dict[str, str]]] = {}
    try:
        from backend.logo_management import categories as categories_mod

        categories_mod.ensure_default_categories(conn)
        rows = conn.execute(
            "SELECT category_id, name, family FROM categories"
        ).fetchall()
    except Exception:  # noqa: BLE001
        return {}
    for row in rows:
        key = (row["name"] or "").strip().lower()
        if not key:
            continue
        index.setdefault(key, []).append(
            {
                "category_id": row["category_id"],
                "name": row["name"],
                "family": row["family"],
            }
        )
    return index


def _resolve_category(
    index: dict[str, list[dict[str, str]]],
    *,
    family: str | None,
    name: str,
) -> dict[str, str] | None:
    matches = index.get(name.strip().lower()) or []
    if family:
        matches = [m for m in matches if m["family"] == family]
    return matches[0] if matches else None


def _effective_folder_tag(
    *,
    folder_tag: str | None,
    current_path: str | None = None,
) -> str:
    """Prefer folder_tag; fall back to top path segment under the library/game root."""
    tag = (folder_tag or "").strip()
    if tag and tag.lower() not in {"(root)", "(unknown)"}:
        return tag
    if not current_path:
        return tag
    try:
        from backend.logo_management.categories import _top_folder_from_path

        roots = [config.game_logos_dir()]
        if config.NEW_LIBRARY_ROOT:
            roots.append(Path(config.NEW_LIBRARY_ROOT))
        path_folder = _top_folder_from_path(current_path, roots)
        if path_folder:
            return path_folder
    except Exception:  # noqa: BLE001
        pass
    return tag


def suggest_categories_for_asset(
    *,
    folder_tag: str | None,
    filename: str,
    category_index: dict[str, list[dict[str, str]]],
    current_path: str | None = None,
) -> tuple[list[str], list[str], bool]:
    """Heuristic category IDs from folder_tag + filename tokens (no new categories)."""
    ids: list[str] = []
    notes: list[str] = []
    uncertain = False

    tag = _effective_folder_tag(folder_tag=folder_tag, current_path=current_path)
    tag_key = tag.lower()

    if _LETTER_TAG.match(tag):
        letter = tag[-1].upper()
        # Prefer the concrete !A-style library category when present.
        hit = _resolve_category(category_index, family="letter", name=tag.upper())
        if not hit:
            hit = _resolve_category(category_index, family="letter", name="Single letter")
        if hit:
            ids.append(hit["category_id"])
            notes.append(f"folder_tag {tag} → letter/{hit['name']} (letter {letter})")
            uncertain = True
    elif tag and tag_key not in {"(root)", "(unknown)"}:
        # Exact folder name first (library-seeded categories like shrimp / mammal bears).
        hit = _resolve_category(category_index, family=None, name=tag)
        if not hit:
            cleaned = re.sub(r"^!+", "", tag).strip()
            if cleaned and cleaned.lower() != tag_key:
                hit = _resolve_category(category_index, family=None, name=cleaned)
        if hit:
            ids.append(hit["category_id"])
            notes.append(f"folder_tag '{tag}' matched category '{hit['name']}'")
            uncertain = True
        elif tag_key in _FOLDER_NAME_HINTS:
            family, cat_name, hint_uncertain = _FOLDER_NAME_HINTS[tag_key]
            hint_hit = _resolve_category(category_index, family=family, name=cat_name)
            if hint_hit:
                ids.append(hint_hit["category_id"])
                notes.append(f"folder_tag '{tag}' → {family}/{hint_hit['name']}")
                uncertain = uncertain or hint_uncertain

    stem = Path(filename).stem.lower()
    tokens = {t for t in re.split(r"[_\-\s]+", stem) if len(t) >= 3}
    for token in tokens:
        for hit in category_index.get(token, []):
            if hit["category_id"] in ids:
                continue
            if hit["family"] not in {"object", "location"}:
                continue
            ids.append(hit["category_id"])
            notes.append(f"filename token '{token}' → {hit['family']}/{hit['name']}")
            uncertain = True

    if not ids:
        notes.append("No category heuristic match; left empty for human review.")
        uncertain = True

    return ids, notes, uncertain


def _confidence(
    *,
    name_changed: bool,
    uncertain: bool,
    collision: bool,
    protected: bool,
) -> float:
    score = 0.85 if name_changed else 0.55
    if uncertain:
        score -= 0.25
    if collision:
        score -= 0.2
    if protected:
        score -= 0.1
    return round(max(0.05, min(0.99, score)), 2)


def _merge_category_ids(*groups: list[str]) -> list[str]:
    out: list[str] = []
    for group in groups:
        for cid in group or []:
            if cid and cid not in out:
                out.append(cid)
    return out


def build_draft_for_asset(
    asset: dict[str, Any],
    *,
    rules: dict[str, Any],
    category_index: dict[str, list[dict[str, str]]],
    visual_assist: bool = True,
    llm_refine: bool = False,
    assist_index: Any | None = None,
    tags_root: Path | None = None,
) -> dict[str, Any]:
    """Build a proposal draft. Image I/O only when visual_assist=True."""
    filename = asset["current_filename"]
    protected = asset["status"] in config.PROTECTED_STATUSES

    name_result = naming_rules.build_proposed_filename(filename=filename, rules=rules)
    proposed_name = name_result["proposed_filename"]
    name_warnings = list(name_result.get("warnings") or [])
    name_changed = bool(name_result.get("changed"))

    cat_ids, cat_notes, cat_uncertain = suggest_categories_for_asset(
        folder_tag=asset.get("folder_tag"),
        filename=filename,
        category_index=category_index,
        current_path=asset.get("current_path"),
    )

    assist_meta: dict[str, Any] | None = None
    assist_notes: list[str] = []
    assist_applied = False
    source = SOURCE_RULE if name_changed else SOURCE_HEURISTIC

    if visual_assist:
        try:
            from backend.logo_management import suggest_assist

            path = Path(asset.get("current_path") or "")
            if path.is_file():
                assist = suggest_assist.assist_for_image(
                    path,
                    tags_root=tags_root or config.NEW_LIBRARY_ROOT,
                    category_index=category_index,
                    index=assist_index,
                    config_assist=suggest_assist.suggest_config_from_env(
                        llm_refine=bool(llm_refine)
                    ),
                )
                assist_meta = assist.to_meta()
                if assist.category_ids:
                    cat_ids = _merge_category_ids(assist.category_ids, cat_ids)
                    assist_notes.extend(assist.category_notes)
                    assist_applied = True
                    if any(
                        f.reason.startswith("ocr") or f.reason == "image_text"
                        for f in assist.folders
                    ):
                        source = SOURCE_OCR
                    elif any(f.reason == "visual" for f in assist.folders):
                        source = SOURCE_VISUAL
                if assist.suggested_name:
                    ext = Path(proposed_name).suffix or path.suffix or ".png"
                    assist_filename = f"{assist.suggested_name}{ext}"
                    # Prefer assist name when opaque / OCR strong; always expose in meta.
                    from backend.logo_management.suggest_assist import is_opaque_stem

                    if is_opaque_stem(Path(filename).stem) or assist.ocr_text:
                        if assist_filename.lower() != proposed_name.lower():
                            proposed_name = assist_filename
                            name_changed = True
                            assist.applied_name = True
                            assist_meta = assist.to_meta()
                            assist_notes.append(
                                f"assist name → {assist_filename}"
                                + (" (OCR)" if assist.ocr_text else " (visual)")
                            )
                            assist_applied = True
                            if assist.ocr_text:
                                source = SOURCE_OCR
                            elif source == SOURCE_HEURISTIC:
                                source = SOURCE_VISUAL
                if assist.degraded and not assist_applied:
                    assist_notes.append(
                        "assist degraded: " + ", ".join(assist.degraded)
                    )
                if assist.low_confidence:
                    cat_uncertain = True
            else:
                assist_meta = {
                    "degraded": ["missing_file"],
                    "suggested_name": "",
                    "ocr_text": "",
                    "folders": [],
                    "llm_used": False,
                    "backend": "none",
                }
        except Exception as exc:  # noqa: BLE001
            assist_meta = {
                "degraded": [f"assist_error:{exc}"],
                "suggested_name": "",
                "ocr_text": "",
                "folders": [],
                "llm_used": False,
                "backend": "none",
            }

    uncertain = bool(
        cat_uncertain
        or name_warnings
        or (len(name_result.get("identity_tokens") or []) < 2)
        or protected
        or (assist_meta and assist_meta.get("low_confidence"))
    )

    rationale_parts = [
        f"Naming Rules: {proposed_name}" + (" (unchanged)" if not name_changed else ""),
        *name_warnings,
        *cat_notes,
        *assist_notes,
    ]
    if protected:
        rationale_parts.insert(
            0,
            "Protected Active/Historical — metadata-only suggestion; "
            "path will not be rewritten by this job.",
        )

    return {
        "asset_id": asset["asset_id"],
        "proposed_filename": proposed_name,
        "proposed_category_ids": cat_ids,
        "source": source,
        "uncertain": uncertain,
        "rationale": " | ".join(p for p in rationale_parts if p),
        "assist": assist_meta,
        "assist_applied": assist_applied,
        "name_changed": name_changed,
        "protected": protected,
        "confidence": _confidence(
            name_changed=name_changed,
            uncertain=uncertain,
            collision=False,
            protected=protected,
        ),
    }


def run_proposal_generation(
    *,
    status: str = config.STATUS_NEW,
    repository: str | None = None,
    include_protected: bool = False,
    visual_assist: bool = True,
    llm_refine: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Generate/refresh proposals for scope. No disk apply."""
    with _job_lock:
        if _job_state["running"]:
            return {
                "ok": False,
                "error": "A proposal job is already running.",
                **dict(_job_state),
            }
        _job_state.update(
            {
                "running": True,
                "cancel": False,
                "operation_id": None,
                "phase": "starting",
                "assets_seen": 0,
                "proposals_upserted": 0,
                "proposals_skipped": 0,
                "collisions_flagged": 0,
                "assist_applied": 0,
                "assist_degraded": 0,
                "message": "Starting proposal generation…",
                "started_at": utc_now(),
                "finished_at": None,
                "scope_status": status,
                "scope_repository": repository,
                "include_protected": include_protected,
                "visual_assist": visual_assist,
                "llm_refine": False,
                "llm_refine_requested": bool(llm_refine),
                "writes_disk": False,
            }
        )

    conn = db.connect(db_path)
    run_id = None
    operation_id = None
    # SIM-542: request only honored when feature flag ON + API key configured.
    effective_llm = suggestion_store.resolve_llm_refine(
        bool(llm_refine), db_path=db_path
    )
    _update_job(llm_refine=bool(effective_llm))
    try:
        from backend.logo_management import operations as operations_mod

        started = utc_now()
        cur = conn.execute(
            """
            INSERT INTO proposal_runs (
                started_at, status, scope_status, scope_repository, include_protected, message
            ) VALUES (?, 'running', ?, ?, ?, ?)
            """,
            (started, status, repository, int(include_protected), "running"),
        )
        run_id = cur.lastrowid
        op = operations_mod.create_operation(
            conn,
            action_type=operations_mod.ACTION_PROPOSAL_GENERATE,
            total_items=0,
            message="Proposal generation (no disk writes)."
            + (" Visual/OCR assist on." if visual_assist else " Metadata heuristics only.")
            + (" LLM refine on." if effective_llm else ""),
            status=operations_mod.OP_RUNNING,
            meta={
                "reversible": False,
                "writes_disk": False,
                "scope_status": status,
                "scope_repository": repository,
                "include_protected": include_protected,
                "visual_assist": visual_assist,
                "llm_refine": bool(effective_llm),
                "llm_refine_requested": bool(llm_refine),
            },
        )
        operation_id = op["operation_id"]
        operations_mod.update_operation(
            conn, operation_id, started_at=started, status=operations_mod.OP_RUNNING
        )
        conn.commit()
        _update_job(run_id=run_id, operation_id=operation_id, phase="loading")

        rules = naming_rules.load_rules(db_path)
        category_index = _load_category_index(conn)

        clauses = ["1=1"]
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if repository:
            clauses.append("repository = ?")
            params.append(repository)
        if not include_protected:
            clauses.append("status NOT IN ('Active', 'Historical')")

        assets = conn.execute(
            f"""
            SELECT asset_id, current_filename, folder_tag, current_path, status,
                   repository, content_hash
            FROM assets
            WHERE {' AND '.join(clauses)}
            ORDER BY current_filename COLLATE NOCASE
            """,
            params,
        ).fetchall()
        conn.close()
        conn = None

        assist_index = None
        tags_root = Path(config.NEW_LIBRARY_ROOT) if config.NEW_LIBRARY_ROOT else None
        if visual_assist:
            try:
                from backend.logo_management import folder_embed_index as folder_emb

                assist_index = folder_emb.FolderEmbedIndex(tags_root=tags_root)
                assist_index.load()  # empty index is fine — OCR still runs
            except Exception:  # noqa: BLE001
                assist_index = None

        upserted = skipped = seen = collisions_flagged = 0
        assist_applied = assist_degraded = 0
        _update_job(
            phase="generating",
            message=f"Generating proposals for {len(assets)} assets…",
        )

        for row in assets:
            if get_proposal_job_state()["cancel"]:
                break
            seen += 1
            asset = dict(row)

            prior = proposals.get_proposal_for_asset(asset["asset_id"], db_path=db_path)
            if prior and prior.get("status") in {
                proposals.STATUS_READY,
                proposals.STATUS_REJECTED,
            }:
                skipped += 1
                continue

            # SIM-542: skip assets with persisted accept/reject even if proposal row gone.
            if suggestion_store.should_skip_regenerate(
                content_hash=asset.get("content_hash"),
                asset_id=asset.get("asset_id"),
                db_path=db_path,
            ):
                skipped += 1
                continue

            draft = build_draft_for_asset(
                asset,
                rules=rules,
                category_index=category_index,
                visual_assist=visual_assist,
                llm_refine=effective_llm,
                assist_index=assist_index,
                tags_root=tags_root,
            )
            item = proposals.upsert_proposal(
                asset_id=draft["asset_id"],
                proposed_filename=draft["proposed_filename"],
                proposed_category_ids=draft["proposed_category_ids"],
                source=draft["source"],
                confidence=draft["confidence"],
                uncertain=draft["uncertain"],
                rationale=draft["rationale"],
                assist=draft.get("assist"),
                db_path=db_path,
            )
            upserted += 1
            if item.get("collision"):
                collisions_flagged += 1
            if draft.get("assist_applied"):
                assist_applied += 1
            elif visual_assist and draft.get("assist") and draft["assist"].get("degraded"):
                assist_degraded += 1

            # Persist suggestion snapshot for pause/resume across sessions.
            try:
                suggestion_store.record_from_assist(
                    asset=asset,
                    proposal_id=item.get("proposal_id"),
                    assist=draft.get("assist"),
                    proposed_filename=draft.get("proposed_filename"),
                    proposed_category_ids=draft.get("proposed_category_ids"),
                    db_path=db_path,
                )
            except Exception:  # noqa: BLE001
                pass

            if seen % 50 == 0:
                _update_job(
                    assets_seen=seen,
                    proposals_upserted=upserted,
                    proposals_skipped=skipped,
                    collisions_flagged=collisions_flagged,
                    assist_applied=assist_applied,
                    assist_degraded=assist_degraded,
                    message=f"Persisted {upserted}/{len(assets)} proposals…",
                )

        cancelled = get_proposal_job_state()["cancel"]
        finished = utc_now()
        run_status = "cancelled" if cancelled else "completed"
        message = (
            "Proposal generation cancelled."
            if cancelled
            else (
                f"Proposal generation completed: {upserted} upserted, "
                f"{skipped} skipped, {collisions_flagged} collisions"
                + (
                    f", assist on {assist_applied} (degraded {assist_degraded})"
                    if visual_assist
                    else ""
                )
                + " (no disk changes)."
            )
        )

        conn = db.connect(db_path)
        conn.execute(
            """
            UPDATE proposal_runs SET
                finished_at = ?, status = ?, assets_seen = ?,
                proposals_upserted = ?, proposals_skipped = ?,
                collisions_flagged = ?, message = ?
            WHERE id = ?
            """,
            (
                finished,
                run_status,
                seen,
                upserted,
                skipped,
                collisions_flagged,
                message,
                run_id,
            ),
        )
        db.set_meta(conn, "last_proposal_run_at", finished)
        db.set_meta(conn, "last_proposal_run_status", run_status)
        if operation_id:
            op_status = (
                operations_mod.OP_CANCELLED
                if cancelled
                else operations_mod.OP_COMPLETED
            )
            operations_mod.finalize_summary_operation(
                conn,
                operation_id,
                status=op_status,
                message=message,
                total_items=seen,
                applied_count=upserted,
                skipped_count=skipped,
                collision_count=collisions_flagged,
                finished_at=finished,
                merge_meta={
                    "assets_seen": seen,
                    "proposals_upserted": upserted,
                    "proposals_skipped": skipped,
                    "collisions_flagged": collisions_flagged,
                    "assist_applied": assist_applied,
                    "assist_degraded": assist_degraded,
                    "visual_assist": visual_assist,
                    "llm_refine": bool(llm_refine),
                },
            )
        conn.commit()

        _update_job(
            running=False,
            phase="idle",
            finished_at=finished,
            message=message,
            assets_seen=seen,
            proposals_upserted=upserted,
            proposals_skipped=skipped,
            collisions_flagged=collisions_flagged,
            assist_applied=assist_applied,
            assist_degraded=assist_degraded,
            operation_id=operation_id,
        )
        return get_proposal_job_state()
    except Exception as exc:  # noqa: BLE001
        finished = utc_now()
        try:
            if conn is None:
                conn = db.connect(db_path)
            if run_id is not None:
                conn.execute(
                    "UPDATE proposal_runs SET finished_at = ?, status = ?, message = ? WHERE id = ?",
                    (finished, "failed", str(exc), run_id),
                )
            if operation_id:
                from backend.logo_management import operations as operations_mod

                operations_mod.finalize_summary_operation(
                    conn,
                    operation_id,
                    status=operations_mod.OP_FAILED,
                    message=f"Proposal generation failed: {exc}",
                    finished_at=finished,
                )
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
        _update_job(
            running=False,
            phase="idle",
            finished_at=finished,
            message=f"Proposal generation failed: {exc}",
        )
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        with _job_lock:
            _job_state["running"] = False
            _job_state["cancel"] = False


def start_proposal_generation_background(
    *,
    status: str = config.STATUS_NEW,
    repository: str | None = None,
    include_protected: bool = False,
    visual_assist: bool = True,
    llm_refine: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    state = get_proposal_job_state()
    if state["running"]:
        return {"ok": False, "error": "A proposal job is already running.", "job": state}

    def _target():
        try:
            run_proposal_generation(
                status=status,
                repository=repository,
                include_protected=include_protected,
                visual_assist=visual_assist,
                llm_refine=llm_refine,
                db_path=db_path,
            )
        except Exception:
            pass

    thread = threading.Thread(
        target=_target, name="logo-management-proposal-gen", daemon=True
    )
    thread.start()
    for _ in range(20):
        time.sleep(0.05)
        state = get_proposal_job_state()
        if state["running"] or state.get("finished_at"):
            break
    return {"ok": True, "job": get_proposal_job_state(), "writes_disk": False}
