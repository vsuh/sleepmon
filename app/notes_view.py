"""Keeps the dataview summary block of a daily note out of the web form's "Заметки" field,
and puts it back (or restores it) when the note is written.
"""

from __future__ import annotations

import re

# A fenced ```dataview ... ``` block: the opening fence on its own line, the closing fence on its own line.
_DATAVIEW_BLOCK = re.compile(r"^```dataview[^\n]*\n.*?^```[ \t]*$", re.DOTALL | re.MULTILINE)


def split_dataview(notes: str | None) -> tuple[str, str]:
    """Split a note body into (dataview block, the rest).

    The first dataview block is taken out; the rest is the user's own text, stripped of
    surrounding blank lines. Without a block the first part is empty.
    """
    text = (notes or "").replace("\r\n", "\n")
    match = _DATAVIEW_BLOCK.search(text)
    if match is None:
        return "", text.strip()
    before, after = text[: match.start()].strip(), text[match.end():].strip()
    return match.group(0), "\n\n".join(part for part in (before, after) if part)


def join_dataview(block: str, text: str | None) -> str:
    """Put the dataview block in front of the user's text again (blank line between)."""
    text = (text or "").replace("\r\n", "\n").strip()
    if not block:
        return text
    if not text:
        return block
    return f"{block}\n\n{text}"


def ensure_dataview_block(notes: str | None, template: str) -> str:
    """Return the notes body with a dataview summary block.

    An existing block is kept exactly as it is (including its position); only a
    body without any dataview block gets the template block in front. This is
    used on write paths so a note created before the template existed still
    gets the summary instead of staying without one.
    """
    block, _ = split_dataview(notes)
    if block:
        return notes or ""
    return join_dataview(template, notes)


def ensure_note_dataview_block(content: str | None, template: str) -> str:
    """Add the dataview block to a complete note (frontmatter + body).

    This is the single place used by the storage write path, so every new note
    written through it gets the summary block even if a caller forgot to pass
    it to ``ensure_dataview_block``. The block is inserted after the
    ``## Заметки`` heading; an existing block is preserved unchanged.
    """
    if not content:
        return content or ""
    if not content.startswith("---"):
        return content
    parts = content.split("---", 2)
    if len(parts) < 3:
        return content
    frontmatter, body = parts[1], parts[2]
    marker = "## Заметки"
    idx = body.find(marker)
    if idx == -1:
        return content
    head = body[:idx]
    rest = body[idx + len(marker):].lstrip("\n")
    ensured = ensure_dataview_block(rest, template)
    return f"---{frontmatter}---{head}{marker}\n\n{ensured}"
