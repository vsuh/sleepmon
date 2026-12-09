"""
obsidian.py — клиент к Obsidian Local REST API.

Все операции с vault (чтение и запись заметок) проходят только через этот модуль.
Прямая файловая запись в vault намеренно не используется, чтобы Obsidian
видел изменения через свой live-кеш метаданных.

TLS-проверка отключена (verify=False), так как Obsidian использует
самоподписанный сертификат и трафик не покидает Docker-сеть.
"""

import logging
import httpx
from app.config import OBSIDIAN_BASE_URL, OBSIDIAN_API_KEY

logger = logging.getLogger(__name__)
_last_fetch_error: str | None = None


class ObsidianFetchError(Exception):
    """
    Заметка не может быть достоверно прочитана: Obsidian недоступен,
    вернул неожиданный статус, или сеть отвалилась.

    ВАЖНО: это НЕ означает "заметки не существует" — это означает
    "мы не знаем, есть ли там данные, и не должны их затирать".
    Отличается от обычного None (= заметки точно нет, 404), который
    безопасно трактовать как "новая заметка".
    """
    pass


def _note_path(date_str: str) -> str:
    """Вернуть путь к заметке в vault по дате в формате YYYY-MM-DD."""
    year = date_str[:4]
    month = date_str[5:7]
    return f"55-sleepmon/{year}/{month}/{date_str}.md"


def _get_note_content_by_path(path: str) -> str | None:
    """Read a note by its vault-relative path.

    Returns None only when Obsidian answers 404 (the note really is absent).
    Any other failure raises ObsidianFetchError so callers do not mistake
    "Obsidian is down" for "new note".
    """
    url = f"{OBSIDIAN_BASE_URL}/vault/{path}"
    headers = {"Authorization": f"Bearer {OBSIDIAN_API_KEY}"}

    try:
        with httpx.Client(verify=False) as client:
            response = client.get(url, headers=headers)
    except Exception as e:
        global _last_fetch_error
        error_text = str(e)
        if error_text != _last_fetch_error:
            logger.warning("Obsidian fetch failed: %s", error_text)
            _last_fetch_error = error_text
        raise ObsidianFetchError(error_text) from e

    if response.status_code == 200:
        _last_fetch_error = None
        return response.text
    if response.status_code == 404:
        return None

    # Любой другой статус (5xx, 401, таймаут плагина и т.п.) — тоже
    # трактуем как "не смогли прочитать", а НЕ как "заметки нет".
    raise ObsidianFetchError(f"Unexpected status {response.status_code} for {path}")


def get_note_content_by_path(path: str) -> str | None:
    """Read a note by its vault-relative path, or None if it does not exist."""
    return _get_note_content_by_path(path)


def get_note_content(date_str: str) -> str | None:
    """
    Прочитать содержимое заметки за указанную дату.

    Args:
        date_str: Дата в формате YYYY-MM-DD.

    Returns:
        Текст заметки в формате markdown, либо None если заметки
        действительно нет (404 от Obsidian).

    Raises:
        ObsidianFetchError: если Obsidian недоступен или вернул
            неожиданный статус — то есть мы НЕ можем достоверно сказать,
            есть заметка или нет. Вызывающий код не должен в этом случае
            молча трактовать это как "новая заметка", чтобы не затереть
            реальные данные, если она на самом деле существует.
    """
    return _get_note_content_by_path(_note_path(date_str))


def put_note(path: str, content: str) -> bool:
    """Создать или полностью перезаписать заметку по пути в vault.

    Использует PUT /vault/{path} — Obsidian Local REST API создаёт
    недостающие папки автоматически.

    Args:
        path: Путь заметки относительно корня vault, например
            "55-sleepmon/2026/12/2026-12-09.md".
        content: Полное содержимое файла (frontmatter + тело).

    Returns:
        True при успешном сохранении, False при ошибке.
    """
    url = f"{OBSIDIAN_BASE_URL}/vault/{path}"
    headers = {
        "Authorization": f"Bearer {OBSIDIAN_API_KEY}",
        "Content-Type": "text/markdown"
    }

    try:
        with httpx.Client(verify=False) as client:
            response = client.put(url, headers=headers, content=content.encode("utf-8"))
            return response.status_code in (200, 201, 204)
    except Exception as e:
        logger.warning("Error saving note %s to Obsidian: %s", path, e)
        return False


def save_note_content(date_str: str, content: str) -> bool:
    """
    Создать или полностью перезаписать заметку за указанную дату.

    Использует PUT /vault/{path} — Obsidian Local REST API создаёт
    недостающие папки автоматически.

    Args:
        date_str: Дата в формате YYYY-MM-DD.
        content: Полное содержимое файла (frontmatter + тело).

    Returns:
        True при успешном сохранении, False при ошибке.
    """
    return put_note(_note_path(date_str), content)
