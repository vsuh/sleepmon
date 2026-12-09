"""Create Obsidian index notes when the first note of a month/year is saved.

The day-note write path already creates the month folder. These helpers add the
two index levels described in the task:

- 55-sleepmon/<YYYY>/index-<MM>.md — monthly table (index-12.md example);
- 55-sleepmon/index-<YYYY>.md — yearly index (index-2027.md example).

Both are written only when missing, so manual edits to an existing index are
never overwritten. The index creation is best-effort: the day note is already
saved, and a failed index write is logged and retried on the next save.
"""

from __future__ import annotations

import datetime
import logging
from pathlib import Path

from app import obsidian, storage

logger = logging.getLogger("sleepmon.indexes")

TEMPLATES = Path(__file__).with_name("templates")

# (month number, abbreviated title, full heading)
MONTHS = (
    (1, "янв", "Январь"),
    (2, "фев", "Февраль"),
    (3, "мар", "Март"),
    (4, "апр", "Апрель"),
    (5, "май", "Май"),
    (6, "июн", "Июнь"),
    (7, "июл", "Июль"),
    (8, "авг", "Август"),
    (9, "сен", "Сентябрь"),
    (10, "окт", "Октябрь"),
    (11, "ноя", "Ноябрь"),
    (12, "дек", "Декабрь"),
)


def _read_template(name: str) -> str:
    return (TEMPLATES / name).read_text(encoding="utf-8")


def render_month_index(year: str, month: str | int, created: str | None = None) -> str:
    """Render the monthly index for ``year``/``month`` (1-12)."""
    month_num = int(month)
    if not 1 <= month_num <= 12:
        raise ValueError(f"month must be 1..12, got {month!r}")
    _, abbrev, full = MONTHS[month_num - 1]
    year = str(year)
    created = created or datetime.date.today().isoformat()
    title_month = f"{abbrev}. {year}"
    return (
        _read_template("index-month.md")
        .replace("__TITLE_MONTH_FULL__", title_month)
        .replace("__HEADING_MONTH__", full)
        .replace("__YEAR__", year)
        .replace("__CREATED__", created)
    )


def render_year_index(year: str, created: str | None = None) -> str:
    """Render the yearly index for ``year``."""
    year = str(year)
    created = created or datetime.date.today().isoformat()
    return (
        _read_template("index-year.md")
        .replace("__YEAR__", year)
        .replace("__CREATED__", created)
    )


def ensure_indexes(date_str: str) -> None:
    """Create the year and month index notes for ``date_str`` if they are missing.

    Safe to call on every save/sync: existing files are left untouched. Errors
    are logged, not raised, because the day note is the primary write.
    """
    if storage.STORAGE_SERVICE != "obsidian":
        return

    try:
        datetime.date.fromisoformat(date_str)
    except ValueError:
        logger.warning("Invalid date for index creation: %s", date_str)
        return

    year = date_str[:4]
    month = int(date_str[5:7])
    created = datetime.date.today().isoformat()

    year_path = f"55-sleepmon/index-{year}.md"
    try:
        if obsidian.get_note_content_by_path(year_path) is None:
            content = render_year_index(year, created)
            if not obsidian.put_note(year_path, content):
                logger.warning("Could not create year index %s", year_path)
    except Exception:
        logger.exception("Could not ensure year index %s", year_path)

    month_path = f"55-sleepmon/{year}/index-{month:02d}.md"
    try:
        if obsidian.get_note_content_by_path(month_path) is None:
            content = render_month_index(year, month, created)
            if not obsidian.put_note(month_path, content):
                logger.warning("Could not create month index %s", month_path)
    except Exception:
        logger.exception("Could not ensure month index %s", month_path)