import os
import shutil
import tempfile
import unittest

from fastapi.testclient import TestClient

import app.storage as storage
from app.config import APP_PIN
from app.main import app


class WritePathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        storage.STORAGE_SERVICE = "sqlite"
        storage.SQLITE_PATH = os.path.join(self.tmp, "test.db")
        self.client = TestClient(app)
        self.cookies = {"session_pin": APP_PIN}

    def _save(self, date, notes=""):
        return self.client.post(
            "/save",
            cookies=self.cookies,
            data={
                "date": date,
                "sleep_hours": "7.5",
                "pulse_avg_day": "80",
                "pulse_avg_sleep": "65",
                "steps_total": "3000",
                "sleep_awakenings": "2",
                "well_being": "9",
                "sleep_quality": "9",
                "alco": "false",
                "notes": notes,
                "original_sleep_hours": "",
                "original_pulse_avg_day": "",
                "original_pulse_avg_sleep": "",
                "original_steps_total": "",
                "original_sleep_awakenings": "0",
                "original_well_being": "9",
                "original_sleep_quality": "9",
                "original_alco": "false",
                "original_notes": "",
                "navigate": "save",
            },
        )

    def _sync(self, date):
        return self.client.post(
            "/sync",
            cookies=self.cookies,
            data={
                "date": date,
                "sleep_hours": "7.5",
                "pulse_avg_day": "80",
                "pulse_avg_sleep": "65",
                "steps_total": "3000",
                "sleep_awakenings": "2",
            },
        )

    def note(self, date):
        content = storage.get_note_content(date)
        self.assertIsNotNone(content)
        return content

    def test_sync_adds_missing_block_to_existing_note(self):
        storage.sqlite_save(
            "2026-12-11",
            "---\nproject: sleepmon\n---\n\n## Заметки\n\n",
        )
        response = self._sync("2026-12-11")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-11")
        self.assertIn("```dataview", content)
        body = content.split("## Заметки\n\n", 1)[1]
        self.assertTrue(body.startswith("```dataview"))

    def test_save_adds_missing_block_to_existing_note(self):
        storage.sqlite_save(
            "2026-12-12",
            "---\nproject: sleepmon\n---\n\n## Заметки\n\n",
        )
        response = self._save("2026-12-12")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-12")
        self.assertIn("```dataview", content)
        body = content.split("## Заметки\n\n", 1)[1]
        self.assertTrue(body.startswith("```dataview"))

    def test_new_save_gets_the_template_block(self):
        response = self._save("2026-12-13")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-13")
        self.assertIn("```dataview", content)
        body = content.split("## Заметки\n\n", 1)[1]
        self.assertTrue(body.startswith("```dataview"))

    def test_existing_block_is_preserved_on_sync(self):
        block = "```dataview\nlist\n```"
        storage.sqlite_save(
            "2026-12-14",
            f"---\nproject: sleepmon\n---\n\n## Заметки\n\n{block}\n\nмоя заметка\n",
        )
        response = self._sync("2026-12-14")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-14")
        self.assertIn(block, content)
        self.assertEqual(content.count("```dataview"), 1)
        self.assertIn("моя заметка", content)


class HtmlCacheTests(unittest.TestCase):
    def test_html_is_not_stored_by_the_browser(self):
        client = TestClient(app)
        response = client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("cache-control"), "no-store")


if __name__ == "__main__":
    unittest.main()