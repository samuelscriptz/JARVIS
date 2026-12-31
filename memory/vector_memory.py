"""
J.A.R.V.I.S. — Vector Memory via Qdrant
Uses Gemini Embeddings API and Qdrant database to store and retrieve context.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from google import genai
from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

import config
from memory.local_memory import LocalMemory
from memory.rag import chunk_text, deterministic_point_id, keyword_score

# Use the verified Gemini embedding model
EMBED_MODEL = "models/gemini-embedding-001"
COLLECTION_NAME = "jarvis_memory"


class VectorMemory:
    """Manages long-term vector memory with a fallback to JSON memory."""

    def __init__(self, local_memory: LocalMemory) -> None:
        self.local = local_memory
        self._store = local_memory
        self.qclient: QdrantClient | None = None
        self.gclient: genai.Client | None = None

        if config.QDRANT_URL and config.GEMINI_API_KEY:
            try:
                self.qclient = QdrantClient(
                    url=config.QDRANT_URL,
                    api_key=config.QDRANT_API_KEY,
                )
                self.gclient = genai.Client(api_key=config.GEMINI_API_KEY)
                self._ensure_collection()
            except Exception as exc:
                self.qclient = None
                self.gclient = None
                # Graceful fallback warning
                import ui.terminal as terminal
                terminal.print_warning(
                    f"Failed to connect to Qdrant: {exc}. Using local memory fallback."
                )

    def _get_embedding(self, text: str) -> list[float]:
        """Generate text embedding using Gemini API."""
        if not self.gclient:
            raise ValueError("Gemini client is not initialized.")
        res = self.gclient.models.embed_content(
            model=EMBED_MODEL,
            contents=text,
        )
        return res.embeddings[0].values

    def _ensure_collection(self) -> None:
        """Create the Qdrant collection if it doesn't already exist."""
        if not self.qclient or not self.gclient:
            return

        collections = [c.name for c in self.qclient.get_collections().collections]
        if COLLECTION_NAME not in collections:
            # Dynamically detect dimensions from a test embedding
            test_vector = self._get_embedding("test")
            dimensions = len(test_vector)

            self.qclient.create_collection(
                collection_name=COLLECTION_NAME,
                vectors_config=qmodels.VectorParams(
                    size=dimensions,
                    distance=qmodels.Distance.COSINE,
                ),
            )

    # ── Public API ─────────────────────────────────────────────

    def remember(self, category: str, key: str, value: str) -> str:
        """Store a fact in Vector memory (or JSON memory as fallback)."""
        # Always store in local JSON memory first as a backup and readable log
        local_msg = self.local.remember(category, key, value)

        if not self.qclient or not self.gclient:
            return local_msg

        try:
            full_text = f"[{category}] {key}: {value}"
            vector = self._get_embedding(full_text)

            # Deterministic ID prevents duplicate Qdrant points when updating an existing key
            point_id = deterministic_point_id(f"fact:{category}:{key}")
            self.qclient.upsert(
                collection_name=COLLECTION_NAME,
                points=[
                    qmodels.PointStruct(
                        id=point_id,
                        vector=vector,
                        payload={
                            "source_type": "fact",
                            "category": category,
                            "key": key,
                            "value": value,
                            "full_text": full_text,
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                ],
            )
            return f"Remembered in vectors and local storage: {category}.{key}"
        except Exception as exc:
            return f"Failed to save vector embedding ({exc}). Saved locally."

    def ingest_document(
        self,
        doc_id: str,
        text: str,
        source: str = "",
        category: str = "knowledge",
        chunk_size: int = 500,
        overlap: int = 80,
    ) -> str:
        """Chunk a document, store chunks locally, and upsert embeddings into Qdrant."""
        chunks = chunk_text(text, chunk_size=chunk_size, overlap=overlap)
        if not chunks:
            return "No non-empty content to ingest."

        self.local.store_chunks(doc_id=doc_id, chunks=chunks, source=source, category=category)

        if not self.qclient or not self.gclient:
            return f"Ingested {len(chunks)} chunk(s) for '{doc_id}' into local RAG index."

        try:
            points = []
            ts = datetime.now(timezone.utc).isoformat()
            for idx, piece in enumerate(chunks):
                vec = self._get_embedding(piece)
                points.append(
                    qmodels.PointStruct(
                        id=deterministic_point_id(f"doc:{doc_id}:chunk:{idx}"),
                        vector=vec,
                        payload={
                            "source_type": "document",
                            "doc_id": doc_id,
                            "chunk_index": idx,
                            "category": category,
                            "source": source or doc_id,
                            "full_text": piece,
                            "updated_at": ts,
                        },
                    )
                )
            self.qclient.upsert(collection_name=COLLECTION_NAME, points=points)
            return f"Ingested {len(chunks)} chunk(s) for '{doc_id}' into Qdrant + local storage."
        except Exception as exc:
            return f"Saved {len(chunks)} chunk(s) locally (Qdrant upsert failed: {exc})."

    def retrieve_relevant_context(
        self,
        query: str,
        top_k: int = 4,
        min_score: float = 0.55,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve ranked, deduplicated context items from Qdrant or local lexical fallback."""
        q = (query or "").strip()
        if not q:
            return []

        results: list[dict[str, Any]] = []
        seen_texts: set[str] = set()

        if self.qclient and self.gclient:
            try:
                q_vec = self._get_embedding(q)
                q_filter = None
                if category:
                    q_filter = qmodels.Filter(
                        must=[qmodels.FieldCondition(key="category", match=qmodels.MatchValue(value=category))]
                    )
                hits = self.qclient.search(
                    collection_name=COLLECTION_NAME,
                    query_vector=q_vec,
                    query_filter=q_filter,
                    limit=top_k,
                )
                for hit in hits:
                    payload = hit.payload or {}
                    score = float(hit.score or 0.0)
                    if score < min_score:
                        continue
                    text = payload.get("full_text") or f"[{payload.get('category', 'fact')}] {payload.get('key', '')}: {payload.get('value', '')}"
                    if text and text not in seen_texts:
                        seen_texts.add(text)
                        results.append({
                            "text": text,
                            "score": round(score, 3),
                            "category": payload.get("category", "fact"),
                            "source": payload.get("source", payload.get("key", "qdrant")),
                        })
                if results:
                    return results
            except Exception:
                pass

        # Local lexical overlap fallback across facts, episodes, and knowledge chunks
        scored: list[tuple[float, dict[str, Any]]] = []
        for entry in self.local.iter_searchable_entries():
            if category and entry.get("category") != category:
                continue
            sc = keyword_score(q, entry["text"])
            if sc >= 0.25:
                scored.append((sc, entry))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        for sc, entry in scored[:top_k]:
            text = entry["text"]
            if text not in seen_texts:
                seen_texts.add(text)
                results.append({
                    "text": text,
                    "score": round(sc, 3),
                    "category": entry.get("category", "fact"),
                    "source": entry.get("source", "local"),
                })
        return results

    def get_rag_prompt_block(self, query: str, top_k: int = 4, max_chars: int = 1600) -> str:
        """Format retrieved RAG items into a compact prompt section."""
        items = self.retrieve_relevant_context(query=query, top_k=top_k)
        if not items:
            return ""
        lines = []
        total = 0
        for item in items:
            line = f"- ({item['category']}, score={item['score']}) {item['text']}"
            if total + len(line) > max_chars:
                break
            lines.append(line)
            total += len(line)
        return "\n".join(lines)

    def recall(self, query: str = "") -> str:
        """Search memory for relevant entries using vector similarity search."""
        if not self.qclient or not self.gclient or not query.strip():
            # Fall back to local regex/keyword matching
            return self.local.recall(query)

        try:
            query_vector = self._get_embedding(query)
            search_result = self.qclient.search(
                collection_name=COLLECTION_NAME,
                query_vector=query_vector,
                limit=5,
            )

            if not search_result:
                return f"No memories found matching '{query}'."

            lines: list[str] = []
            for hit in search_result:
                payload = hit.payload
                score = hit.score
                if payload and score > 0.5:  # cosine threshold
                    lines.append(
                        f"[{payload.get('category', 'fact')}] {payload.get('key')}: "
                        f"{payload.get('value')} (similarity: {score:.2f})"
                    )

            if not lines:
                return f"No highly relevant memories found for '{query}'."

            return "\n".join(lines)
        except Exception as exc:
            # Fall back to keyword-based recall on exception
            return f"Vector search failed ({exc}). Local search result:\n" + self.local.recall(query)

    def forget(self, category: str, key: str) -> str:
        """Forget a fact from both local and vector memories."""
        local_msg = self.local.forget(category, key)

        if not self.qclient:
            return local_msg

        try:
            # Delete points matching the category and key payload fields
            self.qclient.delete(
                collection_name=COLLECTION_NAME,
                points_selector=qmodels.Filter(
                    must=[
                        qmodels.FieldCondition(
                            key="category",
                            match=qmodels.MatchValue(value=category),
                        ),
                        qmodels.FieldCondition(
                            key="key",
                            match=qmodels.MatchValue(value=key),
                        ),
                    ]
                ),
            )
            return f"Forgot {category}.{key} from memory."
        except Exception as exc:
            return f"Failed to delete vector memory ({exc}). Deleted locally."

    def get_context_snippet(self, max_chars: int = 1500) -> str:
        """Provide context overview for the system instructions."""
        # Simple recall list
        return self.local.get_context_snippet(max_chars=max_chars)
