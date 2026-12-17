#!/usr/bin/env python3
"""Fail when init.sql and the migrations describe different schemas.

A new database is made from init.sql; an existing one is brought up to date by the
migrations. Both must end up the same, or a deployment that migrates differs from a fresh one
(and from what the tests ran against). This builds both on a MySQL server and compares
information_schema: tables, columns (type, null, default, extra, generated expression,
collation), indexes, foreign keys (columns, target, rules), CHECK constraints and triggers.
Names MySQL generates (`*_ibfk_N`, `*_chk_N`) and column order are not compared.

    python scripts/schema_drift.py --mysql "docker exec -i ase-mysql mysql -uroot -proot"

--mysql is the command that runs the mysql client (it is needed for DELIMITER); the comparison
connects with mysql-connector to MYSQL_HOST/MYSQL_PORT as root (MYSQL_ROOT_PASSWORD).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATABASE = ROOT / "backend" / "app" / "database"

# Every migration, in the order a database created before it has to apply them: file-name order
# (CONTRIBUTING.md, "Database migrations"). A test
# (backend/tests/test_schema_files.py) fails if a .sql file in a migration folder is missing here.
MIGRATIONS = [
    "base/000_base_user.sql",
    "migration-17/017_history.sql",
    "fix-29/029_fix_29.sql",
    "migration-52/052_sign_correction.sql",
    "migration-53/053_glyph_annotations.sql",
    "migration-60/060-migration.sql",
    "migration-60/061-community.sql",
    "migration-60/074-symbol-discussions.sql",
    "migration-60/075-community-pagination.sql",
    "migration-60/076-community-votes.sql",
    "migration-80/080_user_roles.sql",
    "migration-83/083_box_sets.sql",
    "migration-84/084_box_set_sharing.sql",
    "migration-86/086_box_comments.sql",
    "migration-workbench/201_box_set_versions.sql",
    "migration-workbench/202_box_set_editions.sql",
    "migration-workbench/203_edition_releases_votes.sql",
    "migration-workbench/204_glyph_seen.sql",
    "migration-workbench/205_box_marks.sql",
    "migration-workbench/206_tablet_bookmarks.sql",
    "migration-workbench/207_notifications.sql",
    "migration-integrity/301_state_machine_integrity.sql",
    "migration-integrity/302_state_machine_followups.sql",
    "migration-invites/303_invites.sql",
    "migration-auth/401_password_reset.sql",
    "migration-auth/402_retire_dev_account.sql",
    "migration-privacy/501_privacy_moderation.sql",
    "migration-accounts/601_account_states.sql",
]
# Migrations written to be run once (they say so at the top); every other one must be safe to
# run again, and the check applies those a second time to prove it.
RUN_ONCE = {
    "fix-29/029_fix_29.sql",
    "migration-60/074-symbol-discussions.sql",
    "migration-60/075-community-pagination.sql",
}
FRESH, MIGRATED = "drift_fresh", "drift_migrated"
GENERATED_NAME = re.compile(r"_(ibfk|chk)_\d+$")


def retarget(sql: str, database: str) -> str:
    """The files name the application database (ase3); point them at `database`."""
    sql = re.sub(
        r"(?im)^\s*CREATE DATABASE IF NOT EXISTS\s+`?ase3`?",
        f"CREATE DATABASE IF NOT EXISTS {database}",
        sql,
    )
    return re.sub(r"(?im)^\s*USE\s+`?ase3`?\s*;", f"USE {database};", sql)


def load(mysql: list[str], database: str, files: list[Path]) -> None:
    for path in files:
        sql = f"USE {database};\n" + retarget(path.read_text(encoding="utf-8"), database)
        done = subprocess.run(mysql, input=sql, text=True, capture_output=True, check=False)
        if done.returncode != 0:
            sys.exit(f"{path.relative_to(ROOT)} failed on {database}:\n{done.stderr.strip()}")


def snapshot(cursor, database: str) -> dict[str, list]:
    def rows(query: str) -> list[tuple]:
        cursor.execute(query, (database,))
        return sorted(tuple("" if v is None else str(v) for v in row) for row in cursor.fetchall())

    def named(name: str) -> str:
        return "" if GENERATED_NAME.search(name) else name

    tables = rows(
        "SELECT TABLE_NAME, ENGINE, TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s"
    )
    columns = rows(
        "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, EXTRA, "
        "GENERATION_EXPRESSION, CHARACTER_SET_NAME, COLLATION_NAME "
        "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s"
    )
    cursor.execute(
        "SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, SEQ_IN_INDEX, COLUMN_NAME, SUB_PART "
        "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = %s ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX",
        (database,),
    )
    grouped: dict[tuple, list] = {}
    for table, index, non_unique, _seq, column, sub_part in cursor.fetchall():
        grouped.setdefault((table, index, str(non_unique)), []).append(
            f"{column}({sub_part})" if sub_part else column
        )
    # Index names are compared too: code and migrations refer to them (DROP INDEX, hints).
    indexes = sorted((t, i, u, ",".join(c)) for (t, i, u), c in grouped.items())
    cursor.execute(
        "SELECT k.TABLE_NAME, k.CONSTRAINT_NAME, k.COLUMN_NAME, k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME, "
        "r.UPDATE_RULE, r.DELETE_RULE FROM information_schema.KEY_COLUMN_USAGE k "
        "JOIN information_schema.REFERENTIAL_CONSTRAINTS r ON r.CONSTRAINT_SCHEMA = k.CONSTRAINT_SCHEMA "
        "AND r.CONSTRAINT_NAME = k.CONSTRAINT_NAME AND r.TABLE_NAME = k.TABLE_NAME "
        "WHERE k.TABLE_SCHEMA = %s AND k.REFERENCED_TABLE_NAME IS NOT NULL ORDER BY k.ORDINAL_POSITION",
        (database,),
    )
    keys: dict[tuple, list] = {}
    for table, name, column, parent, parent_column, on_update, on_delete in cursor.fetchall():
        entry = keys.setdefault((table, named(name), parent, on_update, on_delete), [])
        entry.append(f"{column}->{parent_column}")
    foreign_keys = sorted((t, n, p, ",".join(c), u, d) for (t, n, p, u, d), c in keys.items())
    checks = [
        (table, named(name), clause)
        for table, name, clause in rows(
            "SELECT t.TABLE_NAME, c.CONSTRAINT_NAME, c.CHECK_CLAUSE FROM information_schema.CHECK_CONSTRAINTS c "
            "JOIN information_schema.TABLE_CONSTRAINTS t ON t.CONSTRAINT_SCHEMA = c.CONSTRAINT_SCHEMA "
            "AND t.CONSTRAINT_NAME = c.CONSTRAINT_NAME WHERE c.CONSTRAINT_SCHEMA = %s"
        )
    ]
    triggers = [
        (name, table, timing, event, " ".join(body.split()))
        for name, table, timing, event, body in rows(
            "SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE, ACTION_TIMING, EVENT_MANIPULATION, ACTION_STATEMENT "
            "FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = %s"
        )
    ]
    return {
        "tables": tables,
        "columns": columns,
        "indexes": indexes,
        "foreign keys": foreign_keys,
        "checks": sorted(checks),
        "triggers": sorted(triggers),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mysql", required=True, help="command that runs the mysql client as root")
    args = parser.parse_args()
    client = shlex.split(args.mysql)

    reset = (
        f"DROP DATABASE IF EXISTS {FRESH}; DROP DATABASE IF EXISTS {MIGRATED}; "
        f"CREATE DATABASE {FRESH} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; "
        f"CREATE DATABASE {MIGRATED} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
    )
    subprocess.run(client, input=reset, text=True, check=True)
    load(client, FRESH, [DATABASE / "init.sql"])
    load(client, MIGRATED, [DATABASE / name for name in MIGRATIONS])
    # The others must be rerunnable: applying them again fails nothing and changes nothing.
    load(client, MIGRATED, [DATABASE / name for name in MIGRATIONS if name not in RUN_ONCE])

    import mysql.connector  # the backend's driver

    connection = mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user="root",
        password=os.getenv("MYSQL_ROOT_PASSWORD", "root"),
    )
    cursor = connection.cursor()
    fresh, migrated = snapshot(cursor, FRESH), snapshot(cursor, MIGRATED)
    connection.close()

    drift = 0
    for part in fresh:
        only_fresh = sorted(set(fresh[part]) - set(migrated[part]))
        only_migrated = sorted(set(migrated[part]) - set(fresh[part]))
        for row in only_fresh:
            print(f"::error::{part}: only in init.sql: {json.dumps(row)}")
        for row in only_migrated:
            print(f"::error::{part}: only after the migrations: {json.dumps(row)}")
        drift += len(only_fresh) + len(only_migrated)
    if drift:
        print(
            f"{drift} difference(s) between init.sql and the migrations. Change whichever is wrong."
        )
        return 1
    print(
        f"init.sql and the {len(MIGRATIONS)} migrations agree: {', '.join(f'{len(v)} {k}' for k, v in fresh.items())}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
