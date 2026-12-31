"""
J.A.R.V.I.S. Local Memory
Simple, human-readable JSON-based persistent memory.
"""

import json
from pathlib import Path
from datetime import datetime, timezone


class LocalMemory:
    """Persistent key-value memory backed by a JSON file."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._data: dict = self._load()

    # ── Persistence ────────────────────────────────────────────

    def _load(self) -> dict:
        if self._path.exists():
            try:
                return json.loads(self._path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return self._default()
        return self._default()

    def _default(self) -> dict:
        return {
            "user_profile": {},
            "preferences": {},
            "projects": [],
            "goals": [],
            "facts": [],
            "episodes": [],
            "knowledge_chunks": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    def load_all(self) -> dict:
        """Return a shallow copy of all structured memory categories."""
        return dict(self._data)

    def save(self) -> None:
        self._path.write_text(
            json.dumps(self._data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    # ── Public API ─────────────────────────────────────────────

    def remember(self, category: str, key: str, value: str) -> str:
        """Store a piece of information. Category is one of:
        user_profile, preferences, projects, goals, facts."""
        ts = datetime.now(timezone.utc).isoformat()

        if category in ("projects", "goals", "facts"):
            # List-based categories
            entries: list = self._data.setdefault(category, [])
            # Avoid exact duplicates
            for entry in entries:
                if entry.get("key") == key:
                    entry["value"] = value
                    entry["updated_at"] = ts
                    self.save()
                    return f"Updated {category} entry: {key}"
            entries.append({"key": key, "value": value, "created_at": ts})
            self.save()
            return f"Remembered {category}: {key} = {value}"
        else:
            # Dict-based categories (user_profile, preferences)
            section: dict = self._data.setdefault(category, {})
            section[key] = {"value": value, "updated_at": ts}
            self.save()
            return f"Remembered {category}.{key} = {value}"

    def recall(self, query: str = "") -> str:
        """Return a formatted summary of everything in memory,
        optionally filtered by a search query."""
        lines: list[str] = []

        for category, content in self._data.items():
            if category in ("created_at", "knowledge_chunks"):
                continue
            if isinstance(content, dict) and content:
                for k, v in content.items():
                    val = v.get("value", v) if isinstance(v, dict) else v
                    line = f"[{category}] {k}: {val}"
                    if not query or query.lower() in line.lower():
                        lines.append(line)
            elif isinstance(content, list) and content:
                for item in content:
                    if isinstance(item, dict):
                        if "summary" in item:
                            line = f"[{category}] {item.get('timestamp', '')}: {item.get('summary')}"
                        else:
                            line = f"[{category}] {item.get('key', '?')}: {item.get('value', '?')}"
                    else:
                        line = f"[{category}] {item}"
                    if not query or query.lower() in line.lower():
                        lines.append(line)

        if not lines:
            return "No memories stored yet." if not query else f"No memories matching '{query}'."
        return "\n".join(lines)

    def record_episode(self, summary: str, source: str = "interaction") -> str:
        """Record an episodic memory event (capped to last 100 episodes)."""
        episodes: list = self._data.setdefault("episodes", [])
        ts = datetime.now(timezone.utc).isoformat()
        episodes.append({"timestamp": ts, "source": source, "summary": summary})
        if len(episodes) > 100:
            self._data["episodes"] = episodes[-100:]
        self.save()
        return f"Recorded episode ({source})."

    def store_chunks(self, doc_id: str, chunks: list[str], source: str = "", category: str = "knowledge") -> int:
        """Store or replace document chunks locally as fallback for semantic RAG."""
        existing: list = self._data.setdefault("knowledge_chunks", [])
        existing = [c for c in existing if c.get("doc_id") != doc_id]
        ts = datetime.now(timezone.utc).isoformat()
        for idx, text in enumerate(chunks):
            existing.append({
                "doc_id": doc_id,
                "chunk_index": idx,
                "category": category,
                "source": source,
                "text": text,
                "timestamp": ts,
            })
        self._data["knowledge_chunks"] = existing
        self.save()
        return len(chunks)

    def delete_document(self, doc_id: str) -> int:
        """Remove all locally stored chunks for doc_id."""
        existing: list = self._data.get("knowledge_chunks", [])
        kept = [c for c in existing if c.get("doc_id") != doc_id]
        removed = len(existing) - len(kept)
        if removed:
            self._data["knowledge_chunks"] = kept
            self.save()
        return removed

    def iter_searchable_entries(self) -> list[dict]:
        """Yield normalized records across facts, projects, goals, episodes, and knowledge chunks."""
        entries: list[dict] = []
        for cat in ("user_profile", "preferences"):
            sec = self._data.get(cat, {})
            if isinstance(sec, dict):
                for k, v in sec.items():
                    val = v.get("value", v) if isinstance(v, dict) else v
                    entries.append({"category": cat, "key": k, "text": f"[{cat}] {k}: {val}", "source": "local"})
        for cat in ("projects", "goals", "facts"):
            arr = self._data.get(cat, [])
            if isinstance(arr, list):
                for item in arr:
                    if isinstance(item, dict):
                        k = item.get("key", "?")
                        v = item.get("value", "?")
                        entries.append({"category": cat, "key": k, "text": f"[{cat}] {k}: {v}", "source": "local"})
        for ep in self._data.get("episodes", []):
            if isinstance(ep, dict):
                entries.append({
                    "category": "episodes",
                    "key": ep.get("timestamp", ""),
                    "text": f"[episode] {ep.get('summary', '')}",
                    "source": ep.get("source", "interaction"),
                })
        for ch in self._data.get("knowledge_chunks", []):
            if isinstance(ch, dict):
                entries.append({
                    "category": ch.get("category", "knowledge"),
                    "key": f"{ch.get('doc_id')}#{ch.get('chunk_index')}",
                    "text": ch.get("text", ""),
                    "source": ch.get("source", ch.get("doc_id", "document")),
                })
        return entries

    def forget(self, category: str, key: str) -> str:
        """Remove a specific memory entry."""
        if category in ("projects", "goals", "facts"):
            entries: list = self._data.get(category, [])
            self._data[category] = [e for e in entries if e.get("key") != key]
            self.save()
            return f"Forgot {category}: {key}"
        elif category in self._data and isinstance(self._data[category], dict):
            if key in self._data[category]:
                del self._data[category][key]
                self.save()
                return f"Forgot {category}.{key}"
        return f"Nothing to forget for {category}.{key}"

    def get_context_snippet(self, max_chars: int = 1200) -> str:
        """Return core user profile and preference summary for the system prompt."""
        lines: list[str] = []
        for cat in ("user_profile", "preferences"):
            sec = self._data.get(cat, {})
            if isinstance(sec, dict):
                for k, v in sec.items():
                    val = v.get("value", v) if isinstance(v, dict) else v
                    lines.append(f"[{cat}] {k}: {val}")
        if not lines:
            full = self.recall()
            if full == "No memories stored yet.":
                return ""
            return full[:max_chars] + ("\n... (memory truncated)" if len(full) > max_chars else "")
        out = "\n".join(lines)
        if len(out) <= max_chars:
            return out
        return out[:max_chars] + "\n... (memory truncated)"
