/**
 * J.A.R.V.I.S. Electron Renderer
 * Handles SSE chat streaming, voice synthesis (TTS), speech recognition (STT),
 * animated Arc Reactor telemetry, audio visualizer, wake word detection, and mode management.
 */

const API_BASE = window.jarvisAPI?.apiUrl || 'http://127.0.0.1:8899';
const DESKTOP_TOKEN = window.jarvisAPI?.desktopToken || '';

// Automatically attach the per-boot desktop Bearer token to all API_BASE requests
if (DESKTOP_TOKEN) {
  const _nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    if (url.startsWith(API_BASE)) {
      const headers = new Headers(init.headers || (typeof input !== 'string' && input.headers) || {});
      if (!headers.has('Authorization')) {
        headers.set('Authorization', `Bearer ${DESKTOP_TOKEN}`);
      }
      return _nativeFetch(input, { ...init, headers });
    }
    return _nativeFetch(input, init);
  };
}

// DOM Elements
const hudClock = document.getElementById('hudClock');
const minBtn = document.getElementById('minBtn');
const maxBtn = document.getElementById('maxBtn');
const closeBtn = document.getElementById('closeBtn');

const arcReactorCore = document.getElementById('arcReactorCore');
const systemStateText = document.getElementById('systemStateText');
const activeModeBadge = document.getElementById('activeModeBadge');
const modeGrid = document.getElementById('modeGrid');
const telemetryGrid = document.getElementById('telemetryGrid');

const chatFeed = document.getElementById('chatFeed');
const promptInput = document.getElementById('promptInput');
const sendBtn = document.getElementById('sendBtn');
const micBtn = document.getElementById('micBtn');
const resetBtn = document.getElementById('resetBtn');
const memoryBtn = document.getElementById('memoryBtn');

const memoryDrawer = document.getElementById('memoryDrawer');
const closeDrawerBtn = document.getElementById('closeDrawerBtn');
const memoryList = document.getElementById('memoryList');

const ttsToggle = document.getElementById('ttsToggle');
const voiceLoopToggle = document.getElementById('voiceLoopToggle');
const wakeWordToggle = document.getElementById('wakeWordToggle');
const doubleClapToggle = document.getElementById('doubleClapToggle');
const speedSlider = document.getElementById('speedSlider');
const speedValueLabel = document.getElementById('speedValue');
const visualizerCanvas = document.getElementById('audioVisualizer');
const visualizerCtx = visualizerCanvas.getContext('2d');

// State
let isGenerating = false;
let isListening = false;
let isSpeaking = false;
let speechSynth = window.speechSynthesis;
let jarvisVoice = null;
let currentSpeakingSpeed = 200; // Persisted speaking speed (pyttsx3 scale)

// Wake word & double-clap state
let wakeWordEnabled = true;
let doubleClapEnabled = true;
let wakeWordLoopActive = false;
let wakeWordRecorder = null;
let passiveAudioCtx = null;
let passiveAnalyser = null;
let passiveMonitorInterval = null;
let clipHasSpeech = false;
let lastWakeTriggerAt = 0;
const clapDetector = window.JarvisWakeDSP
  ? window.JarvisWakeDSP.createDoubleClapDetector({
      minGapMs: 150,
      maxGapMs: 650,
      minPeak: 0.22,
      minCrestFactor: 2.4,
      cooldownMs: 1500,
    })
  : null;

// ── Window Controls ──────────────────────────────────────────
if (window.jarvisAPI) {
  minBtn?.addEventListener('click', () => window.jarvisAPI.minimize());
  maxBtn?.addEventListener('click', () => window.jarvisAPI.maximize());
  closeBtn?.addEventListener('click', () => window.jarvisAPI.close());
}

// ── Settings Persistence ─────────────────────────────────────
async function loadSettings() {
  try {
    const res = await fetch(`${API_BASE}/api/settings`);
    if (res.ok) {
      const settings = await res.json();

      // Apply speaking speed
      if (settings.speaking_speed != null) {
        currentSpeakingSpeed = settings.speaking_speed;
        speedSlider.value = settings.speaking_speed;
        speedValueLabel.textContent = settings.speaking_speed;
      }

      // Apply toggle states
      if (settings.tts_enabled != null) {
        ttsToggle.checked = settings.tts_enabled;
      }
      if (settings.voice_loop_enabled != null) {
        voiceLoopToggle.checked = settings.voice_loop_enabled;
      }
      if (settings.wake_word_auto != null) {
        wakeWordEnabled = settings.wake_word_auto;
      }

      console.log('[Settings] Loaded:', settings);
    }
  } catch (err) {
    console.warn('[Settings] Could not load settings:', err);
  }
}

async function saveSettings(partial) {
  try {
    await fetch(`${API_BASE}/api/settings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(partial),
    });
  } catch (err) {
    console.warn('[Settings] Could not save settings:', err);
  }
}

// Speed slider events
speedSlider.addEventListener('input', () => {
  speedValueLabel.textContent = speedSlider.value;
});

speedSlider.addEventListener('change', () => {
  currentSpeakingSpeed = parseInt(speedSlider.value, 10);
  saveSettings({ speaking_speed: currentSpeakingSpeed });
});

// Persist toggle states on change
ttsToggle.addEventListener('change', () => {
  saveSettings({ tts_enabled: ttsToggle.checked });
});

voiceLoopToggle.addEventListener('change', () => {
  saveSettings({ voice_loop_enabled: voiceLoopToggle.checked });
});

// ── System Clock & Telemetry ─────────────────────────────────
function updateClock() {
  const now = new Date();
  hudClock.textContent = now.toLocaleDateString('en-US', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: true,
  }).toUpperCase() + ' // STARK OS SECURE';
}
setInterval(updateClock, 1000);
updateClock();

async function pollTelemetry() {
  try {
    const res = await fetch(`${API_BASE}/api/status`);
    if (res.ok) {
      const data = await res.json();
      updateTelemetryUI(data);
    }
  } catch (err) {
    console.warn('[Telemetry] Server unreachable:', err);
  }
}
setInterval(pollTelemetry, 6000);
pollTelemetry();

function updateTelemetryUI(data) {
  if (data.active_mode) {
    activeModeBadge.textContent = data.active_mode.label.toUpperCase();
    document.querySelectorAll('.mode-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.mode === data.active_mode.name);
    });
  }

  if (data.subsystems) {
    const subs = data.subsystems;
    const llmTel = data.llm_telemetry || {};
    const localOnly = Boolean(llmTel.local_only || data.llm_backend === 'ollama');
    const ollamaLabel = document.getElementById('label-ollama');
    const ollamaRow = document.getElementById('row-cloud-backup');
    if (localOnly) {
      if (ollamaLabel) ollamaLabel.textContent = `Ollama (${llmTel.model || 'qwen2.5:7b'})`;
      const modelReady = Boolean(data.ollama_model_ready ?? data.ollama_online);
      updatePill('pill-gemini', modelReady);
      const geminiPill = document.getElementById('pill-gemini');
      if (geminiPill) {
        if (modelReady) {
          geminiPill.title = `Local Ollama online with ${llmTel.model || 'qwen2.5:7b'}`;
        } else if (data.ollama_online) {
          geminiPill.title = `Ollama running, but ${llmTel.model || 'qwen2.5:7b'} not found (check OLLAMA_MODELS=D:\\JARVIS_Models\\ollama)`;
        } else {
          geminiPill.title = 'Ollama server offline (port 11434)';
        }
      }
      if (ollamaRow) {
        const pill = document.getElementById('pill-groq');
        if (pill) {
          pill.className = 'telemetry-pill offline';
          pill.innerHTML = `<span class="telemetry-dot"></span>LOCAL ONLY`;
          pill.title = 'Cloud LLMs disabled (Gemini & Groq off)';
        }
      }
    } else {
      if (ollamaLabel) ollamaLabel.textContent = 'Gemini 2.5 Flash';
      updatePill('pill-gemini', subs['Gemini LLM']);
      updatePill('pill-groq', subs['Groq Backup']);
    }
    updatePill('pill-tavily', subs['Web Search (Tavily)']);
    updatePill('pill-voice', true); // Local Kokoro TTS (am_adam)
    updatePill('pill-github', subs['GitHub']);
  }
}

function updatePill(id, isOnline) {
  const pill = document.getElementById(id);
  if (!pill) return;
  pill.className = `telemetry-pill ${isOnline ? 'online' : 'offline'}`;
  pill.innerHTML = `<span class="telemetry-dot"></span>${isOnline ? 'ONLINE' : 'OFFLINE'}`;
}

// ── Voice Synthesis (TTS) ────────────────────────────────────
function initVoiceEngine() {
  if (!speechSynth) return;

  function loadVoices() {
    const voices = speechSynth.getVoices();
    // Prioritize natural British or deep English male voices
    jarvisVoice =
      voices.find((v) => v.name.includes('David') || v.name.includes('George') || v.name.includes('Oliver') || v.name.includes('UK English Male') || v.name.includes('Natural')) ||
      voices.find((v) => v.lang.startsWith('en-GB')) ||
      voices.find((v) => v.lang.startsWith('en-US') && !v.name.includes('Zira')) ||
      voices[0];
    console.log('[Voice] Selected TTS Voice:', jarvisVoice?.name);
  }

  loadVoices();
  if (speechSynth.onvoiceschanged !== undefined) {
    speechSynth.onvoiceschanged = loadVoices;
  }
}
initVoiceEngine();

/**
 * Map pyttsx3-scale speed (120-280) to Web Speech API rate (0.6-1.6).
 * 200 (normal) maps to ~1.05 (the original hardcoded value).
 */
function speedToWebSpeechRate(speed) {
  // Linear mapping: 120 -> 0.6, 200 -> 1.05, 280 -> 1.5
  return 0.6 + ((speed - 120) / (280 - 120)) * (1.5 - 0.6);
}

let activeTtsAudio = null;
let activeTtsUrl = null;
let activeTtsAbort = null;
let ttsSeq = 0;
let liveSttWs = null;
let liveSttBusy = false;

function stopActiveSpeech() {
  ttsSeq += 1;
  if (activeTtsAbort) {
    try { activeTtsAbort.abort(); } catch (e) { /* ignore */ }
    activeTtsAbort = null;
  }
  if (activeTtsAudio) {
    try {
      activeTtsAudio.onended = null;
      activeTtsAudio.onerror = null;
      activeTtsAudio.pause();
      activeTtsAudio.src = '';
    } catch (e) { /* ignore */ }
    activeTtsAudio = null;
  }
  if (activeTtsUrl) {
    try { URL.revokeObjectURL(activeTtsUrl); } catch (e) { /* ignore */ }
    activeTtsUrl = null;
  }
  if (speechSynth) {
    try { speechSynth.cancel(); } catch (e) { /* ignore */ }
  }
}

async function speakText(text) {
  if (!ttsToggle.checked && !voiceLoopToggle.checked) return;

  stopActiveSpeech();
  const mySeq = ttsSeq;

  // Strip code blocks and markdown symbols for natural vocalization
  let cleanText = text
    .replace(/```[\s\S]*?```/g, 'Code block omitted.')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/[*_~#>[\]]/g, '')
    .replace(/\[Tool:.*?\]/g, '')
    .trim();

  if (!cleanText) return;

  const rate = speedToWebSpeechRate(currentSpeakingSpeed);
  isSpeaking = true;
  setReactorState('speaking');
  stopWakeWordLoop();

  const controller = new AbortController();
  activeTtsAbort = controller;

  const finishSpeech = () => {
    if (mySeq !== ttsSeq) return;
    isSpeaking = false;
    setReactorState('ready');
    if (voiceLoopToggle.checked && !isGenerating) {
      setTimeout(startVoiceListening, 450);
    } else {
      startWakeWordLoop();
    }
  };

  // 1. Primary: Local Kokoro ONNX neural voice (am_adam)
  let kokoroFailed = false;
  try {
    const res = await fetch(`${API_BASE}/api/tts`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: cleanText, voice: 'am_adam', speed: rate }),
      signal: controller.signal,
    });
    if (mySeq !== ttsSeq) return;
    if (res.ok) {
      const wavBlob = await res.blob();
      if (mySeq !== ttsSeq) return;
      const url = URL.createObjectURL(wavBlob);
      const audio = new Audio(url);
      activeTtsAudio = audio;
      activeTtsUrl = url;
      if (activeTtsAbort === controller) activeTtsAbort = null;

      const finishAudio = () => {
        if (activeTtsAudio === audio) {
          activeTtsAudio = null;
        }
        if (activeTtsUrl === url) {
          URL.revokeObjectURL(url);
          activeTtsUrl = null;
        }
        finishSpeech();
      };

      audio.onended = finishAudio;
      audio.onerror = finishAudio;
      await audio.play();
      return;
    }
    kokoroFailed = true;
    console.warn(`[TTS] Local Kokoro HTTP ${res.status}; falling back to Web Speech.`);
  } catch (err) {
    if (err?.name === 'AbortError' || mySeq !== ttsSeq) {
      return;
    }
    kokoroFailed = true;
    console.warn('[TTS] Local Kokoro unavailable, falling back to Web Speech:', err);
  } finally {
    if (activeTtsAbort === controller) activeTtsAbort = null;
  }

  if (!kokoroFailed || mySeq !== ttsSeq) return;

  // 2. Emergency fallback: Web Speech API (only if Kokoro actually failed & request is still current)
  if (!speechSynth) {
    finishSpeech();
    return;
  }

  try { speechSynth.cancel(); } catch (e) { /* ignore */ }
  if (mySeq !== ttsSeq) return;

  const utterance = new SpeechSynthesisUtterance(cleanText);
  if (jarvisVoice) utterance.voice = jarvisVoice;
  utterance.rate = rate;
  utterance.pitch = 0.95;

  utterance.onstart = () => {
    if (mySeq !== ttsSeq) {
      try { speechSynth.cancel(); } catch (e) { /* ignore */ }
      return;
    }
    isSpeaking = true;
    setReactorState('speaking');
    stopWakeWordLoop();
  };

  utterance.onend = () => {
    finishSpeech();
  };

  utterance.onerror = (e) => {
    if (mySeq !== ttsSeq) return;
    console.warn('[Voice] Speech error:', e);
    isSpeaking = false;
    setReactorState('ready');
    startWakeWordLoop();
  };

  speechSynth.speak(utterance);
}

// ── Speech Recognition (STT via Backend) ─────────────────────
// Electron doesn't support the Web Speech API. Instead, record
// audio with MediaRecorder and POST it to the Python /api/stt endpoint.

let mediaRecorder = null;
let audioChunks = [];
let recordingStream = null;

// Silence detection state (adaptive noise-floor calibration + hangover endpointing)
let audioContext = null;
let silenceAnalyser = null;
let silenceCheckInterval = null;
let maxRecordingTimeout = null;
const MIN_SPEECH_RMS = 3.5;     // floor threshold on 0..100 normalized RMS scale
const SILENCE_DURATION = 2800;  // ms of continuous silence after speech to auto-stop
const MIN_SPEECH_MS = 450;      // minimum voiced duration before silence can trigger stop
const CALIBRATION_MS = 250;     // initial ambient noise-floor sampling window
const MAX_RECORDING_MS = 60000; // hard cap: 60 seconds

async function initMicStream() {
  if (recordingStream) return true;
  try {
    recordingStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    console.log('[STT] Microphone access granted.');
    return true;
  } catch (err) {
    console.error('[STT] Microphone access denied:', err);
    return false;
  }
}

/**
 * Start adaptive silence detection using Web Audio API.
 * Calibrates ambient noise floor first, then waits for a full hangover pause after speech.
 */
function startSilenceDetection() {
  if (!recordingStream) return;

  try {
    audioContext = new (window.AudioContext || window.webkitAudioContext)();
    const source = audioContext.createMediaStreamSource(recordingStream);
    silenceAnalyser = audioContext.createAnalyser();
    silenceAnalyser.fftSize = 512;
    source.connect(silenceAnalyser);
  } catch (err) {
    console.warn('[Silence] Could not create AudioContext:', err);
    return;
  }

  const dataArray = new Uint8Array(silenceAnalyser.fftSize);
  const startedAt = Date.now();
  let noiseSamples = [];
  let speechThreshold = MIN_SPEECH_RMS;
  let calibrated = false;
  let speechMs = 0;
  let silenceStart = null;

  silenceCheckInterval = setInterval(() => {
    if (!silenceAnalyser || !isListening) {
      clearInterval(silenceCheckInterval);
      return;
    }

    silenceAnalyser.getByteTimeDomainData(dataArray);

    // Calculate normalized RMS volume (0..100)
    let sum = 0;
    for (let i = 0; i < dataArray.length; i++) {
      const val = (dataArray[i] - 128) / 128;
      sum += val * val;
    }
    const rms = Math.sqrt(sum / dataArray.length) * 100;

    if (!calibrated) {
      noiseSamples.push(rms);
      if (Date.now() - startedAt >= CALIBRATION_MS) {
        const avgNoise = noiseSamples.reduce((a, b) => a + b, 0) / Math.max(1, noiseSamples.length);
        speechThreshold = Math.max(MIN_SPEECH_RMS, Math.min(18, avgNoise * 2.2));
        calibrated = true;
        console.log(`[Silence] Calibrated noiseFloor=${avgNoise.toFixed(2)}, threshold=${speechThreshold.toFixed(2)}`);
      }
      return;
    }

    if (rms > speechThreshold) {
      speechMs += 100;
      silenceStart = null;
    } else if (speechMs >= MIN_SPEECH_MS) {
      if (!silenceStart) {
        silenceStart = Date.now();
      } else if (Date.now() - silenceStart >= SILENCE_DURATION) {
        console.log('[Silence] Speech ended — auto-stopping recording.');
        stopSilenceDetection();
        stopVoiceListening();
      }
    }
  }, 100);
}

function stopSilenceDetection() {
  if (silenceCheckInterval) {
    clearInterval(silenceCheckInterval);
    silenceCheckInterval = null;
  }
  if (maxRecordingTimeout) {
    clearTimeout(maxRecordingTimeout);
    maxRecordingTimeout = null;
  }
  if (audioContext && audioContext.state !== 'closed') {
    try { audioContext.close(); } catch (e) { /* ignore */ }
  }
  audioContext = null;
  silenceAnalyser = null;
}

async function startVoiceListening() {
  if (isGenerating || isSpeaking) return;
  stopActiveSpeech();

  // Stop wake word loop when entering active manual/voice-loop listening
  stopWakeWordLoop();

  const hasAccess = await initMicStream();
  if (!hasAccess || !recordingStream) {
    console.warn('[STT] Cannot start: no microphone access.');
    return;
  }

  audioChunks = [];
  liveSttBusy = false;
  promptInput.value = '';
  promptInput.placeholder = 'Listening live... speak now';

  // Open local faster-whisper live transcription WebSocket
  try {
    const wsBase = API_BASE.replace(/^http/i, 'ws');
    const wsUrl = DESKTOP_TOKEN
      ? `${wsBase}/ws/stt/live?token=${encodeURIComponent(DESKTOP_TOKEN)}`
      : `${wsBase}/ws/stt/live`;
    liveSttWs = new WebSocket(wsUrl);
    liveSttWs.onmessage = (evt) => {
      liveSttBusy = false;
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === 'partial' && typeof msg.text === 'string' && msg.text.trim() && isListening) {
          promptInput.value = msg.text.trim();
          promptInput.style.height = 'auto';
          promptInput.style.height = Math.min(promptInput.scrollHeight, 120) + 'px';
        }
      } catch (e) { /* ignore */ }
    };
    liveSttWs.onerror = () => { liveSttBusy = false; };
  } catch (err) {
    console.warn('[STT] Live WS unavailable:', err);
    liveSttWs = null;
  }

  // Prefer webm/opus (Chrome/Electron default), fall back to wav
  const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
    ? 'audio/webm;codecs=opus'
    : (MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '');

  mediaRecorder = new MediaRecorder(recordingStream, mimeType ? { mimeType } : {});

  mediaRecorder.ondataavailable = (event) => {
    if (event.data.size > 0) {
      audioChunks.push(event.data);
      // Stream cumulative rolling audio snapshot for live partial transcript
      if (liveSttWs && liveSttWs.readyState === WebSocket.OPEN && !liveSttBusy) {
        liveSttBusy = true;
        const partialBlob = new Blob(audioChunks, { type: mediaRecorder.mimeType || 'audio/webm' });
        partialBlob.arrayBuffer().then((buf) => {
          if (liveSttWs && liveSttWs.readyState === WebSocket.OPEN) {
            liveSttWs.send(buf);
          } else {
            liveSttBusy = false;
          }
        }).catch(() => { liveSttBusy = false; });
      }
    }
  };

  mediaRecorder.onstop = async () => {
    isListening = false;
    micBtn.classList.remove('recording');
    stopSilenceDetection();
    if (liveSttWs) {
      try { liveSttWs.close(); } catch (e) { /* ignore */ }
      liveSttWs = null;
    }
    liveSttBusy = false;
    promptInput.placeholder = 'Ask J.A.R.V.I.S...';
    setReactorState('thinking');
    systemStateText.textContent = 'FINALIZING...';

    const audioBlob = new Blob(audioChunks, { type: mediaRecorder.mimeType || 'audio/webm' });

    if (audioBlob.size < 1000) {
      console.warn('[STT] Recording too short, ignoring.');
      setReactorState('ready');
      startWakeWordLoop();
      return;
    }

    try {
      const formData = new FormData();
      formData.append('audio', audioBlob, 'recording.webm');

      const res = await fetch(`${API_BASE}/api/stt`, {
        method: 'POST',
        body: formData,
      });

      if (res.ok) {
        const data = await res.json();
        const finalText = (data.success && data.text) ? data.text : promptInput.value.trim();
        if (finalText) {
          console.log('[STT] Final:', finalText);
          promptInput.value = finalText;
          handleSendMessage();
        } else {
          setReactorState('ready');
          startWakeWordLoop();
        }
      } else if (promptInput.value.trim()) {
        handleSendMessage();
      } else {
        setReactorState('ready');
        startWakeWordLoop();
      }
    } catch (err) {
      console.error('[STT] Upload failed:', err);
      setReactorState('ready');
      startWakeWordLoop();
    }
  };

  mediaRecorder.start(500);
  isListening = true;
  micBtn.classList.add('recording');
  setReactorState('listening');
  systemStateText.textContent = 'LISTENING LIVE...';
  console.log('[STT] Live recording started (500ms chunks)...');

  // Start silence detection for auto-stop
  startSilenceDetection();

  // Safety net: force-stop after MAX_RECORDING_MS
  maxRecordingTimeout = setTimeout(() => {
    if (isListening && mediaRecorder && mediaRecorder.state === 'recording') {
      console.log('[STT] Max recording duration reached — auto-stopping.');
      stopVoiceListening();
    }
  }, MAX_RECORDING_MS);
}

function stopVoiceListening() {
  stopSilenceDetection();
  if (mediaRecorder && mediaRecorder.state === 'recording') {
    mediaRecorder.stop();
    console.log('[STT] Recording stopped, sending to backend...');
  } else {
    isListening = false;
    micBtn.classList.remove('recording');
    setReactorState('ready');
    systemStateText.textContent = 'SYSTEM READY';
    startWakeWordLoop(); // Resume wake word when manually cancelling
  }
}

// ── Passive Wake Word ("Hey Jarvis") & Double-Clap Trigger ────
function startPassiveAudioMonitor() {
  if (!recordingStream || passiveMonitorInterval) return;

  try {
    passiveAudioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const src = passiveAudioCtx.createMediaStreamSource(recordingStream);
    passiveAnalyser = passiveAudioCtx.createAnalyser();
    passiveAnalyser.fftSize = 512;
    src.connect(passiveAnalyser);
  } catch (err) {
    console.warn('[Wake] Could not start passive audio monitor:', err);
    return;
  }

  const buf = new Uint8Array(passiveAnalyser.fftSize);
  passiveMonitorInterval = setInterval(() => {
    if (!passiveAnalyser || !wakeWordLoopActive) return;

    const gated = isListening || isSpeaking || isGenerating || (Date.now() - lastWakeTriggerAt < 1500);
    passiveAnalyser.getByteTimeDomainData(buf);

    if (!gated && window.JarvisWakeDSP) {
      const metrics = window.JarvisWakeDSP.computeFrameMetrics(buf);
      if (metrics.rms * 100 > 3.5) {
        clipHasSpeech = true;
      }
      if (doubleClapEnabled && clapDetector && clapDetector.processFrame(buf, Date.now(), { gated: false })) {
        console.log('[Clap] Double clap detected! Activating listening...');
        lastWakeTriggerAt = Date.now();
        stopWakeWordLoop();
        startVoiceListening();
      }
    } else if (clapDetector) {
      clapDetector.processFrame(buf, Date.now(), { gated: true });
    }
  }, 20);
}

function stopPassiveAudioMonitor() {
  if (passiveMonitorInterval) {
    clearInterval(passiveMonitorInterval);
    passiveMonitorInterval = null;
  }
  if (passiveAudioCtx && passiveAudioCtx.state !== 'closed') {
    try { passiveAudioCtx.close(); } catch (e) { /* ignore */ }
  }
  passiveAudioCtx = null;
  passiveAnalyser = null;
  if (clapDetector) clapDetector.reset();
}

async function startWakeWordLoop() {
  // Guards: don't start if both triggers disabled, already active, or busy
  if (!wakeWordEnabled && !doubleClapEnabled) return;
  if (wakeWordLoopActive) return;
  if (isListening || isSpeaking || isGenerating) return;

  const hasAccess = await initMicStream();
  if (!hasAccess || !recordingStream) return;

  wakeWordLoopActive = true;
  startPassiveAudioMonitor();
  console.log('[Wake] Passive listening started (Hey Jarvis + Double Clap)...');

  if (wakeWordEnabled) {
    runWakeWordCycle();
  }
}

function stopWakeWordLoop() {
  if (!wakeWordLoopActive) return;
  wakeWordLoopActive = false;
  stopPassiveAudioMonitor();

  // Stop any active wake word recording
  if (wakeWordRecorder && wakeWordRecorder.state === 'recording') {
    try {
      wakeWordRecorder.stop();
    } catch (e) { /* ignore */ }
  }
  wakeWordRecorder = null;
  console.log('[Wake] Passive listening stopped.');
}

function runWakeWordCycle() {
  if (!wakeWordLoopActive || !wakeWordEnabled) return;
  if (isListening || isSpeaking || isGenerating || (Date.now() - lastWakeTriggerAt < 1500)) {
    setTimeout(runWakeWordCycle, 600);
    return;
  }

  const chunks = [];
  clipHasSpeech = false;

  const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
    ? 'audio/webm;codecs=opus'
    : (MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '');

  try {
    wakeWordRecorder = new MediaRecorder(recordingStream, mimeType ? { mimeType } : {});
  } catch (err) {
    console.warn('[WakeWord] Could not create recorder:', err);
    return;
  }

  wakeWordRecorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data);
  };

  wakeWordRecorder.onstop = async () => {
    if (!wakeWordLoopActive || !wakeWordEnabled) return;

    const hadSpeech = clipHasSpeech;
    const blob = new Blob(chunks, { type: wakeWordRecorder.mimeType || 'audio/webm' });

    // Energy gate: skip HTTP upload completely during silence
    if (!hadSpeech || blob.size < 500) {
      setTimeout(runWakeWordCycle, 80);
      return;
    }

    try {
      const formData = new FormData();
      formData.append('audio', blob, 'wake.webm');

      const res = await fetch(`${API_BASE}/api/wake-detect`, {
        method: 'POST',
        body: formData,
      });

      if (res.ok) {
        const data = await res.json();
        if (data.detected) {
          console.log(`[WakeWord] Detected "${data.text}"! Activating...`);
          lastWakeTriggerAt = Date.now();
          stopWakeWordLoop();
          startVoiceListening();
          return;
        }
      }
    } catch (err) {
      console.warn('[WakeWord] Detection request failed:', err);
    }

    if (wakeWordLoopActive && wakeWordEnabled) {
      setTimeout(runWakeWordCycle, 80);
    }
  };

  wakeWordRecorder.start();

  setTimeout(() => {
    if (wakeWordRecorder && wakeWordRecorder.state === 'recording') {
      try {
        wakeWordRecorder.stop();
      } catch (e) { /* ignore */ }
    }
  }, 2000);
}

// ── Arc Reactor State & Canvas Visualizer ─────────────────────
function setReactorState(state) {
  arcReactorCore.classList.remove('listening', 'thinking', 'speaking');
  if (state === 'listening') {
    arcReactorCore.classList.add('listening');
    systemStateText.textContent = 'LISTENING...';
  } else if (state === 'thinking') {
    arcReactorCore.classList.add('thinking');
    systemStateText.textContent = 'THINKING...';
  } else if (state === 'speaking') {
    arcReactorCore.classList.add('speaking');
    systemStateText.textContent = 'SPEAKING...';
  } else {
    systemStateText.textContent = 'SYSTEM READY';
  }
}

let visualizerPhase = 0;
function drawVisualizer() {
  const w = visualizerCanvas.width;
  const h = visualizerCanvas.height;
  visualizerCtx.clearRect(0, 0, w, h);

  const isActive = isSpeaking || isListening || isGenerating;
  const amplitude = isActive ? (isSpeaking ? 12 : 8) : 2;
  const freq = isActive ? 0.08 : 0.03;
  const speed = isActive ? 0.15 : 0.04;

  visualizerPhase += speed;

  visualizerCtx.beginPath();
  visualizerCtx.lineWidth = 2;
  visualizerCtx.strokeStyle = isListening ? '#f5b041' : '#00f0ff';

  for (let x = 0; x < w; x++) {
    const y = h / 2 + Math.sin(x * freq + visualizerPhase) * amplitude * Math.sin(x / w * Math.PI);
    if (x === 0) {
      visualizerCtx.moveTo(x, y);
    } else {
      visualizerCtx.lineTo(x, y);
    }
  }
  visualizerCtx.stroke();

  requestAnimationFrame(drawVisualizer);
}
drawVisualizer();

arcReactorCore.addEventListener('click', () => {
  if (isListening) {
    stopVoiceListening();
  } else {
    startVoiceListening();
  }
});

micBtn.addEventListener('click', () => {
  if (isListening) {
    stopVoiceListening();
  } else {
    startVoiceListening();
  }
});

// ── Smart Chat Scrolling ──────────────────────────────────────
function scrollToBottom(force = false) {
  const threshold = 100; // pixels from bottom to consider "near bottom"
  const isNearBottom = chatFeed.scrollHeight - chatFeed.scrollTop - chatFeed.clientHeight < threshold;

  if (force || isNearBottom) {
    chatFeed.scrollTo({
      top: chatFeed.scrollHeight,
      behavior: 'smooth',
    });
  }
}

// ── Chat Stream (SSE) ─────────────────────────────────────────
async function handleSendMessage() {
  const text = promptInput.value.trim();
  if (!text || isGenerating) return;

  promptInput.value = '';
  promptInput.style.height = 'auto';

  // Stop wake word when processing a command
  stopWakeWordLoop();

  // Append User message card — force scroll to bottom for user's own message
  appendUserMessage(text);
  setReactorState('thinking');
  isGenerating = true;
  sendBtn.disabled = true;

  // Create J.A.R.V.I.S. response card
  const { row, bubble } = createJarvisMessageRow();
  let fullResponseText = '';

  try {
    const response = await fetch(`${API_BASE}/api/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text }),
    });

    if (!response.ok) {
      throw new Error(`Server returned ${response.status}: ${response.statusText}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop(); // Keep partial chunk

      for (const block of lines) {
        if (block.startsWith('data: ')) {
          const jsonStr = block.replace('data: ', '').trim();
          if (!jsonStr) continue;

          try {
            const data = JSON.parse(jsonStr);

            if (data.type === 'chunk') {
              fullResponseText += data.text;
              bubble.innerHTML = marked.parse(fullResponseText);
              scrollToBottom(); // Smart scroll — only if near bottom
            } else if (data.type === 'tool') {
              const chip = document.createElement('div');
              chip.className = 'tool-chip';
              chip.innerHTML = `<span class="gear-icon">⚙️</span> Running Tool: <b>${escapeHtml(String(data.tool || ''))}</b>`;
              bubble.appendChild(chip);
              scrollToBottom();
            } else if (data.type === 'confirm_request') {
              const card = document.createElement('div');
              card.className = 'warning-chip';
              card.style.cssText = 'display:flex; flex-direction:column; gap:8px; padding:10px 12px; margin:8px 0; border:1px solid #f59e0b; border-radius:8px; background:rgba(245,158,11,0.08);';
              const riskLabel = escapeHtml((data.risk_level || 'confirm-required').toUpperCase());
              const argsPreview = escapeHtml(JSON.stringify(data.args || {}, null, 2));
              card.innerHTML = `
                <div style="font-weight:600; color:#fbbf24;">🛡️ ${riskLabel}: <code>${escapeHtml(String(data.tool || ''))}</code></div>
                <pre style="margin:0; font-size:11px; opacity:0.9; white-space:pre-wrap; word-break:break-word;">${argsPreview}</pre>
                <div style="display:flex; gap:8px;">
                  <button class="confirm-approve-btn" style="padding:4px 12px; border-radius:6px; border:none; background:#10b981; color:#fff; cursor:pointer; font-weight:600;">Approve</button>
                  <button class="confirm-deny-btn" style="padding:4px 12px; border-radius:6px; border:none; background:#ef4444; color:#fff; cursor:pointer; font-weight:600;">Deny</button>
                </div>
              `;
              const sendDecision = async (approved) => {
                card.querySelectorAll('button').forEach(b => (b.disabled = true));
                await fetch(`${API_BASE}/api/tools/confirm`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ request_id: data.request_id, approved }),
                });
                const statusNote = document.createElement('div');
                statusNote.style.fontSize = '12px';
                statusNote.textContent = approved ? '✅ Approved by user' : '❌ Denied by user';
                card.appendChild(statusNote);
              };
              card.querySelector('.confirm-approve-btn').onclick = () => sendDecision(true);
              card.querySelector('.confirm-deny-btn').onclick = () => sendDecision(false);
              bubble.appendChild(card);
              scrollToBottom(true);
            } else if (data.type === 'warning') {
              const chip = document.createElement('div');
              chip.className = 'warning-chip';
              chip.innerHTML = `<span>⚠️</span> ${escapeHtml(String(data.message || ''))}`;
              bubble.appendChild(chip);
              scrollToBottom();
            } else if (data.type === 'error') {
              bubble.innerHTML += `<div class="warning-chip" style="color: var(--coral); border-color: var(--coral);">❌ ${escapeHtml(String(data.error || ''))}</div>`;
            }
          } catch (e) {
            console.error('[SSE] Parse error:', e, jsonStr);
          }
        }
      }
    }

    // Add audio replay button
    if (fullResponseText.trim()) {
      const actions = document.createElement('div');
      actions.className = 'msg-actions';
      const replayBtn = document.createElement('button');
      replayBtn.className = 'audio-replay-btn';
      replayBtn.innerHTML = '🔊 Speak';
      replayBtn.onclick = () => speakText(fullResponseText);
      actions.appendChild(replayBtn);
      row.appendChild(actions);

      // Trigger automatic TTS
      speakText(fullResponseText);
    }
  } catch (err) {
    bubble.innerHTML = `<div class="warning-chip" style="color: var(--coral);">⚠️ Connection error: ${err.message}</div>`;
    setReactorState('ready');
  } finally {
    isGenerating = false;
    sendBtn.disabled = false;
    if (!isSpeaking) {
      setReactorState('ready');
      // Resume wake word after response completes (if TTS didn't fire)
      startWakeWordLoop();
    }
  }
}

function appendUserMessage(text) {
  const row = document.createElement('div');
  row.className = 'msg-row user';
  row.innerHTML = `
    <div class="msg-header">
      <span>YOU // OPERATOR</span>
    </div>
    <div class="msg-bubble">${escapeHtml(text)}</div>
  `;
  chatFeed.appendChild(row);
  scrollToBottom(true); // Force scroll for user's own message
}

function createJarvisMessageRow() {
  const row = document.createElement('div');
  row.className = 'msg-row jarvis';
  row.innerHTML = `
    <div class="msg-header">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>
      <span>J.A.R.V.I.S. // RESPONSE</span>
    </div>
    <div class="msg-bubble"><span style="color: var(--cyan);">Processing request...</span></div>
  `;
  chatFeed.appendChild(row);
  scrollToBottom();
  return { row, bubble: row.querySelector('.msg-bubble') };
}

function escapeHtml(str) {
  const p = document.createElement('p');
  p.textContent = str;
  return p.innerHTML;
}

// ── Event Listeners ───────────────────────────────────────────
sendBtn.addEventListener('click', handleSendMessage);

promptInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    handleSendMessage();
  }
});

// Auto-grow textarea
promptInput.addEventListener('input', () => {
  promptInput.style.height = 'auto';
  promptInput.style.height = Math.min(promptInput.scrollHeight, 120) + 'px';
});

// Wake-word & Double-Clap Toggles
wakeWordToggle?.addEventListener('change', () => {
  wakeWordEnabled = wakeWordToggle.checked;
  if (wakeWordEnabled || doubleClapEnabled) {
    if (wakeWordLoopActive && wakeWordEnabled) {
      runWakeWordCycle();
    } else {
      startWakeWordLoop();
    }
  } else {
    stopWakeWordLoop();
  }
});

doubleClapToggle?.addEventListener('change', () => {
  doubleClapEnabled = doubleClapToggle.checked;
  if (wakeWordEnabled || doubleClapEnabled) {
    startWakeWordLoop();
  } else {
    stopWakeWordLoop();
  }
});

// Quick action chips
document.querySelectorAll('.quick-chip').forEach((chip) => {
  chip.addEventListener('click', () => {
    promptInput.value = chip.dataset.query;
    handleSendMessage();
  });
});

// Mode Switching
modeGrid.addEventListener('click', async (e) => {
  const btn = e.target.closest('.mode-btn');
  if (!btn) return;
  const mode = btn.dataset.mode;

  try {
    const res = await fetch(`${API_BASE}/api/mode`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode }),
    });
    if (res.ok) {
      document.querySelectorAll('.mode-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      activeModeBadge.textContent = mode.toUpperCase();
      pollTelemetry();
    }
  } catch (err) {
    console.error('[Mode] Switch error:', err);
  }
});

// Reset Session
resetBtn.addEventListener('click', async () => {
  try {
    await fetch(`${API_BASE}/api/reset`, { method: 'POST' });
    chatFeed.innerHTML = `
      <div class="msg-row jarvis">
        <div class="msg-header"><span>J.A.R.V.I.S. // RESET</span></div>
        <div class="msg-bubble">Conversation buffer purged, Sir. Standing by for new instructions.</div>
      </div>
    `;
  } catch (err) {
    console.error('[Reset] Error:', err);
  }
});

// Memory Drawer
memoryBtn.addEventListener('click', async () => {
  document.getElementById('phoneDrawer')?.classList.remove('open');
  memoryDrawer.classList.add('open');
  await loadMemoryList();
});

closeDrawerBtn.addEventListener('click', () => {
  memoryDrawer.classList.remove('open');
});

// Android Companion Pairing Drawer
const phoneDrawer = document.getElementById('phoneDrawer');
const phonePairBtn = document.getElementById('phonePairBtn');
const closePhoneDrawerBtn = document.getElementById('closePhoneDrawerBtn');
const generatePairBtn = document.getElementById('generatePairBtn');
const copyPairTokenBtn = document.getElementById('copyPairTokenBtn');
const rowAndroid = document.getElementById('row-android');

async function openPhoneDrawer() {
  memoryDrawer?.classList.remove('open');
  phoneDrawer?.classList.add('open');
  await refreshPairedDevices();
}

phonePairBtn?.addEventListener('click', openPhoneDrawer);
rowAndroid?.addEventListener('click', openPhoneDrawer);
closePhoneDrawerBtn?.addEventListener('click', () => phoneDrawer?.classList.remove('open'));

async function initiatePhonePairing() {
  const box = document.getElementById('pairResultBox');
  const codeEl = document.getElementById('pairCodeText');
  const tokenEl = document.getElementById('pairTokenText');
  const serverEl = document.getElementById('pairServerText');
  const qrEl = document.getElementById('pairQrContainer');

  if (!generatePairBtn) return;
  generatePairBtn.disabled = true;
  generatePairBtn.textContent = 'Generating...';
  try {
    const res = await fetch(`${API_BASE}/api/devices/pair/initiate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (box) box.style.display = 'flex';
    if (codeEl) codeEl.textContent = data.pairing_code || '------';
    if (tokenEl) tokenEl.textContent = data.pairing_token || '';
    if (serverEl) {
      const net = data.network || {};
      const badge = net.tailscale_active ? ' (Tailscale)' : (net.lan_ip ? ' (Wi-Fi LAN)' : ' (Local)');
      serverEl.textContent = `${data.server_url || API_BASE}${badge}`;
    }

    if (qrEl) {
      qrEl.innerHTML = '';
      if (typeof qrcode === 'function' && data.qr_payload) {
        const qr = qrcode(0, 'M');
        qr.addData(data.qr_payload);
        qr.make();
        qrEl.innerHTML = qr.createImgTag(4, 2);
      } else {
        qrEl.innerHTML = '<span style="color:#111; font-size:11px;">QR unavailable offline — use Code &amp; Token below</span>';
      }
    }
  } catch (err) {
    if (qrEl) qrEl.innerHTML = `<span style="color:#ef4444; font-size:11px;">Pairing error: ${err.message}</span>`;
  } finally {
    generatePairBtn.disabled = false;
    generatePairBtn.textContent = 'Generate Pairing Code & QR';
  }
}

generatePairBtn?.addEventListener('click', initiatePhonePairing);

copyPairTokenBtn?.addEventListener('click', async () => {
  const token = document.getElementById('pairTokenText')?.textContent || '';
  if (!token) return;
  try {
    await navigator.clipboard.writeText(token);
    copyPairTokenBtn.textContent = 'Copied!';
    setTimeout(() => (copyPairTokenBtn.textContent = 'Copy'), 1500);
  } catch (err) {
    console.warn('[Pair] Clipboard copy failed:', err);
  }
});

async function refreshPairedDevices() {
  const listEl = document.getElementById('pairedDevicesList');
  if (!listEl) return;
  try {
    const res = await fetch(`${API_BASE}/api/devices`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const devices = Array.isArray(data.devices) ? data.devices : [];
    if (!devices.length) {
      listEl.innerHTML = '<div style="font-size:11px; color:var(--text-muted);">No paired Android devices yet.</div>';
      return;
    }
    listEl.innerHTML = '';
    devices.forEach((d) => {
      const card = document.createElement('div');
      card.style.cssText = 'padding:8px 10px; border-radius:8px; border:1px solid var(--border-subtle); background:rgba(255,255,255,0.03); display:flex; flex-direction:column; gap:6px;';
      const batt = d.battery_level !== null && d.battery_level !== undefined ? `${d.battery_level}%` : '--';
      card.innerHTML = `
        <div style="display:flex; justify-content:space-between; font-size:12px; font-weight:600;">
          <span>${escapeHtml(String(d.device_name || 'Android'))}</span>
          <span style="color:${d.connected ? '#10b981' : '#94a3b8'};">${d.connected ? 'ONLINE' : 'OFFLINE'} (${escapeHtml(String(batt))})</span>
        </div>
        <div style="display:flex; gap:6px;">
          <button class="dev-wake-btn" style="flex:1; padding:4px; border-radius:6px; border:1px solid var(--border-subtle); background:transparent; color:#fff; font-size:11px; cursor:pointer;">Wake</button>
          <button class="dev-ring-btn" style="flex:1; padding:4px; border-radius:6px; border:1px solid var(--border-subtle); background:transparent; color:#fff; font-size:11px; cursor:pointer;">Ring</button>
          <button class="dev-revoke-btn" style="padding:4px 8px; border-radius:6px; border:1px solid #ef4444; background:transparent; color:#ef4444; font-size:11px; cursor:pointer;">Revoke</button>
        </div>
      `;
      card.querySelector('.dev-wake-btn').onclick = () =>
        fetch(`${API_BASE}/api/devices/${d.device_id}/wake`, { method: 'POST' });
      card.querySelector('.dev-ring-btn').onclick = () =>
        fetch(`${API_BASE}/api/devices/${d.device_id}/actions`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'ring_find', params: {} }),
        });
      card.querySelector('.dev-revoke-btn').onclick = async () => {
        await fetch(`${API_BASE}/api/devices/${d.device_id}`, { method: 'DELETE' });
        await refreshPairedDevices();
      };
      listEl.appendChild(card);
    });
  } catch (err) {
    listEl.innerHTML = `<div style="color:var(--coral); font-size:11px;">Failed to load devices: ${err.message}</div>`;
  }
}

async function loadMemoryList() {
  memoryList.innerHTML = '<div style="font-size: 11px; color: var(--text-muted);">Fetching memory index...</div>';
  try {
    const res = await fetch(`${API_BASE}/api/memory`);
    if (res.ok) {
      const data = await res.json();
      renderMemoryCards(data.categories);
    }
  } catch (err) {
    memoryList.innerHTML = '<div style="color: var(--coral);">Failed to load memory store.</div>';
  }
}

function renderMemoryCards(categories) {
  memoryList.innerHTML = '';
  let count = 0;

  for (const [cat, entries] of Object.entries(categories || {})) {
    for (const [key, val] of Object.entries(entries || {})) {
      count++;
      const item = document.createElement('div');
      item.className = 'memory-item';
      item.innerHTML = `
        <div class="cat-tag">${escapeHtml(cat)}</div>
        <div class="key-title">${escapeHtml(key)}</div>
        <div class="val-text">${escapeHtml(String(val))}</div>
        <button class="delete-mem-btn" title="Forget Memory">🗑️</button>
      `;

      item.querySelector('.delete-mem-btn').addEventListener('click', async () => {
        await fetch(`${API_BASE}/api/memory`, {
          method: 'DELETE',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ category: cat, key }),
        });
        item.remove();
      });

      memoryList.appendChild(item);
    }
  }

  if (count === 0) {
    memoryList.innerHTML = '<div style="font-size: 12px; color: var(--text-muted); padding: 10px;">No persistent memories stored yet. Tell J.A.R.V.I.S. "Remember that..." to save context.</div>';
  }
}

// ── Initialization ────────────────────────────────────────────
// Load settings, restore chat history, check pending tasks, start wake word

async function restoreChatHistory() {
  try {
    const res = await fetch(`${API_BASE}/api/history`);
    if (!res.ok) return;

    const history = await res.json();
    if (!history || history.length === 0) return;

    // Clear the default welcome message
    chatFeed.innerHTML = '';

    for (const msg of history) {
      if (msg.role === 'user') {
        const row = document.createElement('div');
        row.className = 'msg-row user';
        row.innerHTML = `
          <div class="msg-header"><span>YOU // OPERATOR</span></div>
          <div class="msg-bubble">${escapeHtml(msg.text)}</div>
        `;
        chatFeed.appendChild(row);
      } else if (msg.role === 'assistant') {
        const row = document.createElement('div');
        row.className = 'msg-row jarvis';
        row.innerHTML = `
          <div class="msg-header">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>
            <span>J.A.R.V.I.S. // RESPONSE</span>
          </div>
          <div class="msg-bubble">${marked.parse(msg.text)}</div>
        `;
        chatFeed.appendChild(row);
      }
    }

    // Scroll to the bottom of restored history
    scrollToBottom(true);
    console.log(`[History] Restored ${history.length} messages from previous session.`);
  } catch (err) {
    console.warn('[History] Could not restore chat history:', err);
  }
}

async function refreshFloatingTodoHud() {
  const listEl = document.getElementById('todoHudList');
  const countEl = document.getElementById('todoHudCount');
  if (!listEl || !countEl) return;

  try {
    const res = await fetch(`${API_BASE}/api/tasks/pending`);
    if (!res.ok) return;
    const data = await res.json();
    const allPending = data.all_pending || [];
    const today = new Date().toISOString().split('T')[0];

    countEl.textContent = String(allPending.length);
    if (allPending.length === 0) {
      listEl.innerHTML = '<div class="todo-hud-empty">All clear, Sir.</div>';
      return;
    }

    listEl.innerHTML = '';
    allPending.slice(0, 8).forEach((t) => {
      const due = t.due_date || '';
      const isOverdue = due && due < today;
      const isToday = due && due === today;
      const item = document.createElement('div');
      item.className = `todo-hud-item${isOverdue ? ' overdue' : isToday ? ' today' : ''}`;
      item.title = 'Click to mark completed';
      item.innerHTML = `
        <span class="todo-hud-check">☐</span>
        <div>
          <div>${escapeHtml(String(t.title || ''))}</div>
          ${due ? `<span class="todo-hud-meta">${isOverdue ? 'OVERDUE · ' : isToday ? 'TODAY · ' : ''}${escapeHtml(due)}</span>` : ''}
        </div>
      `;
      item.addEventListener('click', async () => {
        try {
          await fetch(`${API_BASE}/api/tasks/complete`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title: t.title }),
          });
          await refreshFloatingTodoHud();
        } catch (err) {
          console.warn('[Tasks] Complete failed:', err);
        }
      });
      listEl.appendChild(item);
    });
  } catch (err) {
    console.warn('[Tasks] HUD refresh failed:', err);
  }
}

async function checkPendingTasks() {
  try {
    const res = await fetch(`${API_BASE}/api/tasks/pending`);
    if (!res.ok) return;

    const data = await res.json();
    const urgent = data.urgent || [];
    const allPending = data.all_pending || [];

    if (allPending.length === 0) return;

    // Build a task reminder message
    const today = new Date().toISOString().split('T')[0];
    let reminderText = '';

    if (urgent.length > 0) {
      reminderText += `⚠️ **Heads up — you got ${urgent.length} task${urgent.length > 1 ? 's' : ''} that need attention:**\n\n`;
      urgent.forEach((t, i) => {
        const overdue = t.due_date < today;
        const icon = overdue ? '🔴 OVERDUE' : '📅 Due today';
        reminderText += `${i + 1}. **${t.title}** — ${icon}\n`;
      });
    }

    if (allPending.length > urgent.length) {
      const remaining = allPending.length - urgent.length;
      reminderText += `\nPlus **${remaining}** more task${remaining > 1 ? 's' : ''} coming up later. Say "show my tasks" to see everything.`;
    }

    if (!reminderText) return;

    // Inject as a JARVIS boot message
    const row = document.createElement('div');
    row.className = 'msg-row jarvis';
    row.innerHTML = `
      <div class="msg-header">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>
        <span>J.A.R.V.I.S. // TASK REMINDER</span>
      </div>
      <div class="msg-bubble">${marked.parse(reminderText)}</div>
    `;

    // Add audio replay button
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const replayBtn = document.createElement('button');
    replayBtn.className = 'audio-replay-btn';
    replayBtn.innerHTML = '🔊 Speak';
    replayBtn.onclick = () => speakText(reminderText);
    actions.appendChild(replayBtn);
    row.appendChild(actions);

    chatFeed.appendChild(row);
    scrollToBottom(true);
    console.log(`[Tasks] Showed ${allPending.length} pending task(s) on boot.`);

    // Speak the reminder aloud only if nothing else started speaking/generating first
    const bootSeq = ttsSeq;
    setTimeout(() => {
      if (ttsSeq === bootSeq && !isSpeaking && !isGenerating) {
        speakText(reminderText);
      }
    }, 1200);
  } catch (err) {
    console.warn('[Tasks] Could not check pending tasks:', err);
  }
}

async function initializeApp() {
  await loadSettings();

  // Restore previous chat history into the UI
  await restoreChatHistory();

  // Check for pending task reminders & populate floating TO DO HUD
  await refreshFloatingTodoHud();
  await checkPendingTasks();

  // Poll Autonomous Engine status
  async function pollAutonomousStatus() {
    refreshFloatingTodoHud();
    try {
      const res = await fetch(`${API_BASE}/api/autonomous/status`);
      if (res.ok) {
        const data = await res.json();
        const pill = document.getElementById('pill-autonomous');
        if (pill) {
          pill.className = data.enabled ? 'telemetry-pill online' : 'telemetry-pill offline';
          pill.innerHTML = `<span class="telemetry-dot"></span>${data.enabled ? 'ACTIVE' : 'IDLE'}`;
          pill.title = data.last_action || 'Autonomous Executive Engine Online';
        }
      }
      const devRes = await fetch(`${API_BASE}/api/devices`);
      if (devRes.ok) {
        const devData = await devRes.json();
        const devices = Array.isArray(devData.devices) ? devData.devices : [];
        const androidPill = document.getElementById('pill-android');
        if (androidPill) {
          const online = devices.find(d => d.connected);
          if (online) {
            const batt = online.battery_level !== null && online.battery_level !== undefined ? ` ${online.battery_level}%` : '';
            androidPill.className = 'telemetry-pill online';
            androidPill.innerHTML = `<span class="telemetry-dot"></span>ONLINE${batt}`;
            androidPill.title = `${online.device_name} connected`;
          } else if (devices.length > 0) {
            androidPill.className = 'telemetry-pill offline';
            androidPill.innerHTML = `<span class="telemetry-dot"></span>OFFLINE`;
            androidPill.title = `${devices[0].device_name} paired (disconnected)`;
          } else {
            androidPill.className = 'telemetry-pill offline';
            androidPill.innerHTML = `<span class="telemetry-dot"></span>UNPAIRED`;
            androidPill.title = 'No Android companion paired';
          }
        }
      }
    } catch (e) {
      /* ignore */
    }
  }

  await pollAutonomousStatus();
  setInterval(pollAutonomousStatus, 15000);

  // Subscribe to live AutonomousEngine SSE pulse notifications
  try {
    const streamUrl = DESKTOP_TOKEN
      ? `${API_BASE}/api/autonomous/stream?token=${encodeURIComponent(DESKTOP_TOKEN)}`
      : `${API_BASE}/api/autonomous/stream`;
    const autoStream = new EventSource(streamUrl);
    autoStream.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        const actions = Array.isArray(data.actions) ? data.actions : [];
        const summary = actions.join('; ');
        const pill = document.getElementById('pill-autonomous');
        if (pill && summary) {
          pill.title = summary;
        }
        const isNominalOnly = actions.length === 1 && actions[0].startsWith('System nominal');
        if (summary && !isNominalOnly && typeof chatFeed !== 'undefined') {
          const row = document.createElement('div');
          row.className = 'msg-row jarvis';
          row.innerHTML = `
            <div class="msg-header">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>
              <span>J.A.R.V.I.S. // ${escapeHtml((data.trigger || 'AUTONOMOUS PULSE').toUpperCase())}</span>
            </div>
            <div class="msg-bubble">${marked.parse(actions.map(a => `- ${a}`).join('\n'))}</div>
          `;
          const actionsEl = document.createElement('div');
          actionsEl.className = 'msg-actions';
          const speakBtn = document.createElement('button');
          speakBtn.className = 'audio-replay-btn';
          speakBtn.innerHTML = '🔊 Speak';
          speakBtn.onclick = () => speakText(summary);
          actionsEl.appendChild(speakBtn);
          row.appendChild(actionsEl);
          chatFeed.appendChild(row);
          scrollToBottom(true);

          if (data.speak_alert && typeof speakText === 'function') {
            speakText(summary);
          }
        }
      } catch (err) {
        console.warn('[Autonomous] SSE parse error:', err);
      }
    };
  } catch (err) {
    console.warn('[Autonomous] Could not connect SSE stream:', err);
  }

  // Start wake word auto-detection
  setTimeout(async () => {
    if (wakeWordEnabled) {
      const hasAccess = await initMicStream();
      if (hasAccess) {
        startWakeWordLoop();
      }
    }
  }, 2000);

  // Initialize holographic Gesture Control HUD & SSE stream
  initGestureControlHud();

  // Initialize Local Ollama Model Selector (sorted low -> high RAM)
  initOllamaModelSelector();
}

async function initOllamaModelSelector() {
  const selectEl = document.getElementById('ollamaModelSelect');
  const refreshBtn = document.getElementById('refreshModelsBtn');
  const metaEl = document.getElementById('ollamaModelMeta');
  if (!selectEl) return;

  const loadModels = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/llm/models`);
      if (!res.ok) return;
      const data = await res.json();
      const models = Array.isArray(data.models) ? data.models : [];
      const active = data.active_model || '';

      selectEl.innerHTML = '';
      if (!data.ollama_online || models.length === 0) {
        const opt = document.createElement('option');
        opt.value = active;
        opt.textContent = active ? `${active} (offline)` : 'Ollama offline';
        selectEl.appendChild(opt);
        if (metaEl) {
          metaEl.textContent = `keep_alive: ${data.keep_alive || '60s'} · ctx: ${data.num_ctx || 2048} · offline`;
        }
        return;
      }

      models.forEach((m) => {
        const opt = document.createElement('option');
        opt.value = m.name;
        const sizeLabel = m.size_gb ? `${m.size_gb.toFixed(1)} GB` : '? GB';
        opt.textContent = `${m.name} · ${sizeLabel}`;
        if (m.name === active) opt.selected = true;
        selectEl.appendChild(opt);
      });

      if (active && !models.some((m) => m.name === active)) {
        const missingOpt = document.createElement('option');
        missingOpt.value = active;
        missingOpt.textContent = `${active} (not found)`;
        missingOpt.selected = true;
        selectEl.prepend(missingOpt);
      }

      if (metaEl) {
        metaEl.textContent = `keep_alive: ${data.keep_alive || '60s'} · ctx: ${data.num_ctx || 2048}`;
      }
    } catch (err) {
      if (metaEl) metaEl.textContent = 'Model list unavailable';
    }
  };

  selectEl.addEventListener('change', async () => {
    const chosen = selectEl.value;
    if (!chosen) return;
    selectEl.disabled = true;
    if (metaEl) metaEl.textContent = `Switching to ${chosen}... (freeing old RAM)`;
    try {
      const res = await fetch(`${API_BASE}/api/llm/model`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: chosen }),
      });
      if (res.ok) {
        const result = await res.json();
        const freed = result.previous_unloaded ? ' · old unloaded' : '';
        if (metaEl) {
          metaEl.textContent = `keep_alive: ${result.keep_alive || '60s'} · ctx: ${result.num_ctx || 2048}${freed}`;
        }
        pollTelemetry();
      } else if (metaEl) {
        metaEl.textContent = `Switch failed (HTTP ${res.status})`;
      }
    } catch (err) {
      if (metaEl) metaEl.textContent = 'Switch failed — backend unreachable';
    } finally {
      selectEl.disabled = false;
    }
  });

  refreshBtn?.addEventListener('click', loadModels);
  await loadModels();
}

// ── Gesture Control HUD & Live Preview ────────────────────────
let gesturePreviewWs = null;
let gesturePreviewBlobUrl = null;
let gestureToastTimer = null;

function showGestureToast(message, isError = false) {
  const toast = document.getElementById('gestureToast');
  if (!toast) return;
  toast.textContent = message;
  toast.style.borderColor = isError ? 'var(--coral)' : 'var(--cyan)';
  toast.style.color = isError ? '#fecaca' : '#e0f7ff';
  toast.classList.add('visible');
  clearTimeout(gestureToastTimer);
  gestureToastTimer = setTimeout(() => toast.classList.remove('visible'), 1800);
}

function connectGesturePreview(enable) {
  const box = document.getElementById('gesturePreviewBox');
  const img = document.getElementById('gesturePreviewImg');
  if (gesturePreviewWs) {
    try { gesturePreviewWs.close(); } catch (e) { /* ignore */ }
    gesturePreviewWs = null;
  }
  if (gesturePreviewBlobUrl) {
    URL.revokeObjectURL(gesturePreviewBlobUrl);
    gesturePreviewBlobUrl = null;
  }
  if (!enable || !box || !img) {
    if (box) box.style.display = 'none';
    return;
  }
  box.style.display = 'block';
  const wsBase = API_BASE.replace(/^http/i, 'ws');
  const wsUrl = DESKTOP_TOKEN
    ? `${wsBase}/ws/gesture/preview?token=${encodeURIComponent(DESKTOP_TOKEN)}`
    : `${wsBase}/ws/gesture/preview`;
  const ws = new WebSocket(wsUrl);
  ws.binaryType = 'blob';
  ws.onmessage = (evt) => {
    if (gesturePreviewBlobUrl) URL.revokeObjectURL(gesturePreviewBlobUrl);
    gesturePreviewBlobUrl = URL.createObjectURL(evt.data);
    img.src = gesturePreviewBlobUrl;
  };
  ws.onerror = () => console.warn('[Gesture] Preview WS error.');
  gesturePreviewWs = ws;
}

async function initGestureControlHud() {
  const modeToggle = document.getElementById('gestureModeToggle');
  const cursorToggle = document.getElementById('gestureCursorToggle');
  const previewToggle = document.getElementById('gesturePreviewToggle');
  const sensSlider = document.getElementById('gestureSensSlider');
  const sensValue = document.getElementById('gestureSensValue');
  const cdSlider = document.getElementById('gestureCooldownSlider');
  const cdValue = document.getElementById('gestureCooldownValue');
  const pill = document.getElementById('pill-gesture');
  const handBadge = document.getElementById('gestureHandBadge');
  const nameText = document.getElementById('gestureNameText');
  const confText = document.getElementById('gestureConfText');
  const lastActionEl = document.getElementById('gestureLastAction');
  const fpsBadge = document.getElementById('gestureFpsBadge');
  if (!modeToggle) return;

  const syncStatus = async () => {
    try {
      const [stRes, cfgRes] = await Promise.all([
        fetch(`${API_BASE}/api/gesture/status`),
        fetch(`${API_BASE}/api/gesture/config`),
      ]);
      if (stRes.ok) {
        const st = await stRes.json();
        modeToggle.checked = Boolean(st.running);
        cursorToggle.checked = Boolean(st.cursor_enabled);
        if (pill) {
          pill.className = st.running ? 'telemetry-pill online' : 'telemetry-pill offline';
          pill.innerHTML = `<span class="telemetry-dot"></span>${st.running ? (st.paused ? 'PAUSED' : 'ACTIVE') : 'OFF'}`;
        }
        if (handBadge) {
          handBadge.textContent = st.hand_detected ? 'HAND LOCK' : 'NO HAND';
          handBadge.style.color = st.hand_detected ? 'var(--emerald)' : 'var(--text-muted)';
        }
        if (nameText) nameText.textContent = String(st.current_gesture || 'none').toUpperCase();
        if (confText) confText.textContent = `${Math.round((st.confidence || 0) * 100)}%`;
        if (fpsBadge) fpsBadge.textContent = `${Math.round(st.fps || 0)} FPS`;
        if (lastActionEl && st.last_error) lastActionEl.textContent = st.last_error;
        else if (lastActionEl && st.last_action) lastActionEl.textContent = st.last_action;
      }
      if (cfgRes.ok) {
        const cfg = await cfgRes.json();
        if (sensSlider && sensValue) {
          sensSlider.value = String(cfg.cursor_sensitivity ?? 1.0);
          sensValue.textContent = Number(sensSlider.value).toFixed(1);
        }
        if (cdSlider && cdValue) {
          cdSlider.value = String(cfg.gesture_cooldown_ms ?? 1000);
          cdValue.textContent = cdSlider.value;
        }
      }
    } catch (e) { /* ignore */ }
  };

  modeToggle.addEventListener('change', async () => {
    const endpoint = modeToggle.checked ? '/api/gesture/start' : '/api/gesture/stop';
    const res = await fetch(`${API_BASE}${endpoint}`, { method: 'POST' });
    if (res.ok) {
      const st = await res.json();
      if (st.last_error) {
        showGestureToast(st.last_error, true);
        modeToggle.checked = false;
      } else {
        showGestureToast(modeToggle.checked ? 'GESTURE MODE ONLINE' : 'GESTURE MODE OFF');
      }
      if (!modeToggle.checked && previewToggle) {
        previewToggle.checked = false;
        connectGesturePreview(false);
      }
    }
    syncStatus();
  });

  cursorToggle?.addEventListener('change', async () => {
    await fetch(`${API_BASE}/api/gesture/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cursor_enabled: cursorToggle.checked }),
    });
    showGestureToast(cursorToggle.checked ? 'HAND CURSOR ON' : 'HAND CURSOR OFF');
    syncStatus();
  });

  previewToggle?.addEventListener('change', () => {
    connectGesturePreview(previewToggle.checked);
  });

  sensSlider?.addEventListener('input', () => {
    if (sensValue) sensValue.textContent = Number(sensSlider.value).toFixed(1);
  });
  sensSlider?.addEventListener('change', async () => {
    await fetch(`${API_BASE}/api/gesture/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cursor_sensitivity: Number(sensSlider.value) }),
    });
  });

  cdSlider?.addEventListener('input', () => {
    if (cdValue) cdValue.textContent = cdSlider.value;
  });
  cdSlider?.addEventListener('change', async () => {
    await fetch(`${API_BASE}/api/gesture/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ gesture_cooldown_ms: Number(cdSlider.value) }),
    });
  });

  await syncStatus();
  setInterval(syncStatus, 4000);

  // Real-time Gesture SSE Stream
  try {
    const gUrl = DESKTOP_TOKEN
      ? `${API_BASE}/api/gesture/stream?token=${encodeURIComponent(DESKTOP_TOKEN)}`
      : `${API_BASE}/api/gesture/stream`;
    const gStream = new EventSource(gUrl);
    gStream.onmessage = (evt) => {
      try {
        const ev = JSON.parse(evt.data);
        if (ev.type === 'hand_status' && handBadge) {
          handBadge.textContent = ev.detected ? 'HAND LOCK' : 'NO HAND';
          handBadge.style.color = ev.detected ? 'var(--emerald)' : 'var(--text-muted)';
        } else if (ev.type === 'cursor_mode' && cursorToggle) {
          cursorToggle.checked = Boolean(ev.cursor_enabled);
        } else if (ev.type === 'gesture') {
          if (nameText) nameText.textContent = String(ev.gesture || 'none').toUpperCase();
          if (confText) confText.textContent = `${Math.round((ev.confidence || 0) * 100)}%`;
        } else if (ev.type === 'action') {
          if (lastActionEl) lastActionEl.textContent = `${ev.gesture} → ${ev.detail || ev.action}`;
          showGestureToast(`${String(ev.gesture || '').toUpperCase()}: ${ev.detail || ev.action}`, !ev.success);
          if (ev.action === 'activate_jarvis' && typeof startVoiceListening === 'function' && !isListening) {
            stopWakeWordLoop();
            startVoiceListening();
          }
        } else if (ev.type === 'error' || (ev.type === 'camera_status' && ev.error)) {
          if (lastActionEl) lastActionEl.textContent = ev.message || ev.error;
          showGestureToast(ev.message || ev.error, true);
        }
      } catch (e) { /* ignore */ }
    };
  } catch (err) {
    console.warn('[Gesture] Could not connect SSE stream:', err);
  }
}

initializeApp();
