import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.vision  # noqa: F401
from tools.base import get_tool


class TestVisionTool(unittest.TestCase):
    def test_analyze_screen_registered_and_schemas_valid(self) -> None:
        tool = get_tool("analyze_screen")
        self.assertIsNotNone(tool)
        g_schema = tool.to_gemini_schema()
        o_schema = tool.to_openai_schema()
        self.assertEqual(g_schema["name"], "analyze_screen")
        self.assertEqual(o_schema["function"]["name"], "analyze_screen")
        self.assertIn("question", g_schema["parameters"]["required"])

    def test_analyze_screen_mocked_capture_and_gemini(self) -> None:
        fake_img = Image.new("RGB", (64, 64), color="black")
        fake_resp = MagicMock()
        fake_resp.text = "Terminal shows all tests passed."
        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = fake_resp

        with patch("tools.vision.ImageGrab.grab", return_value=fake_img), \
             patch("tools.vision.config.GEMINI_API_KEY", "test-key"), \
             patch("tools.vision.genai.Client", return_value=fake_client):
            tool = get_tool("analyze_screen")
            out = tool.execute(question="What is on screen?", save_screenshot=False)
            self.assertEqual(out, "Terminal shows all tests passed.")
            fake_client.models.generate_content.assert_called_once()


if __name__ == "__main__":
    unittest.main()
