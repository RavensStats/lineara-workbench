"""The schema files stay complete: every migration is in the drift check's order."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATABASE = ROOT / "backend" / "app" / "database"


def drift_module():
    spec = importlib.util.spec_from_file_location(
        "schema_drift", ROOT / "scripts" / "schema_drift.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_migration_is_in_the_drift_check():
    listed = drift_module().MIGRATIONS
    on_disk = {path.relative_to(DATABASE).as_posix() for path in DATABASE.glob("*/*.sql")}
    assert set(listed) == on_disk, "Add the migration to MIGRATIONS in scripts/schema_drift.py"
    assert len(listed) == len(set(listed))


def test_files_are_pointed_at_the_scratch_database():
    retarget = drift_module().retarget
    sql = "CREATE DATABASE IF NOT EXISTS ase3\n  CHARACTER SET utf8mb4;\nUSE ase3;\nSELECT 'USE ase3';"
    assert retarget(sql, "drift_x") == (
        "CREATE DATABASE IF NOT EXISTS drift_x\n  CHARACTER SET utf8mb4;\nUSE drift_x;\nSELECT 'USE ase3';"
    )



def test_run_once_migrations_are_known_migrations():
    module = drift_module()
    assert module.RUN_ONCE <= set(module.MIGRATIONS)
