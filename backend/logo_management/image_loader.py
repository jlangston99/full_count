"""
FILE GUIDE — logo_management/image_loader.py
============================================
SIM-538 Convert v2 loaders patterned on OOTP Tools `logo tools/image_loader.py`.

Loads PSD, SVG/SVGZ, and HTML (embedded SVG) into Pillow images for the
in-app Convert pipeline. Raster formats stay on Pillow. Optional backends
(psd-tools, pymupdf, cairosvg, svglib/reportlab) are probed at runtime —
missing packages yield clear ConvertError/ValueError messages rather than
hard dependencies in pyproject.
"""

from __future__ import annotations

import gzip
import re
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Any

try:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = 200_000_000
    _HAS_PIL = True
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment, misc]
    _HAS_PIL = False

CONVERT_EXTENSIONS = frozenset({".psd", ".svg", ".svgz", ".html", ".htm"})
RASTER_CONVERT_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".jfif", ".tif", ".tiff", ".png"}
)
ALL_CONVERT_EXTENSIONS = CONVERT_EXTENSIONS | RASTER_CONVERT_EXTENSIONS

SVG_MIN_RENDER_PX = 256
SVG_RENDER_DPI = 144


def is_known_convert_extension(path: Path | str) -> bool:
    return Path(path).suffix.lower() in CONVERT_EXTENSIONS


def loader_capabilities() -> dict[str, Any]:
    """Runtime availability of optional convert backends."""

    def _probe(name: str) -> bool:
        try:
            __import__(name)
            return True
        except Exception:  # noqa: BLE001 — import / DLL failures both count as unavailable
            return False

    return {
        "pillow": _HAS_PIL,
        "psd_tools": _probe("psd_tools"),
        "pymupdf": _probe("fitz"),
        "cairosvg": _probe("cairosvg"),
        "svglib": _probe("svglib"),
        "reportlab": _probe("reportlab"),
        "watchdog": _probe("watchdog"),
        "supported_extensions": sorted(ALL_CONVERT_EXTENSIONS),
        "vector_extensions": sorted(CONVERT_EXTENSIONS),
    }


def _read_svg_bytes(path: Path) -> bytes:
    if path.suffix.lower() == ".svgz":
        with gzip.open(path, "rb") as handle:
            return handle.read()
    return path.read_bytes()


def _load_psd(path: Path) -> Any:
    from psd_tools import PSDImage

    return PSDImage.open(path).composite()


def _svg_bytes_to_pil_svglib(data: bytes, dpi: int = SVG_RENDER_DPI) -> Any:
    from reportlab.graphics import renderPM
    from svglib.svglib import svg2rlg

    with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name

    try:
        drawing = svg2rlg(tmp_path)
        if drawing is None:
            raise ValueError("Could not parse SVG (svglib)")
        img = renderPM.drawToPIL(drawing, dpi=dpi)
        if img is None:
            raise ValueError("Could not render SVG (svglib)")
        return img
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def _svg_bytes_to_pil_cairosvg(data: bytes) -> Any:
    import cairosvg

    png_data = cairosvg.svg2png(bytestring=data, dpi=SVG_RENDER_DPI)
    if not png_data:
        raise ValueError("cairosvg returned empty output")
    return Image.open(BytesIO(png_data))


def _upscale_if_tiny(image: Any, min_px: int = SVG_MIN_RENDER_PX) -> Any:
    width, height = image.size
    if max(width, height) >= min_px or max(width, height) == 0:
        return image
    scale = min_px / max(width, height)
    new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def _load_svg_pymupdf(path: Path) -> Any:
    import fitz

    doc = fitz.open(str(path))
    try:
        page = doc[0]
        width, height = page.rect.width, page.rect.height
        zoom = max(2.0, SVG_MIN_RENDER_PX / max(width, height, 1))
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True)
        return Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()


def _load_svg_pymupdf_bytes(data: bytes) -> Any:
    import fitz

    doc = fitz.open(stream=data, filetype="svg")
    try:
        page = doc[0]
        width, height = page.rect.width, page.rect.height
        zoom = max(2.0, SVG_MIN_RENDER_PX / max(width, height, 1))
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True)
        return Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()


def _load_svg_bytes_embedded(data: bytes) -> Any:
    """Load inline SVG markup (from HTML) using the same backends as file SVG."""
    errors: list[str] = []
    try:
        image = _load_svg_pymupdf_bytes(data)
        return _upscale_if_tiny(image)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"pymupdf: {exc}")
    try:
        import cairosvg  # noqa: F401

        image = _svg_bytes_to_pil_cairosvg(data)
        return _upscale_if_tiny(image.convert("RGBA"))
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        errors.append(f"cairosvg: {exc}")
    try:
        image = _svg_bytes_to_pil_svglib(data)
        return _upscale_if_tiny(image.convert("RGBA"))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"svglib: {exc}")
    raise ValueError("Embedded SVG load failed — " + "; ".join(errors))


def _load_svg(path: Path) -> Any:
    data = _read_svg_bytes(path)
    errors: list[str] = []

    try:
        image = _load_svg_pymupdf(path)
        return _upscale_if_tiny(image)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"pymupdf: {exc}")

    try:
        import cairosvg  # noqa: F401

        image = _svg_bytes_to_pil_cairosvg(data)
        return _upscale_if_tiny(image.convert("RGBA"))
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        errors.append(f"cairosvg: {exc}")

    try:
        image = _svg_bytes_to_pil_svglib(data)
        return _upscale_if_tiny(image.convert("RGBA"))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"svglib: {exc}")

    raise ValueError("SVG load failed — " + "; ".join(errors))


def _load_html(path: Path) -> Any:
    text = path.read_text(encoding="utf-8", errors="ignore")
    match = re.search(r"(<svg\b.*?</svg>)", text, re.DOTALL | re.IGNORECASE)
    if not match:
        raise ValueError("No embedded SVG found in HTML")
    return _load_svg_bytes_embedded(match.group(1).encode("utf-8"))


def load_image(path: Path | str) -> Any:
    if not _HAS_PIL:
        raise ValueError("Pillow is required to load images for Convert.")
    path = Path(path)
    ext = path.suffix.lower()

    if ext == ".psd":
        image = _load_psd(path)
    elif ext in (".svg", ".svgz"):
        image = _load_svg(path)
    elif ext in (".html", ".htm"):
        image = _load_html(path)
    else:
        image = Image.open(path)
        if getattr(image, "is_animated", False) or getattr(image, "format", None) == "GIF":
            image.seek(0)

    if image.mode not in ("RGB", "RGBA"):
        if image.mode == "P" or "A" in image.getbands():
            image = image.convert("RGBA")
        else:
            image = image.convert("RGB")
    return image


def can_enqueue_for_conversion(path: Path | str) -> bool:
    """Fast check for the convert queue watcher (extension or PIL-readable)."""
    path = Path(path)
    if is_known_convert_extension(path):
        return True
    if not _HAS_PIL:
        return False
    try:
        with Image.open(path) as img:
            img.verify()
        return True
    except Exception:  # noqa: BLE001
        return False
