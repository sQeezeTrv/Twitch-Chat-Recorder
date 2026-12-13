"""Small deterministic tests for extracted GUI utility modules."""
from __future__ import annotations

import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from gui.external_editors import _desktop_argv, _desktop_entry
from gui.chat_metadata import ChatMeta


class ExternalEditorTests(unittest.TestCase):
    def test_desktop_argv_replaces_file_field(self):
        path = Path("/tmp/chat log.txt")
        self.assertEqual(_desktop_argv("kate --new %f", path), ["kate", "--new", str(path)])

    def test_desktop_argv_appends_path_when_no_field_is_present(self):
        path = Path("/tmp/chat.txt")
        self.assertEqual(_desktop_argv("code --reuse-window", path), ["code", "--reuse-window", str(path)])

    def test_desktop_entry_reads_application_section(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "editor.desktop"
            path.write_text("[Desktop Entry]\nType=Application\nName=Example Editor\nExec=example %f\n",
                            encoding="utf-8")
            data = _desktop_entry(path)
        self.assertEqual(data["Name"], "Example Editor")
        self.assertEqual(data["Exec"], "example %f")

    def test_chat_meta_reads_sidecar_records(self):
        with tempfile.TemporaryDirectory() as folder:
            sidecar = Path(folder) / "recording.meta.jsonl"
            sidecar.write_text(
                json.dumps({"t": "user", "nick": "Tester", "color": "#123456"}) + "\\n"
                + json.dumps({"t": "badges", "sets": {"subscriber": {"1": "badge.png"}}}) + "\\n",
                encoding="utf-8",
            )
            with patch("gui.chat_metadata.core.meta_path_for", return_value=sidecar):
                meta = ChatMeta()
                meta.reset(Path(folder) / "recording.txt")
                self.assertTrue(meta.poll())
        self.assertIn("tester", meta.users)
        self.assertEqual(meta.sets["subscriber"]["1"], "badge.png")


if __name__ == "__main__":
    unittest.main()
