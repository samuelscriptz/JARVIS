# 🤖 J.A.R.V.I.S. (Just A Rather Very Intelligent System)

> **Next-Generation Holographic AI Desktop Assistant & Command Interface**

J.A.R.V.I.S. is an intelligent personal AI assistant equipped with an Electron holographic desktop interface, real-time voice interaction, tool execution, persistent vector/local memory, and a dual-engine architecture (Gemini AI with Groq & local Ollama fallbacks).

---

## ⚡ Quick Start: Running JARVIS with Electron

To launch the desktop interface:

```bash
# 1. Install Node.js dependencies (if not already done)
npm install

# 2. Launch the Electron app
npm start
```

> **Note**: `electron/main.js` automatically detects if the Python API server (`api_server.py` on port `8899`) is online. If not running, it automatically spawns the Python backend in the background and shuts it down cleanly when you close the window.

### Alternative / Manual Start (Two Terminals)

If you prefer to run the backend and frontend separately for debugging:

**Terminal 1 (Backend API Server):**
```bash
python api_server.py
```

**Terminal 2 (Electron Frontend):**
```bash
npm start
# or
npx electron .
```

---

## 💻 Terminal / CLI Mode

If you want to run J.A.R.V.I.S. directly in your terminal without the Electron GUI:

```bash
python main.py
```

In terminal mode, you can interact with text or voice, and use slash-commands like:
- `/help` - Show command help
- `/mode <name>` - Switch mode (`normal`, `developer`, `focus`, `research`, `voice`, `ambient`)
- `/memory` - Inspect stored memory
- `/status` - Show subsystem status HUD
- `/reset` - Clear active context
- `/quit` - Exit

---

## 🛠️ Prerequisites & Installation

### 1. Python Environment
Requires Python 3.10+:
```bash
pip install -r requirements.txt
```

### 2. Node.js Environment
Requires Node.js 18+:
```bash
npm install
```

*(Optional)* If Electron fails to download via standard npm on your network, use the offline setup script:
```bash
python setup_electron.py
# or
node setup_electron.js
```

### 3. Environment Variables (`.env`)
Create or edit `.env` in the project root:

```env
# ── Core AI Model (Required) ──
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.5-flash

# ── Backup LLMs (Optional) ──
GROQ_API_KEY=your_groq_api_key_here
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3

# ── Web Search (Optional) ──
TAVILY_API_KEY=your_tavily_api_key_here

# ── Voice & Wake Word (Optional) ──
ELEVENLABS_API_KEY=your_elevenlabs_key_here
PICOVOICE_ACCESS_KEY=your_picovoice_key_here

# ── Memory (Optional) ──
QDRANT_URL=
QDRANT_API_KEY=

# ── Integrations (Optional) ──
GITHUB_TOKEN=
HOME_ASSISTANT_URL=
HOME_ASSISTANT_TOKEN=
```

---

## 📁 Project Architecture

```
JARVIS/
├── api_server.py         # FastAPI SSE + REST server (Port 8899)
├── main.py               # Terminal CLI interactive HUD loop
├── config.py             # Global configuration manager & .env loader
├── requirements.txt      # Python dependencies
├── package.json          # Node & Electron scripts and dependencies
│
├── electron/             # Holographic Desktop GUI
│   ├── main.js           # Electron main process (lifecycle & backend spawner)
│   ├── preload.js        # IPC secure bridge
│   ├── renderer.js       # UI logic, audio visualizer, chat streams
│   ├── index.html        # Holographic HUD layout
│   └── styles.css        # Futuristic cyberpunk theme styling
│
├── core/                 # Core Brain
│   ├── orchestrator.py   # Multi-tool agent dispatcher & conversation routing
│   └── modes.py          # Operating modes (Developer, Research, Voice, etc.)
│
├── tools/                # Autonomous Capabilities
│   ├── desktop.py        # App automation, window controls, typing, email drafting
│   ├── files.py          # Workspace file search, read, write
│   ├── github.py         # Repositories, issues, PR management
│   ├── search.py         # Live web search via Tavily
│   ├── smarthome.py      # Home Assistant IoT automation
│   ├── system.py         # Process monitoring, CPU/RAM, battery stats
│   └── tasks.py          # Background task scheduler
│
├── voice/                # Audio Subsystems
│   ├── stt.py            # Speech-to-text listener
│   ├── tts.py            # Text-to-speech generator (pyttsx3 / ElevenLabs)
│   └── wake_word.py      # Picovoice "Jarvis" hotword trigger
│
├── memory/               # Context & Memory Stores
│   ├── local_memory.py   # JSON-backed persistent memory
│   └── vector_memory.py  # Qdrant semantic vector search
│
└── workspace/            # Safe directory for file operations & tool sandboxing
```

---

## 🔧 Subsystems & Features

- **Holographic HUD & Safety Guardrails**: Real-time reactive audio visualizer, telemetry cards (CPU, RAM, Battery, Samsung Companion), chat history, and inline **Approve / Deny** cards for `confirm-required` and `destructive` tools.
- **Multi-Provider AI & Local-First Routing**: Routes simple queries to local Ollama (`ProviderRouter`) and falls back Gemini → Groq → Ollama with full tool calling, normalized cross-provider history, and per-provider telemetry (`/api/llm/telemetry`).
- **Memory & RAG**: Separates profile/preferences, episodic events, and chunked document knowledge (`memory/rag.py`) with deterministic `uuid5` Qdrant upserts and automatic query-time retrieval.
- **MCP Client Bridge**: Configure external stdio MCP servers in `mcp_servers.json` (see `mcp_servers.example.json`) to dynamically register `mcp_<server>_<tool>` tools.
- **Autonomous Executive Daemon**: Monitors prioritized tasks, RAM/battery health, and configured lead workspaces (`JARVIS_LEAD_WORKSPACES`), streaming live alerts and executive briefings (`/api/autonomous/briefing`).
- **24/7 Samsung Android Companion**: Kotlin app (`android-companion/`) with animated Orb Control Center, `24/7` Foreground Service + Master On/Off toggle, `BiometricPrompt` auth requests, QR pairing, and Tailscale/LAN ECDSA challenge-response security.
- **Hand Gesture Recognition & Control (`gesture_engine/`)**: Local CPU-friendly MediaPipe `HandLandmarker` + OpenCV control with 1€ Filter cursor smoothing, M-of-N temporal hysteresis, edge-trigger latching, pinch-slip freeze, lazy WebSocket camera preview (`/ws/gesture/preview`), SSE event streaming (`/api/gesture/stream`), and voice tool control (`tools/gesture.py`).

### 🖐️ Gesture Mappings

| Gesture | Action |
|---|---|
| Open Palm | Pause/resume gesture interaction |
| Closed Fist | Stop cursor control & pause |
| Thumbs Up | Approve pending tool confirmation |
| Thumbs Down | Deny pending tool confirmation |
| Index Finger Up | Toggle hand cursor movement |
| Pinch (Thumb + Index) | Left mouse click (when cursor is on) |
| Peace Sign | Activate J.A.R.V.I.S. voice listening |
| OK Sign | Save desktop screenshot to `workspace/screenshots/` |
| Rock Sign | Toggle gesture mode |

> **Note:** Settings persist under `settings.json["gesture_control"]`. Because `mediapipe`/`opencv-contrib-python` can be large, they are loaded automatically from `.gesture_deps/` if installed on `D:` via `--target D:\Projects\JARVIS\.gesture_deps`.

## 🧪 Testing

```bash
py -3.13 -m unittest discover -s tests -v
node tests/test_wake_dsp.js
```
