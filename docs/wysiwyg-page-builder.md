# WYSIWYG page builder (epic concept / A/C)

**Status: product build deferred.** This document is the durable epic-level Acceptance Criteria and phased outline for an in-product WYSIWYG page builder. It is **not** a request to implement drag-drop UI, layout JSON runtime, canvas, palette, or related product code in the current cycle.

| | |
|---|---|
| Jira | **SIM-422** (Story under **SIM-370**; convert to Epic or spawn sibling Epic + children when build is scheduled) |
| Day-to-day UI edit path | Vite HMR — [frontend-edit-loop.md](frontend-edit-loop.md) (**SIM-379**) |
| This doc’s job | Full epic vision + A/C so a later build can start without re-planning from scratch |

Commenting **Approved** on SIM-422’s planning pass meant approving this **written-spec deliverable**, not starting the product build. A future build phase needs its own explicit **Approved** (or a child spawned for that phase).

---

## Problem / goal

Under **SIM-370** (“edit the front end and move things around”), the product question is what an **in-app WYSIWYG page builder** would be: drag panels/cards, resize regions, persist layout — not “edit React in Cursor and refresh Vite.”

**Goal of this artifact:** expand that product into a full epic-style A/C structure (vision closer to a complete builder) so the team can Approve the plan, then shelve implementation until a later date.

**Day-to-day edit path remains Vite.** This plan documents Option-3-class product work without replacing that loop.

---

## Current state

| Area | Reality today |
| --- | --- |
| Edit loop | **SIM-379** — Vite HMR at `:5173` via `scripts/start-dev.ps1` (UAT). See [frontend-edit-loop.md](frontend-edit-loop.md). |
| Layout source of truth | React under `frontend/src/` — shell `App.jsx`, nav `Sidebar.jsx`, pages in `pages/`, chrome via `Panel` / `PageHeader`. |
| Home hub | Cards in `pages/Home.jsx` + helpers in `lib/homeHub.js` (choice in `localStorage` only — **not** freeform layout JSON). |
| Authoring UI | Form kits for league/tournament **data**, not visual page layout. |
| Storybook / visual editor | **None.** No drag-drop layout runtime, no page layout schema. |

**Implication:** A real WYSIWYG builder is greenfield multi-phase product work on top of a fixed management UI.

---

## Options

| Option | Summary |
| --- | --- |
| **A. Concept / UX spec only** | Document canvas, palette, persist model, first screens — no product build. |
| **B. Home-only layout JSON** | Card order/visibility/size for Home; light reorder — scoped slice. |
| **C. Full drag-drop page builder** | Arbitrary regions, multi-page templates, theme slots, save/load — multi-epic product. |
| **D. Stick with Vite (+ optional Storybook)** | Keep SIM-370 Option 1 as day-to-day path. |

---

## Recommended path

**Write the full epic A/C as if building toward Option C (full in-app WYSIWYG product), but do not build until a later date.**

Rationale:

1. The ask was to write out A/C under a full epic while explicitly deferring implementation.
2. Vite (SIM-379 / Option D baseline) stays the supported edit loop until a future build is Approved.
3. Phased child A/C below lets a later conversion to Epic + children proceed without re-planning from scratch.
4. Home-only (B) remains a sensible **first build phase** inside the epic when build eventually starts — not a substitute for documenting the full product A/C now.

---

## Epic-level Acceptance Criteria (product vision)

When eventually built (later date), the WYSIWYG page builder epic is done when all of the following are true:

1. **In-app editor mode** — Authenticated commissioner/designer can enter a visual edit mode from the app (or a clearly linked adjacent tool) without leaving the product for Cursor/Vite for layout changes.
2. **Canvas** — Selected page(s) render on a canvas where allowed regions can be selected, moved, and resized within defined grid/constraints; fixed chrome (e.g. global nav) is non-draggable and visually distinct.
3. **Component palette** — Palette lists allowed building blocks (panels, hub cards, section headers, etc.) with drag-to-canvas or insert actions; only allowlisted components can be placed.
4. **Layout persistence** — Layout changes save to a durable store (layout JSON schema + load/apply path); reload restores the saved layout for that surface/user or league context as designed.
5. **At least one production surface** — Home hub (and any other explicitly listed first surfaces) consumes the saved layout in normal (non-edit) mode.
6. **Theme / skins constraints** — Builder respects existing `data-theme` / CSS variable system; does not fork a parallel skin system; invalid placements that break theme tokens are rejected or constrained.
7. **Non-goals honored** — Builder does not replace React source editing for new features; Vite edit loop remains available for code changes; management flows that are form-driven stay form-driven unless a later child expands scope.
8. **Docs** — Short operator doc: how to enter edit mode, what can move, how to reset layout, how this relates to [frontend-edit-loop.md](frontend-edit-loop.md).

---

## Suggested phased child stories (outline + A/C)

Spawn these as children **only when build is scheduled** (after converting SIM-422 to an Epic or creating a sibling Epic). Each phase has its own Approve gate.

### Phase 1 — Canvas shell

**Intent:** Empty/edit-mode shell over a real page without persistence.

**A/C:**

- Enter/exit edit mode from a clear UI affordance.
- Canvas overlays the target page; fixed vs movable regions are visually distinguished.
- Selection + basic move/resize gestures work for allowlisted regions; no persist yet (session-only OK).
- Does not regress normal navigation when edit mode is off.

### Phase 2 — Component palette

**Intent:** Insert allowlisted blocks onto the canvas.

**A/C:**

- Palette lists allowlisted components with labels.
- User can add/remove allowlisted blocks on the canvas.
- Disallowed components cannot be placed; errors are clear.
- Palette respects theme tokens for preview chrome.

### Phase 3 — Layout persist

**Intent:** Save/load layout JSON.

**A/C:**

- Documented layout schema (regions, order, size, visibility, component type ids).
- Save and load round-trip without data loss for supported fields.
- Reset-to-default restores coded default layout.
- Failure modes (corrupt/missing layout) fall back safely to defaults.

### Phase 4 — Home surface

**Intent:** First production consumer — Home hub.

**A/C:**

- `Home.jsx` / `homeHub.js` consume persisted layout for card order/visibility/(optional) size.
- Normal (non-edit) Home matches saved layout after reload.
- Default Home without saved layout matches today’s behavior.
- Scope limited to Home unless a later child expands surfaces.

### Phase 5 — Skins / theme constraints

**Intent:** Builder stays inside the existing theme system.

**A/C:**

- Edit and runtime modes honor `data-theme` + CSS variables (`index.css`, `lib/skins.js`).
- No parallel theme engine; skin tickets remain separate unless explicitly merged.
- Documented constraints list (what the builder must not override).

---

## Near-term deliverable (this planning / docs cycle)

Under the deferred-build rule, “done” for the written-spec pass means:

1. This document holds epic-level A/C + phased child outline.
2. Explicit deferred-build callout is visible at the top.
3. Options and recommended path are recorded; Vite remains the day-to-day edit path.
4. **No product code** ships from SIM-422 in the current cycle (no canvas, palette, layout JSON runtime, or Home layout consumer changes for the builder).

---

## Out of scope / dependencies

**Out of scope until a future build Approved:**

- Implementing drag-drop UI, layout APIs, Storybook, or Home layout JSON.
- Redesigning Home/skins as a stand-in for the builder.
- Moving SIM-370 / SIM-379 statuses from this ticket.

**Dependencies:**

- **SIM-370** — parent epic; Option 3 deferred unless/until a later build phase is Approved.
- **SIM-379** — Phase 1 edit loop; remains the supported UI edit path today ([frontend-edit-loop.md](frontend-edit-loop.md)).

**Code anchors for future phases:**

- `frontend/src/pages/Home.jsx`
- `frontend/src/lib/homeHub.js`
- `frontend/src/components/AppSection.jsx`
- `frontend/src/App.jsx`
- `frontend/src/components/Sidebar.jsx`
- Theme via `frontend/src/index.css` / `frontend/src/lib/skins.js`

---

## How to Approve later build work

- **Approved (planning)** → accept this written epic A/C plan; still **no build**.
- **Later** → convert/spawn Epic + children from the phases above, then **Approved** on a build-phase ticket to start implementation.

Until then, edit the UI with Vite: [frontend-edit-loop.md](frontend-edit-loop.md).
