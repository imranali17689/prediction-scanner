"""
Optional semantic embeddings for match similarity.
Uses sentence-transformers with lazy load and in-memory cache.
If import or model load fails, log WARNING and all embed functions no-op (caller falls back to text-only).
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_embedder: Any = None
_embedder_model_name: str | None = None
_load_attempted = False

# In-memory cache: text -> list[float] (single-vector) or list[list[float]] (batch)
_embed_cache: dict[str, list[float]] = {}


def _get_embedder(model_name: str):
    """Lazy-load the sentence-transformers model. On failure set _embedder to None and log once."""
    global _embedder, _embedder_model_name, _load_attempted
    if _embedder is not None and _embedder_model_name == model_name:
        return _embedder
    if _load_attempted and _embedder is None:
        return None
    _load_attempted = True
    try:
        from sentence_transformers import SentenceTransformer
        _embedder = SentenceTransformer(model_name)
        _embedder_model_name = model_name
        return _embedder
    except Exception as e:
        logger.warning(
            "Embeddings disabled: sentence-transformers failed to load (model=%s): %s. Using text similarity only.",
            model_name, e, exc_info=False,
        )
        _embedder = None
        _embedder_model_name = None
        return None


def embed_texts(texts: list[str], model_name: str = "all-MiniLM-L6-v2") -> list[list[float]] | None:
    """
    Embed a list of texts. Returns list of vectors (each list[float]) or None if embeddings disabled/failed.
    Uses an in-memory cache so repeated titles are not re-embedded.
    """
    if not texts:
        return []
    encoder = _get_embedder(model_name)
    if encoder is None:
        return None
    # Batch: resolve from cache or collect uncached
    to_compute: list[str] = []
    indices: list[int] = []
    for i, t in enumerate(texts):
        key = (t or "").strip()
        if key in _embed_cache:
            continue
        to_compute.append(key)
        indices.append(i)
    if to_compute:
        try:
            vecs = encoder.encode(to_compute, convert_to_numpy=True)
            import numpy as np
            if hasattr(vecs, "tolist"):
                vecs = vecs.tolist()
            elif isinstance(vecs, np.ndarray):
                vecs = vecs.tolist()
            for j, key in enumerate(to_compute):
                if j < len(vecs):
                    _embed_cache[key] = list(vecs[j])
        except Exception as e:
            logger.warning("Embedding encode failed: %s. Using text similarity only.", e, exc_info=False)
            return None
    out: list[list[float]] = []
    for t in texts:
        key = (t or "").strip()
        out.append(_embed_cache.get(key, [0.0]))  # fallback to zero vector if still missing
    return out


def cosine_sim(vec_a: list[float] | Any, vec_b: list[float] | Any) -> float:
    """Return cosine similarity between two vectors (0..1 scale). Handles list or numpy."""
    try:
        import numpy as np
        a = np.asarray(vec_a, dtype=float)
        b = np.asarray(vec_b, dtype=float)
        n = np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12)
        return float(np.clip(n, -1.0, 1.0))
    except Exception:
        return 0.0


def cosine_sim_01(vec_a: list[float] | Any, vec_b: list[float] | Any) -> float:
    """Cosine similarity mapped to [0, 1]: (cos + 1) / 2."""
    c = cosine_sim(vec_a, vec_b)
    return (c + 1.0) / 2.0
