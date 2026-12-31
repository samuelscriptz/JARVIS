"""RAG helpers: overlapping text chunker, deterministic IDs, and lexical fallback scoring."""

from __future__ import annotations

import re
import uuid


def deterministic_point_id(namespace_key: str) -> str:
    """Return a deterministic UUIDv5 string so repeated upserts overwrite instead of duplicating."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, namespace_key))


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list[str]:
    """Split text into overlapping chunks without breaking words mid-token."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap < 0 or overlap >= chunk_size:
        overlap = min(max(0, overlap), max(0, chunk_size - 1))

    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    n = len(cleaned)
    while start < n:
        end = min(n, start + chunk_size)
        if end < n:
            # Prefer breaking on sentence or word boundary near the end of the window
            boundary = max(
                cleaned.rfind(". ", start + chunk_size // 2, end),
                cleaned.rfind(" ", start + chunk_size // 2, end),
            )
            if boundary > start:
                end = boundary + (1 if cleaned[boundary] == "." else 0)
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        next_start = max(start + 1, end - overlap)
        start = next_start
    return chunks


def keyword_score(query: str, text: str) -> float:
    """Compute a normalized [0, 1] token-overlap score for local RAG fallback."""
    q_tokens = set(re.findall(r"[a-z0-9_]{2,}", (query or "").lower()))
    if not q_tokens:
        return 0.0
    t_tokens = set(re.findall(r"[a-z0-9_]{2,}", (text or "").lower()))
    if not t_tokens:
        return 0.0
    overlap = q_tokens & t_tokens
    return len(overlap) / len(q_tokens)
