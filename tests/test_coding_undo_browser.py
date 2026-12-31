import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.browser  # noqa: F401
import tools.coding  # noqa: F401
import tools.files  # noqa: F401
from tools.base import get_tool


class TestCodingUndoBrowser(unittest.TestCase):
    def test_file_write_and_undo_create_and_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("tools.files.config.WORKSPACE_DIR", Path(tmpdir)):
                write_tool = get_tool("write_file")
                undo_tool = get_tool("undo_last_file_change")
                self.assertEqual(undo_tool.risk_level, "confirm-required")

                # 1. Create new file then undo -> should delete
                res1 = write_tool.execute(filepath="demo.txt", content="v1")
                self.assertIn("File written:", res1)
                self.assertTrue((Path(tmpdir) / "demo.txt").exists())

                undo1 = undo_tool.execute()
                self.assertIn("file deleted", undo1)
                self.assertFalse((Path(tmpdir) / "demo.txt").exists())

                # 2. Overwrite existing file then undo -> should restore v1
                write_tool.execute(filepath="demo.txt", content="v1")
                write_tool.execute(filepath="demo.txt", content="v2")
                self.assertEqual((Path(tmpdir) / "demo.txt").read_text(encoding="utf-8"), "v2")

                undo2 = undo_tool.execute()
                self.assertIn("previous content", undo2)
                self.assertEqual((Path(tmpdir) / "demo.txt").read_text(encoding="utf-8"), "v1")

    def test_ast_coding_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("tools.coding.config.WORKSPACE_DIR", Path(tmpdir)):
                sample = Path(tmpdir) / "sample_mod.py"
                sample.write_text(
                    "import os\n\nclass Rocket:\n    def launch(self):\n        pass\n\ndef ignite(power: int):\n    return power\n",
                    encoding="utf-8",
                )
                parse_tool = get_tool("code_parse_symbols")
                search_tool = get_tool("code_search_symbols")
                self.assertEqual(parse_tool.risk_level, "safe")
                self.assertEqual(search_tool.risk_level, "safe")

                parsed = parse_tool.execute(filepath=str(sample))
                self.assertIn("Rocket", parsed)
                self.assertIn("launch", parsed)
                self.assertIn("ignite(power)", parsed)

                found = search_tool.execute(query="ignite", root_dir=tmpdir)
                self.assertIn("[FUNC] ignite", found)
                self.assertIn("sample_mod.py", found)

    def test_browser_tools_registered_and_mocked(self) -> None:
        nav = get_tool("browser_navigate")
        inter = get_tool("browser_interact")
        close = get_tool("browser_close")
        self.assertEqual(nav.risk_level, "confirm-required")
        self.assertEqual(inter.risk_level, "confirm-required")
        self.assertEqual(close.risk_level, "safe")

        mock_session = MagicMock()
        mock_session.navigate.return_value = "Navigated to: https://example.com"
        mock_session.interact.return_value = "Clicked '#go'."
        mock_session.close.return_value = "Browser session closed."

        with patch("tools.browser._SESSION", mock_session):
            self.assertIn("example.com", nav.execute(url="https://example.com"))
            self.assertIn("Clicked '#go'", inter.execute(action="click", selector="#go"))
            self.assertIn("closed", close.execute())


if __name__ == "__main__":
    unittest.main()
