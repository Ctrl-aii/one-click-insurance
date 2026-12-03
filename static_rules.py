"""Какие файлы сайт отдаёт браузеру.

Сервер раньше отдавал весь корень проекта, вместе с базой данных, кодом и .git.
Теперь наружу выходят только страницы, скрипты, стили и файлы условий из terms/.
"""

from pathlib import PurePosixPath

BLOCKED_DIRS = {"data", "tests", "eval", "docs", "__pycache__", "node_modules", "venv"}
BLOCKED_SUFFIXES = {
    ".py", ".pyc", ".sqlite3", ".db", ".md", ".txt", ".xlsx", ".toml", ".cfg",
    ".ini", ".env", ".yml", ".yaml", ".patch", ".log",
}


def is_public_path(path):
    parts = PurePosixPath(str(path).replace("\\", "/")).parts
    if not parts:
        return True
    if ".." in parts or any(part.startswith(".") for part in parts):
        return False
    if parts[0].lower() in BLOCKED_DIRS:
        return False
    return PurePosixPath(parts[-1]).suffix.lower() not in BLOCKED_SUFFIXES
