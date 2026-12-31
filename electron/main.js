const { app, BrowserWindow, ipcMain, Tray, Menu, Notification, nativeImage } = require('electron');
const path = require('path');
const fs = require('fs');
const crypto = require('crypto');
const { spawn, execFileSync } = require('child_process');
const http = require('http');

let mainWindow = null;
let pyProcess = null;
let ollamaProcess = null;
let tray = null;
let isQuitting = false;
let backendRestartAttempts = 0;
let desktopToken = process.env.JARVIS_DESKTOP_TOKEN || '';
const MAX_BACKEND_RESTARTS = 2;
const API_PORT = 8899;
const API_URL = `http://127.0.0.1:${API_PORT}`;
const OLLAMA_MODELS_DIR = process.env.OLLAMA_MODELS || 'D:\\JARVIS_Models\\ollama';
const OLLAMA_MODEL = process.env.OLLAMA_MODEL || 'qwen2.5:7b';

function checkOllamaStatus(callback) {
  const req = http.get('http://127.0.0.1:11434/api/tags', { timeout: 2500 }, (res) => {
    let body = '';
    res.on('data', (chunk) => { body += chunk; });
    res.on('end', () => {
      try {
        const parsed = JSON.parse(body || '{}');
        const models = Array.isArray(parsed.models) ? parsed.models.map((m) => m.name) : [];
        const hasModel = models.some((n) => n === OLLAMA_MODEL || n.startsWith(`${OLLAMA_MODEL}:`));
        callback({ running: res.statusCode === 200, models, hasModel });
      } catch (_) {
        callback({ running: res.statusCode === 200, models: [], hasModel: false });
      }
    });
  });
  req.on('error', () => callback({ running: false, models: [], hasModel: false }));
  req.on('timeout', () => {
    req.destroy();
    callback({ running: false, models: [], hasModel: false });
  });
}

function ensureOllamaReady() {
  checkOllamaStatus((status) => {
    if (status.running) {
      if (status.hasModel) {
        console.log(`[Ollama] Online with required model ${OLLAMA_MODEL}.`);
      } else {
        console.warn(
          `[Ollama] Server is running on :11434 but missing '${OLLAMA_MODEL}' (found: ${status.models.join(', ') || 'none'}). ` +
          `If Ollama Desktop tray is open, set its Models location to ${OLLAMA_MODELS_DIR} or quit it so J.A.R.V.I.S. can launch Ollama with ${OLLAMA_MODELS_DIR}.`
        );
      }
      return;
    }

    console.log(`[Ollama] Not running — spawning local ollama serve with OLLAMA_MODELS=${OLLAMA_MODELS_DIR}`);
    try {
      ollamaProcess = spawn('ollama', ['serve'], {
        env: {
          ...process.env,
          OLLAMA_MODELS: OLLAMA_MODELS_DIR,
        },
        windowsHide: true,
        stdio: 'ignore',
      });
      ollamaProcess.on('error', (err) => {
        console.warn('[Ollama] Failed to auto-start ollama serve:', err.message);
        ollamaProcess = null;
      });
      ollamaProcess.on('close', () => {
        ollamaProcess = null;
      });
    } catch (err) {
      console.warn('[Ollama] Auto-start exception:', err.message);
    }
  });
}

// Prevent duplicate JARVIS instances & duplicate backend spawns
const gotInstanceLock = app.requestSingleInstanceLock();
if (!gotInstanceLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
}

// ── Auto-start on Windows boot (packaged builds only) ──────────
if (app.isPackaged) {
  app.setLoginItemSettings({
    openAtLogin: true,
    path: app.getPath('exe'),
  });
}

function checkServerReady(callback, retries = 30) {
  const req = http.get(`${API_URL}/api/health`, (res) => {
    if (res.statusCode === 200) {
      callback(true);
    } else {
      retry();
    }
  });

  req.on('error', () => {
    retry();
  });

  function retry() {
    if (retries > 0) {
      setTimeout(() => checkServerReady(callback, retries - 1), 600);
    } else {
      callback(false);
    }
  }
}

function resolvePythonSpawn() {
  if (process.env.JARVIS_PYTHON) {
    return { cmd: process.env.JARVIS_PYTHON, prefixArgs: [] };
  }
  const venvPy = path.join(__dirname, '..', '.venv', 'Scripts', 'python.exe');
  if (process.platform === 'win32' && fs.existsSync(venvPy)) {
    return { cmd: venvPy, prefixArgs: [] };
  }
  if (process.platform === 'win32') {
    const candidates = [
      { cmd: 'py', prefixArgs: ['-3.13'] },
      { cmd: 'python', prefixArgs: [] },
      { cmd: 'py', prefixArgs: ['-3'] },
    ];
    for (const c of candidates) {
      try {
        execFileSync(c.cmd, [...c.prefixArgs, '-c', 'import fastapi'], { stdio: 'ignore', timeout: 3000 });
        return c;
      } catch (_) { /* try next */ }
    }
    return { cmd: 'python', prefixArgs: [] };
  }
  return { cmd: 'python3', prefixArgs: [] };
}

function startPythonBackend() {
  const { cmd: pythonExecutable, prefixArgs } = resolvePythonSpawn();
  const serverScript = path.join(__dirname, '..', 'api_server.py');
  if (!desktopToken) {
    desktopToken = crypto.randomBytes(32).toString('hex');
  }

  console.log(`[Main] Spawning Python Backend: ${pythonExecutable} ${[...prefixArgs, serverScript].join(' ')}`);
  pyProcess = spawn(pythonExecutable, [...prefixArgs, serverScript], {
    cwd: path.join(__dirname, '..'),
    env: {
      ...process.env,
      JARVIS_PORT: API_PORT.toString(),
      JARVIS_DESKTOP_TOKEN: desktopToken,
      JARVIS_LLM_BACKEND: process.env.JARVIS_LLM_BACKEND || 'ollama',
      OLLAMA_MODEL: process.env.OLLAMA_MODEL || 'qwen2.5:7b',
      OLLAMA_MODELS: process.env.OLLAMA_MODELS || 'D:\\JARVIS_Models\\ollama',
      HF_HOME: process.env.HF_HOME || 'D:\\JARVIS_Models\\hf',
      KOKORO_VOICE: process.env.KOKORO_VOICE || 'am_adam',
    },
    stdio: 'pipe'
  });

  pyProcess.stdout.on('data', (data) => {
    console.log(`[Backend] ${data.toString().trim()}`);
  });

  pyProcess.stderr.on('data', (data) => {
    console.error(`[Backend ERR] ${data.toString().trim()}`);
  });

  pyProcess.on('close', (code) => {
    console.log(`[Backend] Process exited with code ${code}`);
    pyProcess = null;
    if (!isQuitting && backendRestartAttempts < MAX_BACKEND_RESTARTS) {
      backendRestartAttempts += 1;
      console.warn(`[Backend] Unexpected exit. Restarting (${backendRestartAttempts}/${MAX_BACKEND_RESTARTS})...`);
      if (Notification.isSupported()) {
        new Notification({
          title: 'J.A.R.V.I.S. Backend Recovery',
          body: `Backend exited (code ${code}). Restarting automatically...`
        }).show();
      }
      setTimeout(() => {
        if (!isQuitting) startPythonBackend();
      }, 2000);
    }
  });
}

function createTray() {
  if (tray) return;
  try {
    const iconPath = path.join(__dirname, 'tray_icon.png');
    const icon = nativeImage.createFromPath(iconPath);
    if (icon.isEmpty()) {
      console.warn('[Main] tray_icon.png is empty or invalid; skipping tray creation.');
      return;
    }
    tray = new Tray(icon);
  } catch (err) {
    console.warn('[Main] Failed to create system tray:', err.message);
    return;
  }

  const contextMenu = Menu.buildFromTemplate([
    { label: 'J.A.R.V.I.S. // 24/7 Autonomous Core', enabled: false },
    { type: 'separator' },
    {
      label: 'Open Holographic HUD',
      click: () => {
        if (mainWindow) {
          mainWindow.show();
          mainWindow.focus();
        }
      }
    },
    {
      label: 'Run Autonomous Pulse',
      click: () => {
        const req = http.request(`${API_URL}/api/autonomous/pulse`, { method: 'POST' });
        req.on('error', (err) => console.error('[Tray Pulse Err]', err));
        req.end();
        if (Notification.isSupported()) {
          new Notification({
            title: 'J.A.R.V.I.S. Executive Core',
            body: 'Autonomous evaluation cycle executed.'
          }).show();
        }
      }
    },
    { type: 'separator' },
    {
      label: 'Quit J.A.R.V.I.S.',
      click: () => {
        isQuitting = true;
        app.quit();
      }
    }
  ]);

  tray.setToolTip('J.A.R.V.I.S. — Online & Autonomous');
  tray.setContextMenu(contextMenu);
  tray.on('double-click', () => {
    if (mainWindow) {
      mainWindow.show();
      mainWindow.focus();
    }
  });
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1240,
    height: 840,
    minWidth: 1020,
    minHeight: 700,
    backgroundColor: '#06090e',
    frame: false,
    titleBarStyle: 'hidden',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true,
      webSecurity: true,
    },
    show: false,
  });

  mainWindow.loadFile(path.join(__dirname, 'index.html'));

  mainWindow.once('ready-to-show', () => {
    mainWindow.show();
  });

  // Minimize to tray on close
  mainWindow.on('close', (event) => {
    if (!isQuitting) {
      event.preventDefault();
      mainWindow.hide();
      if (Notification.isSupported()) {
        new Notification({
          title: 'J.A.R.V.I.S. Running in Background',
          body: 'J.A.R.V.I.S. remains online in the system tray, monitoring tasks & business goals.'
        }).show();
      }
      return false;
    }
  });

  // Window Controls IPC
  ipcMain.on('window-minimize', () => {
    if (mainWindow) mainWindow.minimize();
  });

  ipcMain.on('window-maximize', () => {
    if (mainWindow) {
      if (mainWindow.isMaximized()) {
        mainWindow.unmaximize();
      } else {
        mainWindow.maximize();
      }
    }
  });

  ipcMain.on('window-close', () => {
    if (mainWindow) mainWindow.hide();
  });
}

app.whenReady().then(() => {
  ipcMain.on('get-desktop-token', (event) => {
    event.returnValue = desktopToken;
  });

  createTray();
  ensureOllamaReady();

  // Check if server is already running, if not spawn it
  checkServerReady((running) => {
    if (!running) {
      startPythonBackend();
      checkServerReady((ready) => {
        if (!ready) {
          console.error('[Main] Python backend failed to start in time.');
        }
        createWindow();
      });
    } else {
      console.log('[Main] Python API Server is already online.');
      createWindow();
    }
  }, 3);

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    } else if (mainWindow) {
      mainWindow.show();
    }
  });
});

app.on('before-quit', () => {
  isQuitting = true;
});

app.on('window-all-closed', () => {
  // If not quitting explicitly, stay alive in system tray
  if (isQuitting) {
    if (pyProcess) {
      try {
        if (process.platform === 'win32') {
          spawn('taskkill', ['/pid', pyProcess.pid.toString(), '/f', '/t']);
        } else {
          pyProcess.kill('SIGTERM');
        }
      } catch (e) {
        console.error('[Main] Error killing python process:', e);
      }
    }
    if (ollamaProcess) {
      try {
        if (process.platform === 'win32') {
          spawn('taskkill', ['/pid', ollamaProcess.pid.toString(), '/f', '/t']);
        } else {
          ollamaProcess.kill('SIGTERM');
        }
      } catch (e) {
        console.error('[Main] Error killing ollama process:', e);
      }
    }
    if (process.platform !== 'darwin') {
      app.quit();
    }
  }
});
