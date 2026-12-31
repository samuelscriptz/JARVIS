"""On-demand screen capture and multimodal vision analysis tool for J.A.R.V.I.S."""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

from google import genai
from google.genai import types
from PIL import ImageGrab

import config
from tools.base import register_tool


@register_tool(
    name="analyze_screen",
    description=(
        "Capture a screenshot of the user's current screen and analyze it with multimodal AI "
        "to answer questions about visible windows, errors, code, UI, or web pages."
    ),
    parameters={
        "question": {
            "type": "str",
            "description": "What to look for or answer about the current screen.",
            "required": True,
        },
        "save_screenshot": {
            "type": "bool",
            "description": "Whether to save the captured PNG to workspace/screenshots (default False).",
            "required": False,
        },
    },
)
def analyze_screen(question: str, save_screenshot: bool = False) -> str:
    """Capture the primary screen and analyze it using Gemini multimodal vision."""
    if not config.GEMINI_API_KEY:
        return "Screen analysis requires GEMINI_API_KEY to be configured in .env."

    img = ImageGrab.grab()
    # Optimize image size (cap width at 1600px) to reduce latency & token usage
    if img.width > 1600:
        ratio = 1600 / float(img.width)
        img = img.resize((1600, max(1, int(img.height * ratio))))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    saved_note = ""
    if save_screenshot:
        shots_dir = config.WORKSPACE_DIR / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = shots_dir / f"screen_{ts}.png"
        out_path.write_bytes(png_bytes)
        saved_note = f"\n\n[Saved screenshot: {out_path}]"

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    response = client.models.generate_content(
        model=config.GEMINI_MODEL,
        contents=[
            types.Part.from_bytes(data=png_bytes, mime_type="image/png"),
            f"Analyze this screenshot to answer the user's request concisely and accurately:\n{question}",
        ],
    )
    text = (response.text or "").strip() or "No visual analysis returned."
    return text + saved_note
