import unittest
import os
import tempfile
import shutil
import datetime
from unittest.mock import patch

import yaml
import app.storage as storage

from app.storage import _merge_obsidian_owned_fields


class MergeObsidianOwnedFieldsTests(unittest.TestCase):
    def metadata(self, content):
        _, raw, _ = content.split("---", 2)
        return yaml.safe_load(raw) or {}

    def test_missing_form_fields_are_restored_from_sqlite(self):
        sqlite_note = (
            "---\n"
            "project: sleepmon\n"
            "created: 2026-10-17\n"
            "sleep_hours: 8.5\n"
            "alco: false\n"
            "well_being: 9\n"
            "sleep_quality: 8\n"
            "---\n\n## Заметки\n\nТекст из Obsidian\n"
        )
        obsidian_note = (
            "---\n"
            "project: sleepmon\n"
            "created: 2026-10-17\n"
            "sleep_hours: 8.5\n"
            "---\n\n## Заметки\n\nТекст из Obsidian\n"
        )

        merged = _merge_obsidian_owned_fields(sqlite_note, obsidian_note)
        metadata = self.metadata(merged)

        self.assertIs(metadata["alco"], False)
        self.assertEqual(metadata["well_being"], 9)
        self.assertEqual(metadata["sleep_quality"], 8)
        self.assertIn("Текст из Obsidian", merged)

    def test_present_form_fields_in_obsidian_override_sqlite(self):
        sqlite_note = (
            "---\n"
            "alco: false\n"
            "well_being: 4\n"
            "sleep_quality: 5\n"
            "---\n\nSQLite body\n"
        )
        obsidian_note = (
            "---\n"
            "alco: true\n"
            "well_being: 8\n"
            "sleep_quality: 9\n"
            "---\n\nObsidian body\n"
        )

        merged = _merge_obsidian_owned_fields(sqlite_note, obsidian_note)
        metadata = self.metadata(merged)

        self.assertIs(metadata["alco"], True)
        self.assertEqual(metadata["well_being"], 8)
        self.assertEqual(metadata["sleep_quality"], 9)
        self.assertIn("Obsidian body", merged)
        self.assertNotIn("SQLite body", merged)

    def test_weight_in_obsidian_overrides_empty_sqlite_value(self):
        sqlite_note = "---\nproject: sleepmon\nweight: 0\n---\n\n## Заметки\n\n"
        obsidian_note = "---\nproject: sleepmon\nweight: 85\n---\n\n## Заметки\n\n"

        merged = _merge_obsidian_owned_fields(sqlite_note, obsidian_note)
        metadata = self.metadata(merged)

        self.assertEqual(metadata["weight"], 85)

    def test_sync_month_updates_primary_sqlite_with_obsidian_weight(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old_service = storage.STORAGE_SERVICE
        old_path = storage.SQLITE_PATH
        self.addCleanup(setattr, storage, "STORAGE_SERVICE", old_service)
        self.addCleanup(setattr, storage, "SQLITE_PATH", old_path)
        storage.STORAGE_SERVICE = "sqlite"
        storage.SQLITE_PATH = os.path.join(tmp, "test.db")

        sqlite_note = "---\nproject: sleepmon\nsleep_hours: 8\nweight: 0\n---\n\n## Заметки\n\n"
        obsidian_note = "---\nproject: sleepmon\nsleep_hours: 7\nweight: 85\n---\n\n## Заметки\n\n"
        storage.sqlite_save("2026-12-14", sqlite_note)
        store = {}

        def put(path, content):
            store[path] = content
            return True

        with patch(
            "app.storage.obsidian.get_note_content",
            return_value=obsidian_note,
        ), patch(
            "app.storage.obsidian.put_note",
            side_effect=put,
        ):
            storage.sync_month("2026-12", through_date=datetime.date(2026, 12, 14))

        primary = storage.sqlite_get("2026-12-14")
        metadata = yaml.safe_load(primary.split("---", 2)[1])
        self.assertEqual(metadata["weight"], 85)
        self.assertEqual(metadata["sleep_hours"], 8)

    def test_sync_note_repairs_empty_fields_in_both_backends(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old_service = storage.STORAGE_SERVICE
        old_path = storage.SQLITE_PATH
        self.addCleanup(setattr, storage, "STORAGE_SERVICE", old_service)
        self.addCleanup(setattr, storage, "SQLITE_PATH", old_path)
        storage.STORAGE_SERVICE = "sqlite"
        storage.SQLITE_PATH = os.path.join(tmp, "test.db")

        storage.sqlite_save(
            "2026-12-14",
            "---\nproject: sleepmon\nsleep_hours: 8\nweight: 85\n---\n\n## Заметки\n\n",
        )
        obsidian_note = (
            "---\n"
            "project: sleepmon\n"
            "sleep_hours: 0\n"
            "weight: 85\n"
            "---\n\n## Заметки\n\n"
        )

        store = {}

        def put(path, content):
            store[path] = content
            return True

        with patch(
            "app.storage.obsidian.get_note_content",
            return_value=obsidian_note,
        ), patch(
            "app.storage.obsidian.put_note",
            side_effect=put,
        ):
            result = storage.sync_note("2026-12-14")

        self.assertTrue(result["updated_secondary"])
        primary = yaml.safe_load(
            storage.sqlite_get("2026-12-14").split("---", 2)[1]
        )
        self.assertEqual(primary["sleep_hours"], 8)
        secondary = yaml.safe_load(
            store["55-sleepmon/2026/12/2026-12-14.md"].split("---", 2)[1]
        )
        self.assertEqual(secondary["sleep_hours"], 8)

    def test_absent_obsidian_note_keeps_sqlite_body(self):
        sqlite_note = (
            "---\nproject: sleepmon\nsleep_hours: 8\n---\n\n## Заметки\n\nмоя заметка\n"
        )
        merged = _merge_obsidian_owned_fields(sqlite_note, None)
        self.assertIn("моя заметка", merged)
        self.assertEqual(self.metadata(merged)["sleep_hours"], 8)

    def test_sync_note_bootstraps_obsidian_from_sqlite_when_absent(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old_service = storage.STORAGE_SERVICE
        old_path = storage.SQLITE_PATH
        self.addCleanup(setattr, storage, "STORAGE_SERVICE", old_service)
        self.addCleanup(setattr, storage, "SQLITE_PATH", old_path)
        storage.STORAGE_SERVICE = "sqlite"
        storage.SQLITE_PATH = os.path.join(tmp, "test.db")

        storage.sqlite_save(
            "2026-12-14",
            "---\nproject: sleepmon\nsleep_hours: 8\n---\n\n## Заметки\n\nмоя заметка\n",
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
            result = storage.sync_note("2026-12-14")

        self.assertTrue(result["updated_secondary"])
        secondary = store["55-sleepmon/2026/12/2026-12-14.md"]
        self.assertIn("моя заметка", secondary)
        self.assertIn("моя заметка", storage.sqlite_get("2026-12-14"))


if __name__ == "__main__":
    unittest.main()
