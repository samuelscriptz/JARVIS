const fs = require('fs');
const path = require('path');
const extract = require('extract-zip');
const { Readable } = require('stream');
const { finished } = require('stream/promises');

async function downloadAndInstall() {
  const url = 'https://github.com/electron/electron/releases/download/v34.2.0/electron-v34.2.0-win32-x64.zip';
  const zipPath = path.resolve(__dirname, 'electron-download.zip');
  const distDir = path.resolve(__dirname, 'node_modules', 'electron', 'dist');

  console.log(`[1/3] Downloading Electron 34.2.0 from GitHub Releases...`);
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Download failed: ${response.status} ${response.statusText}`);

  const fileStream = fs.createWriteStream(zipPath);
  await finished(Readable.fromWeb(response.body).pipe(fileStream));
  console.log(`[2/3] Download complete (${(fs.statSync(zipPath).size / (1024*1024)).toFixed(1)} MB). Extracting...`);

  fs.rmSync(distDir, { recursive: true, force: true });
  fs.mkdirSync(distDir, { recursive: true });
  await extract(zipPath, { dir: distDir });

  fs.writeFileSync(path.resolve(__dirname, 'node_modules', 'electron', 'path.txt'), 'electron.exe');
  if (fs.existsSync(zipPath)) fs.unlinkSync(zipPath);
  console.log(`[3/3] Installation successful! Electron binary is ready.`);
}

downloadAndInstall().catch(console.error);

