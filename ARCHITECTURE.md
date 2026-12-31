# J.A.R.V.I.S. — System Architecture

## 1. High-Level Overview

J.A.R.V.I.S. is a modular personal AI assistant and autonomous agent combining:
- **Presentation**: Electron holographic desktop UI (`electron/`) + Kotlin Android Companion (`android-companion/`) + CLI (`main.py`).
- **API Layer**: FastAPI server (`api_server.py`, `api/devices.py`) providing SSE streaming, REST endpoints, and authenticated WebSockets (`/ws/devices/{id}`).
- **Orchestration & Modes**: `Orchestrator` (`core/orchestrator.py`) + `ModeManager` (`core/modes.py`).
- **AI Routing & Telemetry**: `LLMProvider` (`llm/base.py`), `ProviderRouter` (`llm/router.py`), and `GeminiClient` (`llm/gemini_client.py`) supporting Gemini → Groq → local Ollama with normalized history and turn-scoped tool deduplication.
- **Memory & RAG**: `LocalMemory` (`memory/local_memory.py`), `VectorMemory` (`memory/vector_memory.py`), and `memory/rag.py` (overlapping chunking, `uuid5` deterministic Qdrant upserts, automatic query-time prompt injection).
- **Autonomous Engine**: `AutonomousEngine` (`core/autonomous_engine.py`) running event-driven and interval checks with duplicate suppression, severity levels, Windows toasts, and SSE notifications.
- **Tools & MCP**: Risk-classified tool registry (`tools/base.py`) with server-side confirmation (`safe`, `confirm-required`, `destructive`), JSONL audit logging (`workspace/tool_audit.jsonl`), and stdio JSON-RPC 2.0 MCP client bridge (`mcp/`).
- **Android Companion Security**: Windows DPAPI desktop secrets + AndroidKeyStore ECDSA P-256 keys, one-time pairing codes, challenge-response nonces with anti-replay & rate limiting (`services/device_security.py`), `BiometricPrompt` in-app auth, and Tailscale/LAN remote Bearer session tokens.

## 2. Running Tests

```powershell
cd d:\Projects\JARVIS
python -m unittest discover -s tests -v
node --check electron/main.js
node --check electron/renderer.js
```

## 3. Android Companion Connectivity (24/7)

1. Install **Tailscale** on both your Windows laptop and Samsung Android phone (recommended for secure 5G + Wi-Fi access without exposing LAN ports).
2. Start J.A.R.V.I.S. on desktop (`npm start`), open the **Pair Phone** drawer (`📱`), and generate a QR code.
3. Open `android-companion/` in Android Studio, run on your phone, and tap **Scan QR from Laptop**.
4. Use the **24/7 Master Switch** in the app (or *Turn Off* on the persistent notification) to toggle the background service on/off cleanly.
