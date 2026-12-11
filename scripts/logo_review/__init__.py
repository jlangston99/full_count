"""Visual duplicate reviewer for the OneDrive logo library.

Three stages, run in order:

    python -m scripts.logo_review.index      # scan, hash, thumbnail
    python -m scripts.logo_review.server     # review at http://127.0.0.1:8010
    python -m scripts.logo_review.apply      # dry-run report, then --apply

See docs/logo-library-audit.md for what is in the library and why it needs
reviewing, and docs/logos.md for the naming spec the rename helper targets.
"""
