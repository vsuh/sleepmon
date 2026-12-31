import datetime
import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch
import yaml

from fastapi.testclient import TestClient

import app.storage as storage
from app import obsidian
from app.config import APP_PIN
from app.indexes import ensure_indexes, render_month_index, render_year_index
from app.main import app, find_previous_weight


class WritePathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._old_service = storage.STORAGE_SERVICE
        self._old_sqlite_path = storage.SQLITE_PATH
        self.addCleanup(setattr, storage, "STORAGE_SERVICE", self._old_service)
        self.addCleanup(setattr, storage, "SQLITE_PATH", self._old_sqlite_path)
        storage.STORAGE_SERVICE = "sqlite"
        storage.SQLITE_PATH = os.path.join(self.tmp, "test.db")
        self.client = TestClient(app)
        self.cookies = {"session_pin": APP_PIN}
        # /sync reconciles the day into the secondary backend (Obsidian), so
        # both reads and writes must be faked or the suite hits the real REST API.
        self.obsidian_store = {}

        def fake_get(date_str):
            return self.obsidian_store.get(obsidian._note_path(date_str))

        def fake_put(path, content):
            self.obsidian_store[path] = content
            return True

        for obsidian_patcher in (
            patch("app.main.obsidian.get_note_content", side_effect=fake_get),
            patch("app.main.obsidian.put_note", side_effect=fake_put),
        ):
            obsidian_patcher.start()
            self.addCleanup(obsidian_patcher.stop)

    def test_form_uses_two_column_numeric_rows(self):
        response = self.client.get("/", cookies=self.cookies)
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn('<label>Сон (часов):</label>', html)
        self.assertIn('<label>Вставал (раз):</label>', html)
        self.assertIn('<label>Пульс (сон):</label>', html)
        self.assertIn('<label>Пульс (день):</label>', html)
        self.assertIn('<label>Шаги за день:</label>', html)
        self.assertIn('<label>Вес (кг):</label>', html)
        self.assertGreaterEqual(html.count('<div class="form-row">'), 3)

    def test_previous_weight_falls_back_to_obsidian_when_sqlite_card_is_empty(self):
        obsidian_note = (
            "---\n"
            "project: sleepmon\n"
            "weight: 85\n"
            "---\n\n## Заметки\n\n"
        )
        with patch("app.main.storage.get_note_content", return_value=None), patch(
            "app.main.obsidian.get_note_content",
            return_value=obsidian_note,
        ):
            weight = find_previous_weight("2026-12-14")
        self.assertEqual(weight, 85)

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
                "weight": "75.5",
                "well_being": "9",
                "sleep_quality": "9",
                "alco": "false",
                "notes": notes,
                "original_sleep_hours": "",
                "original_pulse_avg_day": "",
                "original_pulse_avg_sleep": "",
                "original_steps_total": "",
                "original_sleep_awakenings": "0",
                "original_weight": "",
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

    def test_sync_new_note_gets_template_block(self):
        response = self._sync("2026-12-14")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-14")
        self.assertIn("```dataview", content)
        body = content.split("## Заметки\n\n", 1)[1]
        self.assertTrue(body.startswith("```dataview"))

    def test_save_calls_ensure_indexes(self):
        with patch("app.main.ensure_indexes") as mock:
            response = self._save("2027-01-15")
        self.assertEqual(response.status_code, 200)
        mock.assert_called_once_with("2027-01-15")

    def test_sync_calls_ensure_indexes(self):
        with patch("app.main.ensure_indexes") as mock:
            response = self._sync("2027-01-16")
        self.assertEqual(response.status_code, 200)
        mock.assert_called_once_with("2027-01-16")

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

    def test_storage_save_adds_missing_block(self):
        content = "---\nproject: sleepmon\n---\n\n## Заметки\n\n"
        self.assertTrue(storage.save_note_content("2026-12-15", content))
        saved = self.note("2026-12-15")
        self.assertIn("```dataview", saved)
        body = saved.split("## Заметки\n\n", 1)[1]
        self.assertTrue(body.startswith("```dataview"))

    def test_sync_month_adds_block_when_copying_note(self):
        storage.sqlite_save(
            "2026-12-11",
            "---\nproject: sleepmon\n---\n\n## Заметки\n\n",
        )
        store = {}

        def put(path, content):
            store[path] = content
            return True

        with patch(
            "app.storage.obsidian.get_note_content",
            return_value=None,
        ), patch(
            "app.storage.obsidian.put_note",
            side_effect=put,
        ):
            result = storage.sync_month(
                "2026-12",
                through_date=datetime.date(2026, 12, 11),
            )

        self.assertEqual(result["copied"], 1)
        content = store.get("55-sleepmon/2026/12/2026-12-11.md")
        self.assertIsNotNone(content)
        self.assertIn("```dataview", content)
        body = content.split("## Заметки\n\n", 1)[1]
        self.assertTrue(body.startswith("```dataview"))

    def test_existing_block_is_preserved_on_sync(self):
        block = "```dataview\nlist\n```"
        content = f"---\nproject: sleepmon\n---\n\n## Заметки\n\n{block}\n\nмоя заметка\n"
        storage.sqlite_save("2026-12-14", content)
        # Obsidian owns the note body: reconciliation keeps it only when the
        # Obsidian side has the note, so seed both backends like a real day.
        self.obsidian_store[obsidian._note_path("2026-12-14")] = content
        response = self._sync("2026-12-14")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-14")
        self.assertIn(block, content)
        self.assertEqual(content.count("```dataview"), 1)
        self.assertIn("моя заметка", content)

    def test_sync_bootstraps_obsidian_body_when_note_absent(self):
        storage.sqlite_save(
            "2026-12-14",
            "---\nproject: sleepmon\n---\n\n## Заметки\n\nмоя заметка\n",
        )
        response = self._sync("2026-12-14")
        self.assertEqual(response.status_code, 200)
        path = obsidian._note_path("2026-12-14")
        self.assertIn("моя заметка", self.obsidian_store[path])
        self.assertIn("моя заметка", self.note("2026-12-14"))

    def test_save_stores_weight(self):
        response = self._save("2026-12-15")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-15")
        metadata = yaml.safe_load(content.split("---", 2)[1])
        self.assertEqual(metadata["weight"], 75.5)

    def test_sync_inherits_weight_from_previous_card(self):
        storage.sqlite_save(
            "2026-12-13",
            "---\nproject: sleepmon\nweight: 74.2\n---\n\n## Заметки\n\n",
        )
        response = self._sync("2026-12-14")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-14")
        metadata = yaml.safe_load(content.split("---", 2)[1])
        self.assertEqual(metadata["weight"], 74.2)

    def test_sync_preserves_existing_weight(self):
        storage.sqlite_save(
            "2026-12-14",
            "---\nproject: sleepmon\nweight: 76.1\n---\n\n## Заметки\n\n",
        )
        response = self._sync("2026-12-14")
        self.assertEqual(response.status_code, 200)
        content = self.note("2026-12-14")
        metadata = yaml.safe_load(content.split("---", 2)[1])
        self.assertEqual(metadata["weight"], 76.1)


class IndexCreationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._old_service = storage.STORAGE_SERVICE
        self.addCleanup(setattr, storage, "STORAGE_SERVICE", self._old_service)
        storage.STORAGE_SERVICE = "obsidian"
        self.store = {}
        self.puts = []

    @contextmanager
    def _fake_obsidian(self):
        def put(path, content):
            self.puts.append(path)
            self.store[path] = content
            return True

        with patch(
            "app.indexes.obsidian.get_note_content_by_path",
            side_effect=self.store.get,
        ), patch(
            "app.indexes.obsidian.put_note",
            side_effect=put,
        ):
            yield

    def test_creates_year_and_month_indexes(self):
        with self._fake_obsidian():
            ensure_indexes("2027-01-15")
        self.assertEqual(
            set(self.store),
            {
                "55-sleepmon/index-2027.md",
                "55-sleepmon/2027/index-01.md",
            },
        )
        month = self.store["55-sleepmon/2027/index-01.md"]
        self.assertIn("Январь 2027", month)
        self.assertIn("янв. 2027", month)
        self.assertIn("index-2027", month)
        self.assertNotIn("__YEAR__", month)
        self.assertNotIn("__CREATED__", month)
        year = self.store["55-sleepmon/index-2027.md"]
        self.assertIn("2027", year)
        self.assertNotIn("__YEAR__", year)
        self.assertNotIn("__CREATED__", year)

    def test_existing_indexes_are_not_overwritten(self):
        self.store["55-sleepmon/index-2027.md"] = "OLD YEAR"
        self.store["55-sleepmon/2027/index-01.md"] = "OLD MONTH"
        with self._fake_obsidian():
            ensure_indexes("2027-01-15")
        self.assertEqual(self.store["55-sleepmon/index-2027.md"], "OLD YEAR")
        self.assertEqual(self.store["55-sleepmon/2027/index-01.md"], "OLD MONTH")
        self.assertEqual(self.puts, [])

    def test_second_run_is_idempotent(self):
        with self._fake_obsidian():
            ensure_indexes("2027-01-15")
            first = dict(self.store)
            puts_after_first = list(self.puts)
            ensure_indexes("2027-01-15")
        self.assertEqual(self.puts, puts_after_first)
        self.assertEqual(self.store, first)

    def test_sqlite_does_not_write_indexes(self):
        storage.STORAGE_SERVICE = "sqlite"
        with self._fake_obsidian():
            ensure_indexes("2027-01-15")
        self.assertEqual(self.store, {})
        self.assertEqual(self.puts, [])

    def test_render_month_index_uses_month_names(self):
        text = render_month_index("2027", 1, created="2027-01-01")
        self.assertIn("Январь 2027", text)
        self.assertIn("янв. 2027", text)
        self.assertNotIn("Декабрь", text)
        self.assertNotIn("__TITLE_MONTH_FULL__", text)
        self.assertNotIn("__HEADING_MONTH__", text)
        self.assertNotIn("__YEAR__", text)
        self.assertNotIn("__CREATED__", text)

    def test_render_year_index_uses_year(self):
        text = render_year_index("2027", created="2027-01-01")
        self.assertIn("2027г.", text)
        self.assertNotIn("__YEAR__", text)
        self.assertNotIn("__CREATED__", text)


class HtmlCacheTests(unittest.TestCase):
    def test_html_is_not_stored_by_the_browser(self):
        client = TestClient(app)
        response = client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("cache-control"), "no-store")


if __name__ == "__main__":
    unittest.main()