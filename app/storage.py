"""Storage backends for Sleep Monitor.

The configured STORAGE_SERVICE is the source used by /save and /sync.
The other backend remains available for the monthly reconciliation.
"""

from __future__ import annotations

import datetime
import logging
import os
import sqlite3
from pathlib import Path
from typing import Callable

import yaml

from app import obsidian
from app.note_template import NOTES_TEMPLATE
from app.obsidian import ObsidianFetchError
from app.notes_view import ensure_note_dataview_block

logger = logging.getLogger("sleepmon.storage")

STORAGE_SERVICE = os.getenv("STORAGE_SERVICE", "obsidian").strip().lower()
SQLITE_PATH = os.getenv("SLEEPMON_SQLITE_PATH", "/data/sleepmon.db")

if STORAGE_SERVICE not in {"sqlite", "obsidian"}:
    raise ValueError("STORAGE_SERVICE must be either 'sqlite' or 'obsidian'")


def _db() -> sqlite3.Connection:
    path = Path(SQLITE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS notes (
            date TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_runs (
            month TEXT PRIMARY KEY,
            completed_at TEXT NOT NULL
        )
        """
    )
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(sync_runs)").fetchall()
    }
    if "source_service" not in columns:
        connection.execute(
            "ALTER TABLE sync_runs ADD COLUMN source_service TEXT NOT NULL DEFAULT 'obsidian'"
        )
    connection.commit()
    return connection


def sqlite_get(date_str: str) -> str | None:
    with _db() as db:
        row = db.execute("SELECT content FROM notes WHERE date = ?", (date_str,)).fetchone()
        return row["content"] if row else None


def sqlite_save(date_str: str, content: str) -> bool:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with _db() as db:
        db.execute(
            """
            INSERT INTO notes(date, content, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                content = excluded.content,
                updated_at = excluded.updated_at
            """,
            (date_str, content, now),
        )
        db.commit()
    return True


def _backend(service: str) -> tuple[Callable[[str], str | None], Callable[[str, str], bool]]:
    if service == "sqlite":
        return sqlite_get, sqlite_save
    return obsidian.get_note_content, obsidian.save_note_content


def get_note_content(date_str: str) -> str | None:
    getter, _ = _backend(STORAGE_SERVICE)
    return getter(date_str)


def save_note_content(date_str: str, content: str) -> bool:
    _, saver = _backend(STORAGE_SERVICE)
    return _save_note(date_str, content, saver)


def _save_note(date_str: str, content: str, saver) -> bool:
    """Write a daily note and guarantee its dataview summary block.

    The block is added on the storage write path itself, not only in the HTTP
    handlers, so a new note created through any caller of this function (or
    through a monthly sync) has the summary even if the caller did not ensure
    it. Existing blocks are preserved unchanged.
    """
    return saver(date_str, ensure_note_dataview_block(content, NOTES_TEMPLATE))


def _other_service() -> str:
    return "sqlite" if STORAGE_SERVICE == "obsidian" else "obsidian"


def _month_dates(month: str, through_date: datetime.date | None = None) -> list[str]:
    first = datetime.date.fromisoformat(f"{month}-01")
    if first.month == 12:
        next_month = datetime.date(first.year + 1, 1, 1)
    else:
        next_month = datetime.date(first.year, first.month + 1, 1)
    last = next_month - datetime.timedelta(days=1)

    if through_date is not None:
        last = min(last, through_date)

    if last < first:
        return []

    days = (last - first).days + 1
    return [(first + datetime.timedelta(days=i)).isoformat() for i in range(days)]


def _previous_month(today: datetime.date | None = None) -> str:
    today = today or datetime.date.today()
    first = today.replace(day=1)
    previous = first - datetime.timedelta(days=1)
    return previous.strftime("%Y-%m")


def _sync_run_exists(month: str) -> bool:
    with _db() as db:
        return db.execute(
            "SELECT 1 FROM sync_runs WHERE month = ? AND source_service = ?",
            (month, STORAGE_SERVICE),
        ).fetchone() is not None


def _mark_sync_run(month: str) -> None:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with _db() as db:
        db.execute("DELETE FROM sync_runs WHERE month = ?", (month,))
        db.execute(
            """
            INSERT INTO sync_runs(month, completed_at, source_service)
            VALUES (?, ?, ?)
            """,
            (month, now, STORAGE_SERVICE),
        )
        db.commit()


def _merge_obsidian_owned_fields(source_content: str, obsidian_content: str | None) -> str:
    """Keep manually owned fields and the note body exclusively from Obsidian.

    Automated metrics come from the configured primary backend. When the
    primary backend is SQLite, reconciliation must not overwrite the user's
    Obsidian-only fields/body with stale or default values stored in SQLite.
    When Obsidian has no note at all, the SQLite copy is the only remaining
    state: its body is preserved and reconciliation bootstraps Obsidian from it.
    """
    def split_note(content: str, label: str) -> tuple[dict, str]:
        if not content.startswith("---"):
            raise RuntimeError(f"Cannot safely merge {label}: missing YAML frontmatter")
        parts = content.split("---", 2)
        if len(parts) < 3:
            raise RuntimeError(f"Cannot safely merge {label}: incomplete YAML frontmatter")
        try:
            metadata = yaml.safe_load(parts[1]) or {}
        except yaml.YAMLError as exc:
            raise RuntimeError(f"Cannot safely merge {label}: invalid YAML frontmatter") from exc
        if not isinstance(metadata, dict):
            raise RuntimeError(f"Cannot safely merge {label}: frontmatter is not a mapping")
        return metadata, parts[2]

    source_metadata, source_body = split_note(source_content, "SQLite note")
    if obsidian_content is not None:
        obsidian_metadata, obsidian_body = split_note(obsidian_content, "Obsidian note")
    else:
        # No Obsidian note: the SQLite copy is the only remaining state. Keep its
        # body so reconciliation bootstraps Obsidian from it instead of wiping the
        # text (owner's decision 30.12.2026).
        obsidian_metadata, obsidian_body = {}, source_body

    restored_missing_fields = []
    for key in ("alco", "well_being", "sleep_quality", "weight"):
        # SQLite is authoritative for the complete daily form. Obsidian may
        # override these user-entered fields when the key is present, but a
        # missing key is not a deletion signal: retain the SQLite value.
        if key in obsidian_metadata:
            source_metadata[key] = obsidian_metadata[key]
        elif key in source_metadata:
            restored_missing_fields.append(key)

    if restored_missing_fields:
        logger.warning(
            "Obsidian frontmatter is missing SQLite-backed form fields %s; "
            "restoring them from SQLite",
            sorted(restored_missing_fields),
        )

    # Card styling lives only in the Obsidian note; keep it when merging.
    if obsidian_metadata.get("cssclasses"):
        source_metadata["cssclasses"] = obsidian_metadata["cssclasses"]
    elif "cssclasses" not in source_metadata:
        source_metadata["cssclasses"] = ["sm-record"]

    yaml_content = yaml.safe_dump(source_metadata, sort_keys=False, allow_unicode=True)
    return f"---\n{yaml_content}---{obsidian_body}"


def _merge_missing_fields(primary_content: str, secondary_content: str | None) -> str:
    """Fill zero/missing fields in primary from secondary without overwriting primary values."""
    def split_note(content: str, label: str) -> tuple[dict, str]:
        if not content.startswith("---"):
            raise RuntimeError(f"Cannot safely merge {label}: missing YAML frontmatter")
        parts = content.split("---", 2)
        if len(parts) < 3:
            raise RuntimeError(f"Cannot safely merge {label}: incomplete YAML frontmatter")
        metadata = yaml.safe_load(parts[1]) or {}
        if not isinstance(metadata, dict):
            raise RuntimeError(f"Cannot safely merge {label}: frontmatter is not a mapping")
        return metadata, parts[2]

    primary_metadata, primary_body = split_note(primary_content, "primary note")
    if secondary_content is None:
        return primary_content
    secondary_metadata, secondary_body = split_note(secondary_content, "secondary note")

    for key, value in secondary_metadata.items():
        primary_value = primary_metadata.get(key)
        if primary_value in (None, "", 0) and value not in (None, "", 0):
            primary_metadata[key] = value

    if not primary_body.strip():
        primary_body = secondary_body

    yaml_content = yaml.safe_dump(primary_metadata, sort_keys=False, allow_unicode=True)
    return f"---\n{yaml_content}---{primary_body}"


def sync_note(date_str: str) -> dict:
    """Reconcile one daily note across both backends after a primary /sync write."""
    primary_get, primary_save = _backend(STORAGE_SERVICE)
    secondary_name = _other_service()
    secondary_get, secondary_save = _backend(secondary_name)

    primary = primary_get(date_str)
    secondary = secondary_get(date_str)
    if primary is None:
        if secondary is None:
            return {"date": date_str, "status": "missing"}
        if not _save_note(date_str, secondary, primary_save):
            raise RuntimeError(f"Failed to bootstrap {date_str} into {STORAGE_SERVICE}")
        primary = secondary

    if STORAGE_SERVICE == "sqlite" and secondary_name == "obsidian":
        target_content = _merge_obsidian_owned_fields(primary, secondary)
    else:
        target_content = _merge_missing_fields(primary, secondary)

    updated_primary = False
    updated_secondary = False
    if target_content != primary:
        if not _save_note(date_str, target_content, primary_save):
            raise RuntimeError(f"Failed to update {STORAGE_SERVICE} for {date_str}")
        updated_primary = True
    if target_content != secondary:
        if not _save_note(date_str, target_content, secondary_save):
            raise RuntimeError(f"Failed to update {secondary_name} for {date_str}")
        updated_secondary = True

    return {
        "date": date_str,
        "status": "synced",
        "source": STORAGE_SERVICE,
        "updated_primary": updated_primary,
        "updated_secondary": updated_secondary,
    }


def sync_month(
    month: str,
    force: bool = False,
    through_date: datetime.date | None = None,
) -> dict:
    """Reconcile one calendar month between the two storage backends.

    STORAGE_SERVICE wins when both backends contain a note. If only one side
    contains a note, it is copied to the other side. This makes switching the
    configured backend safe and also bootstraps SQLite from an existing vault.
    """
    partial_month = through_date is not None and month == through_date.strftime("%Y-%m")

    # A current-month sync is intentionally partial (from the 1st through
    # today), so it must not be suppressed by the monthly completion marker.
    # Previous/complete months can still use the marker normally.
    if not force and not partial_month and _sync_run_exists(month):
        return {"month": month, "status": "already_synced", "copied": 0, "missing": 0}

    primary_get, primary_save = _backend(STORAGE_SERVICE)
    secondary_name = _other_service()
    secondary_get, secondary_save = _backend(secondary_name)

    copied = 0
    missing = 0

    for date_str in _month_dates(month, through_date=through_date):
        primary = primary_get(date_str)
        secondary = secondary_get(date_str)

        if primary is not None:
            target_content = primary
            if STORAGE_SERVICE == "sqlite" and secondary_name == "obsidian":
                target_content = _merge_obsidian_owned_fields(primary, secondary)

                # Obsidian owns manual fields/body when SQLite is primary.
                # Update both sides so a manual reconciliation also repairs the
                # SQLite copy instead of leaving weight/manual fields missing
                # until the next /save.
                if primary != target_content:
                    if not _save_note(date_str, target_content, primary_save):
                        raise RuntimeError(
                            f"Failed to update {STORAGE_SERVICE} for {date_str}"
                        )

            if secondary != target_content:
                if not _save_note(date_str, target_content, secondary_save):
                    raise RuntimeError(
                        f"Failed to write {date_str} to {secondary_name}"
                    )
                copied += 1
        elif secondary is not None:
            if not _save_note(date_str, secondary, primary_save):
                raise RuntimeError(
                    f"Failed to bootstrap {date_str} into {STORAGE_SERVICE}"
                )
            copied += 1
        else:
            missing += 1

    if not partial_month:
        _mark_sync_run(month)

    result = {
        "month": month,
        "status": "synced",
        "source": STORAGE_SERVICE,
        "target": secondary_name,
        "through_date": through_date.isoformat() if through_date else None,
        "copied": copied,
        "missing": missing,
    }
    logger.info("Monthly storage sync completed: %s", result)
    return result


def sync_previous_month(force: bool = False) -> dict:
    return sync_month(_previous_month(), force=force)


def sync_recent_months() -> dict:
    """Reconcile the current month through today and the previous month.

    Each month is isolated: a temporary failure in one backend/month must not
    prevent the other month from being reconciled.
    """
    today = datetime.date.today()
    current_month = today.strftime("%Y-%m")
    previous_month = _previous_month(today)

    logger.info(
        "Starting recent storage sync: current=%s through=%s, previous=%s",
        current_month,
        today.isoformat(),
        previous_month,
    )

    results: dict[str, dict] = {}

    try:
        results["current"] = sync_month(
            current_month,
            force=True,
            through_date=today,
        )
    except Exception as exc:
        logger.warning(
            "Current-month storage sync failed for %s through %s: %s",
            current_month,
            today.isoformat(),
            exc,
        )
        results["current"] = {
            "month": current_month,
            "status": "error",
            "through_date": today.isoformat(),
            "error": str(exc),
        }

    try:
        results["previous"] = sync_month(previous_month, force=True)
    except Exception as exc:
        logger.warning(
            "Previous-month storage sync failed for %s: %s",
            previous_month,
            exc,
        )
        results["previous"] = {
            "month": previous_month,
            "status": "error",
            "through_date": None,
            "error": str(exc),
        }

    logger.info("Recent storage sync finished: %s", results)

    failed = [name for name, result in results.items() if result.get("status") == "error"]
    if failed:
        raise RuntimeError(
            "Recent storage sync failed for: " + ", ".join(failed)
        )

    return results


def startup_sync() -> None:
    """Synchronize the previous month once after startup when needed."""
    try:
        sync_previous_month()
    except Exception:
        logger.exception("Monthly storage sync failed")
