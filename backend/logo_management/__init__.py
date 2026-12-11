"""
FILE GUIDE — logo_management package (SIM-354 Phase 1–3)
=======================================================
In-app Logo Management: metadata DB, read-only scanner, status classification
(Active / Historical / New), search, thumbnails, Folder Manager categories,
Naming Rules + live preview, Organize Logos proposal review, and exact
duplicate review (SIM-405 — no auto-delete).

Who calls it:
    backend/routers/logo_management.py exposes HTTP APIs used by Settings →
    Logo Management. Preview/review/collision/duplicate helpers never delete
    logo files; batch apply/rename is Phase 3 Operations.
"""

from backend.logo_management.service import (
    batch_decide_proposals,
    decide_proposal,
    get_asset,
    get_naming_rules,
    get_overview,
    get_proposal,
    get_scan_status,
    list_proposals,
    preview_naming,
    reset_naming_rules,
    search_assets,
    seed_organize_proposals,
    start_scan,
    thumb_path_for_asset,
    update_naming_rules,
    update_proposal,
)

__all__ = [
    "batch_decide_proposals",
    "decide_proposal",
    "get_asset",
    "get_naming_rules",
    "get_overview",
    "get_proposal",
    "get_scan_status",
    "list_proposals",
    "preview_naming",
    "reset_naming_rules",
    "search_assets",
    "seed_organize_proposals",
    "start_scan",
    "thumb_path_for_asset",
    "update_naming_rules",
    "update_proposal",
]
