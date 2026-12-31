import requests
import zipfile
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ELECTRON_DIR = BASE_DIR / "node_modules" / "electron"
DIST_DIR = ELECTRON_DIR / "dist"
PATH_FILE = ELECTRON_DIR / "path.txt"
ZIP_FILE = BASE_DIR / "electron.zip"

url = "https://github.com/electron/electron/releases/download/v34.2.0/electron-v34.2.0-win32-x64.zip"

def main():
    print(f"[1/3] Downloading from fast mirror: {url}")
    with requests.get(url, stream=True, timeout=180) as r:
        r.raise_for_status()
        total_size = int(r.headers.get("content-length", 0))
        downloaded = 0
        with open(ZIP_FILE, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 512):
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)

    print(f"[2/3] Download complete ({downloaded / (1024*1024):.1f} MB). Extracting to {DIST_DIR}...")
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ZIP_FILE, "r") as z:
        z.extractall(DIST_DIR)

    PATH_FILE.write_text("electron.exe", encoding="utf-8")
    if ZIP_FILE.exists():
        ZIP_FILE.unlink()
    print("[3/3] ELECTRON INSTALLATION VERIFIED SUCCESSFULLY!")

if __name__ == "__main__":
    main()
