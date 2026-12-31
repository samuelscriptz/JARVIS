from __future__ import annotations

import json
import time
from typing import Any, Generator
import requests

from google import genai
from google.genai import types

import config
from llm.base import (
    LLMProvider,
    NormalizedMessage,
    NormalizedToolCall,
    ProviderTelemetry,
)
from llm.router import ProviderRouter
from tools.base import (
    get_all_tools,
    get_gemini_tool_declarations,
    get_openai_tool_declarations,
    get_tool,
)


class GeminiClient(LLMProvider):
    """Manages a multi-provider chat session (Gemini primary, Groq & Ollama fallbacks)
    with normalized history, tool-call deduplication, and provider telemetry."""

    def __init__(self, system_instruction: str) -> None:
        self._client = genai.Client(api_key=config.GEMINI_API_KEY)
        self._model = config.GEMINI_MODEL
        self._system_instruction = system_instruction
        self._history: list[types.Content] = []
        self._messages: list[NormalizedMessage] = []
        self._router = ProviderRouter()
        self._telemetry = ProviderTelemetry()
        self.last_provider_used: str = "gemini"

    def _get_telemetry(self) -> ProviderTelemetry:
        if not hasattr(self, "_telemetry") or self._telemetry is None:
            self._telemetry = ProviderTelemetry()
        return self._telemetry

    def _get_messages(self) -> list[NormalizedMessage]:
        if not hasattr(self, "_messages") or self._messages is None:
            self._messages = []
        return self._messages

    def _execute_tool_dedup(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        turn_cache: dict[str, str],
    ) -> tuple[str, bool]:
        """Execute a tool once per (name, canonical_args) within a single turn."""
        try:
            cache_key = f"{tool_name}:{json.dumps(tool_args, sort_keys=True, ensure_ascii=False)}"
        except TypeError:
            cache_key = f"{tool_name}:{repr(tool_args)}"

        if cache_key in turn_cache:
            return turn_cache[cache_key], True

        tool = get_tool(tool_name)
        if tool:
            result = tool.execute(**tool_args)
        else:
            result = f"Unknown tool: {tool_name}"

        turn_cache[cache_key] = result
        return result, False

    # ── Public API ─────────────────────────────────────────────

    def send(self, user_text: str) -> Generator[str, None, None]:
        """Send a message and yield text chunks.
        Automatically handles function calls in a loop with retries and fallbacks."""

        # Add user message to both normalized and Gemini histories
        self._history.append(
            types.Content(role="user", parts=[types.Part.from_text(text=user_text)])
        )
        self._get_messages().append(NormalizedMessage(role="user", text=user_text))

        turn_cache: dict[str, str] = {}

        # Enforce daily cloud spend cap if configured
        daily_cap = getattr(config, "DAILY_TOKEN_CAP", 0)
        if self._get_telemetry().is_spend_cap_exceeded(daily_cap):
            try:
                local_chunks = list(self._try_ollama_once(turn_cache=turn_cache))
                if local_chunks:
                    self.last_provider_used = "ollama"
                    for c in local_chunks:
                        yield c
                    return
            except Exception:
                pass
            yield (
                f"\n[!] Daily cloud token cap ({daily_cap:,} tokens) reached. "
                "Start local Ollama or increase JARVIS_DAILY_TOKEN_CAP in .env.\n"
            )
            return

        # Local-first routing for simple queries when Ollama is online
        if self._router.should_route_locally(user_text):
            t0 = time.perf_counter()
            try:
                local_chunks = list(self._try_ollama_once(turn_cache=turn_cache))
                if local_chunks:
                    self.last_provider_used = "ollama"
                    self._get_telemetry().record_success("ollama", (time.perf_counter() - t0) * 1000)
                    for c in local_chunks:
                        yield c
                    return
            except Exception as local_exc:
                self._get_telemetry().record_failure("ollama", (time.perf_counter() - t0) * 1000, str(local_exc))
                # Seamless failover to cloud Gemini below

        gemini_start = time.perf_counter()
        try:
            # Build tool declarations
            tool_declarations = get_gemini_tool_declarations()
            tools_config = None
            gemini_tools = None

            if tool_declarations:
                gemini_tools = [types.Tool(function_declarations=tool_declarations)]
                tools_config = types.ToolConfig(
                    function_calling_config=types.FunctionCallingConfig(mode="AUTO")
                )

            # Agentic loop: keep going until we get a pure text response
            while True:
                t_call = time.perf_counter()
                response = self._generate_with_retries(gemini_tools, tools_config)
                usage = getattr(response, "usage_metadata", None)
                p_tok = getattr(usage, "prompt_token_count", 0) or 0
                c_tok = getattr(usage, "candidates_token_count", 0) or 0
                self._get_telemetry().record_success(
                    "gemini",
                    (time.perf_counter() - t_call) * 1000,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                )

                # Check if the model wants to call functions
                candidate = response.candidates[0]
                parts = candidate.content.parts if candidate.content else []

                function_calls = [p for p in parts if p.function_call]
                text_parts = [p for p in parts if p.text]

                if not function_calls:
                    # Pure text response — add to history and stream it
                    full_text = "".join(p.text for p in text_parts)
                    self._history.append(
                        types.Content(role="model", parts=[types.Part.from_text(text=full_text)])
                    )
                    self._get_messages().append(NormalizedMessage(role="assistant", text=full_text))
                    self.last_provider_used = "gemini"
                    yield full_text
                    return

                # ── Handle function calls ──────────────────────────
                self._history.append(candidate.content)
                norm_calls: list[NormalizedToolCall] = []

                # Execute each function call and build function response parts
                fn_response_parts: list[types.Part] = []

                for idx, part in enumerate(function_calls):
                    fc = part.function_call
                    tool_name = fc.name
                    tool_args = dict(fc.args) if fc.args else {}
                    tc_id = f"gemini_tc_{idx}_{int(time.time() * 1000)}"
                    norm_calls.append(NormalizedToolCall(id=tc_id, name=tool_name, arguments=tool_args))

                    if get_tool(tool_name):
                        yield f"\n[Tool] Running tool: **{tool_name}**...\n"
                    result, _was_cached = self._execute_tool_dedup(tool_name, tool_args, turn_cache)

                    fn_response_parts.append(
                        types.Part.from_function_response(
                            name=tool_name,
                            response={"result": result},
                        )
                    )
                    self._get_messages().append(
                        NormalizedMessage(
                            role="tool",
                            text=str(result),
                            tool_call_id=tc_id,
                            tool_name=tool_name,
                        )
                    )

                self._get_messages().insert(
                    max(0, len(self._get_messages()) - len(function_calls)),
                    NormalizedMessage(role="assistant", tool_calls=norm_calls),
                )

                # Add function responses to history
                self._history.append(
                    types.Content(role="user", parts=fn_response_parts)
                )

                # Loop back — let the model process the tool results
        except Exception as exc:
            self._get_telemetry().record_failure("gemini", (time.perf_counter() - gemini_start) * 1000, str(exc))
            if config.GROQ_API_KEY:
                yield from self._stream_groq(user_text, exc, turn_cache=turn_cache)
            else:
                yield from self._stream_ollama(user_text, exc, turn_cache=turn_cache)

    def _generate_with_retries(self, gemini_tools: Any, tools_config: Any) -> Any:
        """Attempts Gemini call with retries & exponential backoff on transient errors (503, 429),
        falling back across a list of valid Gemini models."""
        import ui.terminal as terminal

        candidate_models = [self._model]
        for m in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
            if m not in candidate_models:
                candidate_models.append(m)

        last_exception = None

        for model_name in candidate_models:
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    return self._client.models.generate_content(
                        model=model_name,
                        contents=self._history,
                        config=types.GenerateContentConfig(
                            system_instruction=self._system_instruction,
                            tools=gemini_tools,
                            tool_config=tools_config,
                            temperature=0.7,
                            max_output_tokens=8192,
                        ),
                    )
                except Exception as exc:
                    last_exception = exc
                    err_str = str(exc)
                    is_quota = any(q in err_str.lower() for q in ["quota", "exceeded", "free_tier"])
                    is_transient = not is_quota and any(
                        keyword in err_str
                        for keyword in ["503", "UNAVAILABLE", "429", "high demand", "overloaded"]
                    )
                    if is_transient and attempt < max_retries - 1:
                        backoff = 1.5 * (attempt + 1)
                        terminal.print_warning(
                            f"Gemini API experiencing high demand (attempt {attempt+1}/{max_retries}). Retrying in {backoff:.1f}s..."
                        )
                        time.sleep(backoff)
                    else:
                        break  # Try next model in fallback list or fall back to Groq

        raise last_exception  # If all models fail, raise to trigger Groq/Ollama fallback

    def _build_openai_messages(self) -> list[dict[str, Any]]:
        """Convert normalized history (or Gemini fallback history) to OpenAI-compatible messages."""
        messages: list[dict[str, Any]] = [{"role": "system", "content": self._system_instruction}]
        norm = self._get_messages()
        if norm:
            for msg in norm:
                if msg.role == "user":
                    if msg.text.strip():
                        messages.append({"role": "user", "content": msg.text})
                elif msg.role == "assistant":
                    if msg.tool_calls:
                        messages.append({
                            "role": "assistant",
                            "content": msg.text or "",
                            "tool_calls": [
                                {
                                    "id": tc.id,
                                    "type": "function",
                                    "function": {
                                        "name": tc.name,
                                        "arguments": json.dumps(tc.arguments),
                                    },
                                }
                                for tc in msg.tool_calls
                            ],
                        })
                    elif msg.text.strip():
                        messages.append({"role": "assistant", "content": msg.text})
                elif msg.role == "tool":
                    entry: dict[str, Any] = {
                        "role": "tool",
                        "name": msg.tool_name or "",
                        "content": msg.text,
                    }
                    if msg.tool_call_id:
                        entry["tool_call_id"] = msg.tool_call_id
                    messages.append(entry)
            return messages

        for content in self._history:
            role = "assistant" if content.role == "model" else "user"
            text = ""
            for part in content.parts:
                if part.text:
                    text += part.text
                elif part.function_call:
                    text += f"\n[Request Tool Execution: {part.function_call.name}]"
                elif part.function_response:
                    text += f"\n[Tool Output: {part.function_response.response.get('result', '')}]"
            if text.strip():
                messages.append({"role": role, "content": text})
        return messages

    def _run_openai_tool_loop(
        self,
        messages: list[dict[str, Any]],
        request_fn: Any,
        max_rounds: int = 6,
        provider_name: str = "openai",
        turn_cache: dict[str, str] | None = None,
    ) -> Generator[str, None, None]:
        """Run a multi-turn OpenAI-compatible tool-calling loop with dedup & telemetry."""
        openai_tools = get_openai_tool_declarations()
        cache = turn_cache if turn_cache is not None else {}

        for _ in range(max_rounds):
            t_call = time.perf_counter()
            data = request_fn(messages, openai_tools)
            latency_ms = (time.perf_counter() - t_call) * 1000

            usage = data.get("usage") or {}
            p_tok = usage.get("prompt_tokens") or data.get("prompt_eval_count") or 0
            c_tok = usage.get("completion_tokens") or data.get("eval_count") or 0
            self._get_telemetry().record_success(
                provider_name, latency_ms, prompt_tokens=p_tok, completion_tokens=c_tok
            )

            if "choices" in data:
                msg = data["choices"][0].get("message", {})
            else:
                msg = data.get("message", {})

            tool_calls = msg.get("tool_calls") or []
            content = msg.get("content") or ""

            if not tool_calls:
                if content:
                    self._history.append(
                        types.Content(role="model", parts=[types.Part.from_text(text=content)])
                    )
                    self._get_messages().append(NormalizedMessage(role="assistant", text=content))
                    yield content
                return

            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": tool_calls,
            })
            norm_calls: list[NormalizedToolCall] = []

            for idx, tc in enumerate(tool_calls):
                fn_info = tc.get("function", {})
                tool_name = fn_info.get("name", "")
                raw_args = fn_info.get("arguments", {})
                if isinstance(raw_args, str):
                    try:
                        tool_args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        tool_args = {}
                elif isinstance(raw_args, dict):
                    tool_args = raw_args
                else:
                    tool_args = {}

                tc_id = tc.get("id") or f"{provider_name}_tc_{idx}"
                norm_calls.append(NormalizedToolCall(id=tc_id, name=tool_name, arguments=tool_args))

                if get_tool(tool_name):
                    yield f"\n[Tool] Running tool: **{tool_name}**...\n"
                result, _was_cached = self._execute_tool_dedup(tool_name, tool_args, cache)

                tool_msg: dict[str, Any] = {
                    "role": "tool",
                    "name": tool_name,
                    "content": str(result),
                }
                if tc.get("id"):
                    tool_msg["tool_call_id"] = tc["id"]
                messages.append(tool_msg)

            self._get_messages().append(NormalizedMessage(role="assistant", text=content, tool_calls=norm_calls))
            for tc_item, m_item in zip(norm_calls, messages[-len(norm_calls):]):
                self._get_messages().append(
                    NormalizedMessage(
                        role="tool",
                        text=m_item["content"],
                        tool_call_id=tc_item.id,
                        tool_name=tc_item.name,
                    )
                )

    def _stream_groq(
        self,
        user_text: str,
        original_exc: Exception,
        turn_cache: dict[str, str] | None = None,
    ) -> Generator[str, None, None]:
        """Fall back to Groq Cloud Backup with full tool-calling support."""
        import ui.terminal as terminal
        terminal.print_warning(
            f"Gemini primary failed ({original_exc}). Falling back to Groq Cloud Backup..."
        )

        messages = self._build_openai_messages()
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {config.GROQ_API_KEY}",
            "Content-Type": "application/json",
        }
        candidate_models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]

        for groq_model in candidate_models:
            t_start = time.perf_counter()
            try:
                def _call_groq(msgs: list[dict[str, Any]], tools_list: list[dict]) -> dict[str, Any]:
                    payload: dict[str, Any] = {
                        "model": groq_model,
                        "messages": msgs,
                        "stream": False,
                    }
                    if tools_list:
                        payload["tools"] = tools_list
                        payload["tool_choice"] = "auto"
                    r = requests.post(url, headers=headers, json=payload, timeout=20)
                    if r.status_code != 200:
                        raise RuntimeError(f"Groq HTTP {r.status_code}: {r.text[:200]}")
                    return r.json()

                self.last_provider_used = "groq"
                yield from self._run_openai_tool_loop(
                    messages,
                    _call_groq,
                    provider_name="groq",
                    turn_cache=turn_cache,
                )
                return
            except Exception as net_err:
                self._get_telemetry().record_failure("groq", (time.perf_counter() - t_start) * 1000, str(net_err))
                terminal.print_warning(f"Groq model {groq_model} error: {net_err}")

        terminal.print_warning("All Groq models failed. Falling back to local Ollama...")
        yield from self._stream_ollama(user_text, original_exc, turn_cache=turn_cache)

    def _try_ollama_once(self, turn_cache: dict[str, str] | None = None) -> Generator[str, None, None]:
        """Run a single local Ollama turn; raises on failure so caller can fail over."""
        messages = self._build_openai_messages()
        url = f"{config.OLLAMA_BASE_URL.rstrip('/')}/api/chat"

        def _call_ollama(msgs: list[dict[str, Any]], tools_list: list[dict]) -> dict[str, Any]:
            payload: dict[str, Any] = {
                "model": config.OLLAMA_MODEL,
                "messages": msgs,
                "stream": False,
            }
            if tools_list:
                payload["tools"] = tools_list
            r = requests.post(url, json=payload, timeout=20)
            if r.status_code != 200:
                raise RuntimeError(f"Ollama HTTP {r.status_code}: {r.text[:200]}")
            return r.json()

        yield from self._run_openai_tool_loop(
            messages,
            _call_ollama,
            provider_name="ollama",
            turn_cache=turn_cache,
        )

    def _stream_ollama(
        self,
        user_text: str,
        original_exc: Exception,
        turn_cache: dict[str, str] | None = None,
    ) -> Generator[str, None, None]:
        """Fall back to local Ollama instance with tool-calling support."""
        import ui.terminal as terminal
        terminal.print_warning(
            f"Falling back to local model: {config.OLLAMA_MODEL}..."
        )

        t_start = time.perf_counter()
        try:
            self.last_provider_used = "ollama"
            yield from self._try_ollama_once(turn_cache=turn_cache)
        except Exception as e:
            self._get_telemetry().record_failure("ollama", (time.perf_counter() - t_start) * 1000, str(e))
            primary_err = str(original_exc).strip()[:240]
            yield (
                f"\n[!] Cloud LLM error: {primary_err}\n"
                f"[!] Local backup (Ollama) also failed: {e}\n"
            )

    def reset_history(self) -> None:
        """Clear the conversation history."""
        self._history.clear()
        self._get_messages().clear()

    def update_system_instruction(self, instruction: str) -> None:
        """Update the system instruction (e.g. after a mode switch)."""
        self._system_instruction = instruction

    @property
    def history_length(self) -> int:
        return max(len(self._history), len(self._get_messages()))

    def trim_history(self, keep_last: int = 20) -> None:
        """Keep only the most recent messages to manage context window."""
        if len(self._history) > keep_last:
            self._history = self._history[-keep_last:]
        msgs = self._get_messages()
        if len(msgs) > keep_last:
            self._messages = msgs[-keep_last:]

    def inject_history(self, role: str, text: str) -> None:
        """Inject a historical message into the conversation context.
        Used to restore saved conversations on startup."""
        gemini_role = "model" if role in ("assistant", "model") else "user"
        norm_role = "assistant" if role in ("assistant", "model") else "user"
        self._history.append(
            types.Content(role=gemini_role, parts=[types.Part.from_text(text=text)])
        )
        self._get_messages().append(NormalizedMessage(role=norm_role, text=text))

    def get_telemetry(self) -> dict[str, Any]:
        """Return per-provider latency, token usage, daily spend, and failure telemetry."""
        tel = self._get_telemetry()
        return {
            "last_provider_used": getattr(self, "last_provider_used", "gemini"),
            "daily_cloud_tokens": tel.get_daily_cloud_tokens(),
            "daily_token_cap": getattr(config, "DAILY_TOKEN_CAP", 0),
            "providers": tel.snapshot(),
        }
