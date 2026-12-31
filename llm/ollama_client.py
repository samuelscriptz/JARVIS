"""
J.A.R.V.I.S. — Pure Local Ollama LLM Provider
Zero cloud calls (no Gemini, no Groq). Full multi-turn tool calling via localhost:11434.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Generator
import requests

import config
from llm.base import LLMProvider, NormalizedMessage, NormalizedToolCall, ProviderTelemetry
from tools.base import get_openai_tool_declarations, get_tool


def list_local_models(base_url: str | None = None, timeout: float = 2.0) -> list[dict[str, Any]]:
    """Query Ollama /api/tags and return installed models sorted low -> high by size."""
    url = (base_url or getattr(config, "OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/") + "/api/tags"
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    raw_models = resp.json().get("models") or []
    items: list[dict[str, Any]] = []
    for m in raw_models:
        name = str(m.get("name") or m.get("model") or "").strip()
        if not name:
            continue
        size_bytes = int(m.get("size") or 0)
        details = m.get("details") or {}
        items.append({
            "name": name,
            "size_bytes": size_bytes,
            "size_gb": round(size_bytes / (1024 ** 3), 2),
            "parameter_size": str(details.get("parameter_size") or ""),
            "quantization_level": str(details.get("quantization_level") or ""),
            "capabilities": list(m.get("capabilities") or []),
        })
    items.sort(key=lambda x: (x["size_bytes"], x["name"].lower()))
    return items


class OllamaProvider(LLMProvider):
    """100% local LLM provider talking strictly to Ollama (/api/chat)."""

    def __init__(self, system_instruction: str = "", model: str | None = None) -> None:
        self._system_instruction = system_instruction
        self._model = model or getattr(config, "OLLAMA_MODEL", "qwen2.5:7b")
        self._base_url = getattr(config, "OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
        self._keep_alive = getattr(config, "OLLAMA_KEEP_ALIVE", "60s")
        self._num_ctx = int(getattr(config, "OLLAMA_NUM_CTX", 2048))
        self._messages: list[NormalizedMessage] = []
        self._telemetry = ProviderTelemetry()
        self.last_provider_used = "ollama"

    @property
    def model(self) -> str:
        return self._model

    @property
    def keep_alive(self) -> str:
        return self._keep_alive

    @property
    def num_ctx(self) -> int:
        return self._num_ctx

    def unload_model(self, model_name: str) -> bool:
        """Immediately unload a model from RAM via Ollama keep_alive=0 (best-effort)."""
        target = (model_name or "").strip()
        if not target:
            return False
        try:
            resp = requests.post(
                f"{self._base_url}/api/generate",
                json={"model": target, "prompt": "", "keep_alive": 0, "stream": False},
                timeout=2.5,
            )
            return resp.status_code == 200
        except Exception:
            return False

    def set_model(self, new_model: str, unload_previous: bool = True) -> dict[str, Any]:
        """Switch active Ollama model and unload the previous one to prevent RAM spikes."""
        cleaned = (new_model or "").strip()
        if not cleaned:
            raise ValueError("Model name cannot be empty.")
        previous = self._model
        unloaded = False
        if unload_previous and previous and previous != cleaned:
            unloaded = self.unload_model(previous)
        self._model = cleaned
        return {"previous_model": previous, "active_model": self._model, "previous_unloaded": unloaded}

    def _build_messages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if self._system_instruction:
            out.append({"role": "system", "content": self._system_instruction})
        for msg in self._messages:
            if msg.role == "user" and msg.text.strip():
                out.append({"role": "user", "content": msg.text})
            elif msg.role == "assistant":
                if msg.tool_calls:
                    out.append({
                        "role": "assistant",
                        "content": msg.text or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": tc.arguments,
                                },
                            }
                            for tc in msg.tool_calls
                        ],
                    })
                elif msg.text.strip():
                    out.append({"role": "assistant", "content": msg.text})
            elif msg.role == "tool":
                out.append({
                    "role": "tool",
                    "name": msg.tool_name or "",
                    "content": msg.text or "",
                })
        return out

    def send(self, user_text: str) -> Generator[str, None, None]:
        """Run a multi-turn local Ollama agentic loop with tool execution."""
        self.last_provider_used = "ollama"
        self._messages.append(NormalizedMessage(role="user", text=user_text))

        tools_schema = get_openai_tool_declarations()
        turn_cache: dict[str, str] = {}
        url = f"{self._base_url}/api/chat"

        for _step in range(8):
            payload: dict[str, Any] = {
                "model": self._model,
                "messages": self._build_messages(),
                "stream": False,
                "keep_alive": self._keep_alive,
                "options": {
                    "num_ctx": self._num_ctx,
                },
            }
            if tools_schema:
                payload["tools"] = tools_schema

            t0 = time.perf_counter()
            try:
                resp = requests.post(url, json=payload, timeout=120)
                if resp.status_code != 200:
                    raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:250]}")
                data = resp.json()
            except Exception as exc:
                self._telemetry.record_failure("ollama", (time.perf_counter() - t0) * 1000, str(exc))
                err_text = str(exc)
                if "404" in err_text and "not found" in err_text.lower():
                    hint = (
                        f"Ollama is running, but it cannot see '{self._model}'. "
                        f"Your models live in '{os.getenv('OLLAMA_MODELS', r'D:\JARVIS_Models\ollama')}'. "
                        "Close the Ollama Desktop tray app (or set its Models path to that folder) "
                        "and restart J.A.R.V.I.S. so Ollama loads from D:."
                    )
                else:
                    hint = "Make sure Ollama is running locally (`ollama serve`) and model is pulled."
                yield f"\n[!] Local Ollama ({self._model}) error: {err_text}\n{hint}\n"
                return

            elapsed_ms = (time.perf_counter() - t0) * 1000
            p_tok = int(data.get("prompt_eval_count", 0) or 0)
            c_tok = int(data.get("eval_count", 0) or 0)
            self._telemetry.record_success("ollama", elapsed_ms, prompt_tokens=p_tok, completion_tokens=c_tok)

            message = data.get("message") or {}
            content = str(message.get("content") or "")
            raw_calls = message.get("tool_calls") or []

            if not raw_calls:
                self._messages.append(NormalizedMessage(role="assistant", text=content))
                if content:
                    yield content
                return

            norm_calls: list[NormalizedToolCall] = []
            tool_results: list[NormalizedMessage] = []

            for idx, tc in enumerate(raw_calls):
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or {}
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        args = {}
                else:
                    args = dict(raw_args)

                tc_id = str(tc.get("id") or f"ollama_call_{idx}")
                norm_calls.append(NormalizedToolCall(id=tc_id, name=fn_name, arguments=args))

                cache_key = f"{fn_name}:{json.dumps(args, sort_keys=True)}"
                if cache_key in turn_cache:
                    result = turn_cache[cache_key]
                else:
                    yield f"\n[Tool: {fn_name}]\n"
                    tool = get_tool(fn_name)
                    if tool is None:
                        result = f"Error: unknown tool '{fn_name}'"
                    else:
                        result = tool.execute(**args)
                    turn_cache[cache_key] = str(result)

                tool_results.append(
                    NormalizedMessage(
                        role="tool",
                        text=str(result),
                        tool_call_id=tc_id,
                        tool_name=fn_name,
                    )
                )

            self._messages.append(NormalizedMessage(role="assistant", text=content, tool_calls=norm_calls))
            self._messages.extend(tool_results)

        yield "\n[!] Local tool-calling loop reached step limit.\n"

    def update_system_instruction(self, instruction: str) -> None:
        self._system_instruction = instruction

    def reset_history(self) -> None:
        self._messages.clear()

    @property
    def history_length(self) -> int:
        return len(self._messages)

    def trim_history(self, keep_last: int = 20) -> None:
        if len(self._messages) > keep_last:
            self._messages = self._messages[-keep_last:]

    def inject_history(self, role: str, text: str) -> None:
        norm_role = "assistant" if role in ("model", "assistant") else "user"
        self._messages.append(NormalizedMessage(role=norm_role, text=text))

    def get_telemetry(self) -> dict[str, Any]:
        return {
            "active_provider": "ollama",
            "last_provider_used": self.last_provider_used,
            "local_only": True,
            "model": self._model,
            "keep_alive": self._keep_alive,
            "num_ctx": self._num_ctx,
            "daily_cloud_tokens": 0,
            "daily_token_cap": 0,
            "providers": self._telemetry.snapshot(),
        }
