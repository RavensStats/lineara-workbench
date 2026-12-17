"""Rows for MySQL tests (RUN_MYSQL_TESTS=1): users, an edition with one box, an analysis, and a
cleanup that can remove releases (which the database otherwise keeps forever)."""

import json
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

from backend.app.data_controller.data_controller import DataController

DB = DataController()


def run(query: str, params: tuple = (), fetch: bool = False):
    with DB.connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(query, params)
            return cursor.fetchall() if fetch else cursor.lastrowid
        finally:
            cursor.close()


def a_user(prefix: str = "sm") -> int:
    name = f"{prefix}-{uuid4().hex}"
    return run(
        "INSERT INTO `user` (email, username, password, created_at) VALUES (%s, %s, 'x', %s)",
        (f"{name}@ase3.com", name, datetime(2020, 1, 1)),
    )


def an_edition(owner_id: int, slug: str = "HT-1") -> int:
    stamp = datetime(2026, 12, 1)
    set_id = run(
        "INSERT INTO box_set (owner_id, analysis_id, tablet_slug, title, kind, merged_from, start, version, "
        "width, height, created_at, updated_at) VALUES (%s, NULL, %s, 'Agreed', 'edition', '[]', 'scholar', 0, "
        "1000, 500, %s, %s)",
        (owner_id, slug, stamp, stamp),
    )
    run(
        "INSERT INTO box (set_id, x, y, w, h, sign, origin, original_x, original_y, original_w, original_h, "
        "model_sign, candidates, marks) VALUES (%s, 0.1, 0.1, 0.1, 0.2, 'AB77', 'scholar', 0.1, 0.1, 0.1, 0.2, "
        "'AB77', '[]', '{}')",
        (set_id,),
    )
    return set_id


def an_analysis(user_id: int) -> int:
    return run(
        "INSERT INTO analysis (user_id, created_at, filename, format, size_bytes, result_json) "
        "VALUES (%s, %s, 'tablet.png', 'PNG', 10, %s)",
        (user_id, datetime(2026, 12, 1), json.dumps({"signs": []})),
    )


def a_correction(analysis_id: int, author_id: int, sign_id: int = 1, proposed: str = "AB59") -> int:
    return run(
        "INSERT INTO sign_correction (analysis_id, author_id, created_at, sign_id, box_x, box_y, box_w, box_h, "
        "original_sign, original_label, original_confidence, model_version, image_width, image_height, "
        "proposed_sign) VALUES (%s, %s, %s, %s, 0, 0, 1, 1, 'AB81', 'AB81', 50, 'v1', 8, 8, %s)",
        (analysis_id, author_id, datetime(2026, 12, 1), sign_id, proposed),
    )


def snapshot(set_id: int, version: int) -> dict:
    return {
        "tablet": "HT-1",
        "title": "Agreed",
        "notes": None,
        "version": version,
        "width": 1000,
        "height": 500,
        "boxes": [{"id": set_id, "sign": "AB77"}],
        "merged_from": [],
        "contributors": [],
    }


def remove(user_ids: list[int]) -> None:
    """Delete the users and everything of theirs, releases included (the purge switch)."""
    if not user_ids:
        return
    marks = ", ".join(["%s"] * len(user_ids))
    with DB.connection() as connection:
        cursor = connection.cursor()
        try:
            sets = f"SELECT id FROM box_set WHERE owner_id IN ({marks})"
            releases = f"SELECT id FROM edition_release WHERE set_id IN ({sets})"
            cursor.execute(
                f"DELETE FROM edition_vote WHERE release_id IN ({releases})", tuple(user_ids)
            )
            cursor.execute(
                f"DELETE FROM edition_override WHERE release_id IN ({releases})", tuple(user_ids)
            )
            cursor.execute("SET @edition_release_purge = 1")
            cursor.execute(f"DELETE FROM edition_release WHERE set_id IN ({sets})", tuple(user_ids))
            cursor.execute("SET @edition_release_purge = NULL")
            cursor.execute(f"DELETE FROM `user` WHERE id IN ({marks})", tuple(user_ids))
        finally:
            cursor.close()


@contextmanager
def people(count: int, prefix: str = "sm"):
    users = []
    try:
        for _ in range(count):
            users.append(a_user(prefix))
        yield users
    finally:
        remove(users)
