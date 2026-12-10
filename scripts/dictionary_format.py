"""Compatibility contract for SQLite dictionaries consumed by Ghostwriter."""

import sqlite3


# Bump for incompatible changes to the schema, stored keys or query semantics.
DATABASE_FORMAT_VERSION = 3


def require_current_database_format(connection: sqlite3.Connection) -> None:
    (actual,) = connection.execute("PRAGMA user_version").fetchone()
    if actual != DATABASE_FORMAT_VERSION:
        raise ValueError(
            f"incompatible dictionary format {actual}; expected {DATABASE_FORMAT_VERSION}"
        )
