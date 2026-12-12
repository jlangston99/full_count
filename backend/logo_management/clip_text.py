"""
FILE GUIDE — logo_management/clip_text.py
========================================
SIM-542: in-game CLIP text encoder for optional Organize refine.

Runs locally with ONNX Runtime. No cloud API key. Weights and the CLIP
BPE vocab live under `.logo_management/models/` and download once, same
pattern as the SIM-536 CLIP vision model.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from pathlib import Path
from typing import Any

from backend.logo_management import config, embed_index

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

MODEL_DIR = config.DATA_DIR / "models"
TEXT_MODEL_PATH = MODEL_DIR / "clip_text_quantized.onnx"
VOCAB_PATH = MODEL_DIR / "clip_vocab.json"
MERGES_PATH = MODEL_DIR / "clip_merges.txt"

TEXT_MODEL_URL = (
    "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/"
    "text_model_quantized.onnx"
)
VOCAB_URL = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/vocab.json"
MERGES_URL = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/merges.txt"

CONTEXT_LENGTH = 77
SOT_TOKEN = 49406
EOT_TOKEN = 49407

_text_session = None
_text_lock = threading.Lock()
_tokenizer = None
_tokenizer_lock = threading.Lock()

_TOKEN_RE = re.compile(
    r"""'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|[^\s\w]+""",
    re.IGNORECASE | re.UNICODE,
)


def _bytes_to_unicode() -> dict[int, str]:
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(
        range(ord("®"), ord("ÿ") + 1)
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, (chr(c) for c in cs)))


def _pairs(word: tuple[str, ...]) -> set[tuple[str, str]]:
    return {(word[i], word[i + 1]) for i in range(len(word) - 1)}


class ClipTokenizer:
    """Minimal CLIP BPE tokenizer. No HuggingFace / transformers dependency."""

    def __init__(self, vocab: dict[str, int], merges: list[tuple[str, str]]):
        self.encoder = vocab
        self.byte_encoder = _bytes_to_unicode()
        self.bpe_ranks = {pair: i for i, pair in enumerate(merges)}
        self.cache: dict[str, str] = {}

    def bpe(self, token: str) -> str:
        cached = self.cache.get(token)
        if cached is not None:
            return cached
        word = tuple(token[:-1]) + (token[-1] + "</w>",)
        pairs = _pairs(word)
        if not pairs:
            out = token + "</w>"
            self.cache[token] = out
            return out
        while True:
            bigram = min(pairs, key=lambda pair: self.bpe_ranks.get(pair, float("inf")))
            if bigram not in self.bpe_ranks:
                break
            first, second = bigram
            new_word: list[str] = []
            i = 0
            while i < len(word):
                try:
                    j = word.index(first, i)
                except ValueError:
                    new_word.extend(word[i:])
                    break
                new_word.extend(word[i:j])
                i = j
                if i < len(word) - 1 and word[i] == first and word[i + 1] == second:
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = tuple(new_word)
            if len(word) == 1:
                break
            pairs = _pairs(word)
        out = " ".join(word)
        self.cache[token] = out
        return out

    def encode(self, text: str) -> list[int]:
        cleaned = " ".join((text or "").strip().lower().split())
        tokens = [SOT_TOKEN]
        for piece in _TOKEN_RE.findall(cleaned):
            encoded = "".join(self.byte_encoder[b] for b in piece.encode("utf-8"))
            for bpe_tok in self.bpe(encoded).split(" "):
                idx = self.encoder.get(bpe_tok)
                if idx is not None:
                    tokens.append(int(idx))
        tokens.append(EOT_TOKEN)
        if len(tokens) > CONTEXT_LENGTH:
            tokens = tokens[: CONTEXT_LENGTH - 1] + [EOT_TOKEN]
        return tokens

    def encode_batch(self, texts: list[str]):
        if np is None:
            return None
        rows = np.zeros((len(texts), CONTEXT_LENGTH), dtype=np.int64)
        for i, text in enumerate(texts):
            ids = self.encode(text)
            rows[i, : len(ids)] = ids
        return rows


def _file_ready(path: Path, min_bytes: int) -> bool:
    return path.exists() and path.stat().st_size >= min_bytes


def text_model_present() -> bool:
    return (
        _file_ready(TEXT_MODEL_PATH, 1_000_000)
        and _file_ready(VOCAB_PATH, 10_000)
        and _file_ready(MERGES_PATH, 10_000)
    )


def runtime_available() -> bool:
    """True when ONNX/Pillow/NumPy can run the local CLIP refine stack."""
    return bool(
        np is not None
        and embed_index.pillow_available()
        and embed_index.onnx_available()
    )


def local_refine_available() -> bool:
    """True when the in-game CLIP text+vision weights are already on disk."""
    return bool(
        runtime_available()
        and text_model_present()
        and embed_index.clip_model_present()
    )


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".download")
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(dest)


def ensure_local_refine_models(*, download: bool = True) -> bool:
    """Download CLIP vision + text weights once. Returns True when ready."""
    try:
        embed_index.ensure_clip_model(download=download)
        if not text_model_present() and download:
            _download(TEXT_MODEL_URL, TEXT_MODEL_PATH)
            _download(VOCAB_URL, VOCAB_PATH)
            _download(MERGES_URL, MERGES_PATH)
    except Exception:
        return False
    return local_refine_available()


def _load_tokenizer() -> ClipTokenizer | None:
    global _tokenizer
    with _tokenizer_lock:
        if _tokenizer is not None:
            return _tokenizer
        if not _file_ready(VOCAB_PATH, 10_000) or not _file_ready(MERGES_PATH, 10_000):
            return None
        vocab = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
        merges: list[tuple[str, str]] = []
        for line in MERGES_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) == 2:
                merges.append((parts[0], parts[1]))
        _tokenizer = ClipTokenizer(vocab, merges)
        return _tokenizer


def _get_text_session():
    global _text_session
    with _text_lock:
        if _text_session is not None:
            return _text_session
        if not _file_ready(TEXT_MODEL_PATH, 1_000_000):
            return None
        import onnxruntime as ort

        _text_session = ort.InferenceSession(
            str(TEXT_MODEL_PATH),
            providers=["CPUExecutionProvider"],
        )
        return _text_session


def reset_text_session() -> None:
    """Test helper — drop cached tokenizer / ONNX session."""
    global _text_session, _tokenizer
    with _text_lock:
        _text_session = None
    with _tokenizer_lock:
        _tokenizer = None


def encode_texts(texts: list[str]):
    """Return L2-normalized CLIP text embeddings, or None on failure."""
    if not texts or np is None:
        return None
    session = _get_text_session()
    tokenizer = _load_tokenizer()
    if session is None or tokenizer is None:
        return None
    ids = tokenizer.encode_batch(texts)
    if ids is None:
        return None
    try:
        out = session.run(None, {"input_ids": ids})[0]
        vecs = np.asarray(out, dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-8)
        return vecs / norms
    except Exception:
        return None


def folder_prompt(folder: str) -> str:
    label = re.sub(r"^!+", "", folder or "").replace("_", " ").strip() or folder
    return f"a sports team logo of {label}"


def score_folders_for_image(image_path: str | Path, folders: list[str]) -> list[tuple[str, float]]:
    """Zero-shot CLIP text/vision scores for existing folder tags."""
    names = [name for name in folders if str(name).strip()]
    if not names:
        return []
    if not ensure_local_refine_models(download=True):
        return []
    image_vec = embed_index._extract_clip(image_path)
    if image_vec is None:
        # Vision CLIP missing: fall back to whatever extract_features returns.
        image_vec = embed_index.extract_features(image_path, prefer_clip=True)
    if image_vec is None:
        return []
    text_vecs = encode_texts([folder_prompt(name) for name in names])
    if text_vecs is None or text_vecs.shape[1] != image_vec.shape[0]:
        return []
    sims = text_vecs @ image_vec
    scored = [
        (name, float(max(0.0, min(1.0, (float(sim) + 1.0) * 0.5))))
        for name, sim in zip(names, sims.tolist())
    ]
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


def capability_status() -> dict[str, Any]:
    return {
        "llm_backend": "clip-local",
        "llm_model": "clip-vit-base-patch32",
        "llm_local_ready": local_refine_available(),
        "llm_text_model_present": text_model_present(),
        "llm_text_model_path": str(TEXT_MODEL_PATH),
    }
