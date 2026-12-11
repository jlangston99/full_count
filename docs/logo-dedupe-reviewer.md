# Logo Dedupe Reviewer

A local app for reviewing duplicate logos in the OneDrive source library by eye, and queueing renames, moves and deletions safely.

Built to answer the problem raised by [logo-library-audit.md](logo-library-audit.md): the library holds 7,499 redundant copies, but most of them are **deliberate tags**, not waste.

---

## The idea

A logo filed under `!L` and again under `!A` is not a mistake — the Los Angeles Dodgers mark belongs under both initials. Bulk-deleting duplicates would destroy that filing.

So the reviewer never proposes deleting a copy just because another folder holds the same bytes. It only flags extra copies **inside a single folder**, and it puts everything else in front of you to judge.

---

## Quick start

```powershell
.\scripts\review-logos.ps1
```

First run indexes the library (about 2.5 minutes for 52,000 files), builds the queues, and opens the app at http://127.0.0.1:8010. Later runs skip straight to the app.

When you have made decisions:

```powershell
.\.venv\Scripts\python -m scripts.logo_review.apply           # dry-run report
.\.venv\Scripts\python -m scripts.logo_review.apply --apply   # carry them out
.\.venv\Scripts\python -m scripts.logo_review.apply --undo last
```

---

## The three stages

```mermaid
flowchart LR
  OneDrive[(OneDrive logos<br/>51,942 files)] --> Index[index.py<br/>md5 + dhash + thumbs]
  Index --> DB[(logo_review.sqlite3)]
  Index --> Thumbs[(thumb cache)]
  DB --> Server[server.py<br/>FastAPI :8010]
  Thumbs --> Server
  Server --> UI[Browser review UI]
  UI -->|queued decisions| DB
  DB --> Apply[apply.py --dry-run]
  Apply -->|report reviewed| Commit[apply.py --apply]
  Commit --> Trash[(_trash/ + undo manifest)]
```

| Stage | Command | What it does |
|-------|---------|--------------|
| Index | `python -m scripts.logo_review.index` | Hashes every image, measures it, caches a thumbnail |
| Group | `python -m scripts.logo_review.grouping` | Sorts duplicates into queues A, B and C |
| Review | `python -m scripts.logo_review.server` | The browser app on port 8010 |
| Apply | `python -m scripts.logo_review.apply` | Dry-run report, then `--apply` |

Indexing is incremental — a file whose path, size and modified-time are unchanged is skipped, so re-running after edits only picks up what moved.

---

## The three queues

| Queue | Sets | What it holds | Default |
|-------|------|---------------|---------|
| **A** — same-folder exact | 1,341 | Identical bytes in one folder. Usually a stray `- Copy`. No filing value. | Keep the best-named, delete the rest |
| **B** — cross-folder exact | 4,350 | Identical bytes under different tags. Usually deliberate. | Keep one per tag folder |
| **C** — near-duplicates | 3,414 | Similar but not identical: resized, re-saved, background removed. | Nothing preselected |

Queue A is the fast one — hold <kbd>A</kbd> to accept and advance. Queue C is where looking at the images actually decides the answer, so it proposes nothing.

**Which copy is kept** is scored in [defaults.py](../scripts/logo_review/defaults.py): filenames closest to the spec in [logos.md](logos.md) win, with `- Copy` heavily penalised, then larger art, then transparency.

---

## What the cards show

**Exact sets show one preview, not several.** Every copy is byte-identical, so side-by-side thumbnails would be the same picture repeated. The card shows the shared image once, then a row per copy with its tag folder, filename, size and naming problems. What you are judging is which tags to keep.

**Near-duplicate sets show every image side by side**, annotated with dimensions, file size, transparency, and how many bits differ from the reference — so a 500x281 opaque stock image is instantly distinguishable from a 180x180 transparent finished mark.

---

## Keyboard

| Key | Action |
|-----|--------|
| <kbd>J</kbd> / <kbd>K</kbd> | Next / previous set |
| <kbd>1</kbd>–<kbd>9</kbd> | Toggle delete on that row |
| <kbd>A</kbd> | Accept the suggestion and advance |
| <kbd>Enter</kbd> | Mark reviewed and advance |
| <kbd>R</kbd> | Rename the focused row |
| <kbd>T</kbd> | Take the suggested name for the focused row |
| <kbd>G</kbd> | Rename every copy in the set to one name |
| <kbd>M</kbd> | Move it to another tag folder |
| <kbd>U</kbd> | Undo the last decision |
| <kbd>F</kbd> | Open the focused image full size |
| <kbd>?</kbd> | Help panel |

Progress lives in SQLite, so closing the tab mid-queue loses nothing.

---

## The rename helper

Press <kbd>R</kbd> and the box is prefilled with a spec-compliant suggestion derived from [logos.md](logos.md) — spaces become underscores, and `.svg`, `(2)`, `- Copy`, era strings and SportsLogos `_a`/`_w` suffixes are stripped:

```text
key_west_sharks_1950-1974_0192A3_FFFFFF   ->   key_west_sharks_0192A3_FFFFFF
        improper (era)                              main (clean)
```

**Sample colours** reads the two dominant non-transparent colours straight out of the artwork and appends them as `_hex1_hex2`. That targets the audit's biggest finding: 17,476 files are named correctly but carry no colours, so the game falls back to SHA1-derived colours instead of real brand colours.

The panel shows the naming category before and after, so you can see a file move from `improper` to `main` before committing.

### Take suggestion

Each row has a **Take suggestion** button (<kbd>T</kbd>) below Rename that queues the suggested name in one click, with the proposed name shown inline first. It appears in two situations:

- the name would change, or
- the name is already tidy but has **no colours** — the audit's 17,476-file case

Colour sampling reads the artwork off disk, so it happens on click rather than on every card render. When colours will be appended, the inline preview shows `_…` and a "colours sampled from art" tag.

If a filename already meets the spec the button reads "Name already clean" and is disabled.

### Rename whole group

Exact-duplicate sets get a **Rename whole group** button (<kbd>G</kbd>) in the card footer. Every copy in the set is byte-identical, so it is the same logo filed under different tags and should not carry three different filenames:

```text
!G\Godo_Knights_0F2D7B_DE3F23_.png          both ->  Godo_Knights_0F2D7B_DE3F23.png
zzz todo\Godo_Knights_0F2D7B_DE3F23_.png             missing colors -> main
```

The suggestion is built from whichever copy is already closest to the spec, and the modal lists every path that will be affected. Copies that already carry the target name are left alone.

Near-duplicate sets are excluded — those are genuinely different images, and the endpoint refuses them.

**Same-folder collisions resolve automatically.** If a set has two copies in one folder, they cannot both take the same name, so the second gets a numeric suffix rather than being blocked:

```text
zzz todo\Managua_Mariners_0c2340_ffb81c.png     (already correct, untouched)
zzz todo\Managua_Mariners_0c2340_ffb81c_1.png   ->  Managua_Mariners_0c2340_ffb81c_2.png
```

The modal warns you up front when this will happen.

---

## Safety

Nothing in the review app touches disk. Decisions are recorded in `.logo_review/logo_review.sqlite3` and applied only by `apply.py`, which has five guards:

1. **Dry run is the default.** `--apply` is required to change anything.
2. **Deletes are moves**, into `.logo_review/_trash/` with the folder structure preserved. Nothing is unlinked.
3. **Last-copy guard.** If every copy of an image is marked for deletion, the whole set is refused. You can lose a filing, never the artwork.
4. **Drift check.** A file whose bytes changed since indexing is skipped, because the decision was made about different content.
5. **Undo manifest** written to `.logo_review/undo/` on every run, reversible with `--undo last`.

Illegal filename characters, empty names, collisions between two files renamed to the same target, and missing destination folders are all blocked before anything runs.

---

## Configuration

Everything lives in [config.py](../scripts/logo_review/config.py). The exclusion lists there are the same ones behind [logo-library-audit.md](logo-library-audit.md), so the two never disagree about what counts as a logo.

Point it at a different library without editing code:

```powershell
$env:LOGO_LIBRARY_ROOT = "D:\some\other\logos"
```

Useful switches:

```powershell
.\scripts\review-logos.ps1 -Reindex        # rescan after editing files
.\scripts\review-logos.ps1 -Regroup        # rebuild queues only
.\scripts\review-logos.ps1 -Threshold 4    # stricter near-duplicate matching
.\scripts\review-logos.ps1 -NoServe        # index and group, then stop
```

`-Threshold` is how many of the perceptual hash's 64 bits may differ before two images stop counting as similar. Lower is stricter; 6 is the default and tolerates a resize plus a re-save.

State lives in `.logo_review/` (gitignored). Delete it to start over.

---

## Note on the queue split

The reviewer reports 1,341 same-folder and 4,350 cross-folder sets, where [logo-library-audit.md](logo-library-audit.md) says 1,338 and 4,353. Both are right: the audit compared immediate parent directories, while the reviewer compares **top-level tag folders**. `!! LOCATION` has 12 subfolders, so three sets that the audit counted as cross-folder are correctly a single tag here.

The totals that matter match exactly: 5,691 sets, 13,190 files, 7,499 redundant copies, 283.5 MB.

---

## Related

- [logo-library-audit.md](logo-library-audit.md) — what is in the library and why it needs reviewing
- [logos.md](logos.md) — the naming spec the rename helper targets
