import os
import re
from contextlib import contextmanager
from typing import Iterator

import mysql.connector
from mysql.connector.connection import MySQLConnection


class Conflict(Exception):
    """A row was not in the state a transition expected (someone else changed it first, or the
    transition was already made). Routes answer 409."""


_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _name(name: str) -> str:
    # Table and column names come from code, never from a request; refuse anything else anyway.
    if not _NAME.match(name):
        raise ValueError(f"Not a plain SQL name: {name!r}")
    return f"`{name}`"


def transition(cursor, table: str, key: dict, expected: dict, changes: dict) -> None:
    """Move one row from an expected state to a new one, atomically:

        UPDATE table SET changes WHERE key AND expected

    and raise Conflict unless exactly one row matched. The comparison is NULL-safe (`<=>`), so
    expected={"cleared_at": None} means "not cleared yet". Run it on the cursor of the transaction
    that also made the related checks and writes, so the guard and the write cannot be split.

    MySQL reports *changed* rows by default; a transition always changes the row (from != to),
    so rowcount 0 means the row was missing or in another state.
    """
    if not changes or not key:
        raise ValueError("transition() needs a key and at least one change")
    sets = ", ".join(f"{_name(column)} = %s" for column in changes)
    where = " AND ".join(f"{_name(column)} <=> %s" for column in (*key, *expected))
    cursor.execute(
        f"UPDATE {_name(table)} SET {sets} WHERE {where}",
        (*changes.values(), *key.values(), *expected.values()),
    )
    if cursor.rowcount != 1:
        raise Conflict()


class DataController:
    """
    Base class responsible for opening/closing MySQL connections.
    """

    def __init__(self) -> None:
        self.config = {
            "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
            "port": int(os.getenv("MYSQL_PORT", "3306")),
            "user": os.getenv("MYSQL_USER", "ase"),
            "password": os.getenv("MYSQL_PASSWORD", "ase"),
            "database": os.getenv("MYSQL_DATABASE", "ase3"),
            "connection_timeout": 5,
        }

    @contextmanager
    def connection(self) -> Iterator[MySQLConnection]:
        connection = mysql.connector.connect(**self.config)
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
