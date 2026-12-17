"""Follow-up rules for the workbench's state machines (docs/state-machines.md): sharing that
notifies only on a change and checks managers under a lock, box threads that say their box is
deleted, glyph activity, consistent reads and merges, corrections an author can withdraw, and a
reader that refuses rather than queues. The real database side is in
test_state_machine_followups_mysql.py."""

from unittest.mock import MagicMock

import pytest

from backend.app.data_controller.box_set_data_controller import (
    BoxSetDataController,
    OwnerOnlyManage,
)
from backend.tests.test_box_sets import login
from backend.tests.test_sharing import OTHER, OWNER, fake  # noqa: F401  (fixture)


def sql(monkeypatch, fetchall=(), fetchone=()):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchall.side_effect = list(fetchall)
    if fetchone:
        cursor.fetchone.side_effect = list(fetchone)
    else:
        cursor.fetchone.return_value = None
    connects = []

    def connect(**kwargs):
        connects.append(kwargs)
        return connection

    monkeypatch.setattr("mysql.connector.connect", connect)
    return connection, cursor, connects


def statements(cursor) -> list[str]:
    return [call.args[0] for call in cursor.execute.call_args_list]


# --- sharing: notify on a change only; the manager rule is checked under the copy's lock ----


def test_sharing_again_at_the_same_level_notifies_nobody(fake, monkeypatch, notifications):
    with login(monkeypatch, OWNER) as owner:
        assert owner.put("/box-sets/1/shares/9", json={"permission": "view"}).status_code == 200
        assert owner.put("/box-sets/1/shares/9", json={"permission": "view"}).status_code == 200
        assert len(notifications.to(9)) == 1
        assert owner.put("/box-sets/1/shares/9", json={"permission": "edit"}).status_code == 200
    (_first, changed) = notifications.to(9)
    assert "you can edit it" in changed[3]


def test_a_share_is_read_and_written_under_the_copys_row_lock(monkeypatch):
    _connection, cursor, connects = sql(
        monkeypatch, fetchall=[[{"user_id": 9, "permission": "view"}]]
    )
    assert BoxSetDataController().set_share(1, 9, "view", 7, by_owner=True) == "same"
    run = statements(cursor)
    assert len(connects) == 1 and run[0] == "SELECT id FROM box_set WHERE id = %s FOR UPDATE"
    assert not any(s.startswith("INSERT") for s in run)  # unchanged: nothing written

    _connection, cursor, _ = sql(monkeypatch, fetchall=[[{"user_id": 9, "permission": "view"}]])
    assert BoxSetDataController().set_share(1, 9, "edit", 7, by_owner=True) == "changed"
    _connection, cursor, _ = sql(monkeypatch, fetchall=[[]])
    assert BoxSetDataController().set_share(1, 9, "edit", 7, by_owner=True) == "added"


@pytest.mark.parametrize(
    "rows,permission,may_remove",
    [
        (
            [{"user_id": 8, "permission": "manage"}, {"user_id": 9, "permission": "manage"}],
            "view",
            False,
        ),
        ([{"user_id": 8, "permission": "manage"}], "manage", True),
        ([{"user_id": 8, "permission": "edit"}], "view", False),  # no longer manages the copy
    ],
)
def test_a_manager_is_checked_against_the_locked_shares(monkeypatch, rows, permission, may_remove):
    """The owner promoted the target (or demoted the manager) after the manager's request was let
    in: the decision is made on what is locked now, not on what the route read before."""
    _connection, cursor, _ = sql(monkeypatch, fetchall=[rows])
    with pytest.raises(OwnerOnlyManage):
        BoxSetDataController().set_share(1, 9, permission, 8, by_owner=False)
    assert not any(s.startswith("INSERT") for s in statements(cursor))
    _connection, cursor, _ = sql(monkeypatch, fetchall=[rows])
    if may_remove:
        BoxSetDataController().remove_share(1, 9, 8, by_owner=False)
    else:
        with pytest.raises(OwnerOnlyManage):
            BoxSetDataController().remove_share(1, 9, 8, by_owner=False)
        assert not any(s.startswith("DELETE") for s in statements(cursor))


def test_anyone_may_leave_and_a_manager_may_remove_a_viewer(monkeypatch):
    _connection, cursor, _ = sql(monkeypatch, fetchall=[[{"user_id": 8, "permission": "manage"}]])
    BoxSetDataController().remove_share(1, 8, 8, by_owner=False)  # a manager leaves
    assert statements(cursor)[-1].startswith("DELETE FROM box_set_share")
    _connection, cursor, _ = sql(
        monkeypatch,
        fetchall=[[{"user_id": 8, "permission": "manage"}, {"user_id": 9, "permission": "view"}]],
    )
    BoxSetDataController().remove_share(1, 9, 8, by_owner=False)
    assert statements(cursor)[-1].startswith("DELETE FROM box_set_share")


def test_routes_refuse_a_manager_changing_a_manager(fake, monkeypatch):
    fake.share_rows[(1, OTHER)] = "manage"
    fake.share_rows[(1, 9)] = "manage"
    with login(monkeypatch, OTHER) as manager:
        assert manager.put("/box-sets/1/shares/9", json={"permission": "view"}).status_code == 403
        assert manager.delete("/box-sets/1/shares/9").status_code == 403
    assert fake.share_rows[(1, 9)] == "manage"


# --- a box thread says when its box is deleted ------------------------------------------------


def test_a_thread_on_a_deleted_box_is_marked_and_revives_with_the_box(fake, monkeypatch):
    with login(monkeypatch, OWNER) as owner:
        assert (
            owner.post("/box-sets/1/comments", json={"box_id": 2, "body": "Ro?"}).status_code == 201
        )
        owner.post("/box-sets/1/comments", json={"body": "Worn."})
        fake.boxes[2]["deleted"] = True  # the box is deleted (undo would set it back)
        listed = owner.get("/box-sets/1/comments").json()
        assert [(c["box_id"], c["box_deleted"]) for c in listed] == [(2, True), (None, False)]
        fake.boxes[2]["deleted"] = False
        assert owner.get("/box-sets/1/comments").json()[0]["box_deleted"] is False


# --- a copy is read in one snapshot; a tablet copy is made once; merges re-check versions -----


def test_a_copy_and_its_boxes_are_read_in_one_snapshot(monkeypatch):
    row = {"id": 1, "owner_id": 7, "version": 4}
    _connection, cursor, connects = sql(
        monkeypatch, fetchall=[[row], [{"id": 1, "sign": "AB01"}], [{"username": "owner"}]]
    )
    found = BoxSetDataController().load(1)
    assert (found["version"], found["boxes"], found["contributors"]) == (
        4,
        [{"id": 1, "sign": "AB01"}],
        ["owner"],
    )
    run = statements(cursor)
    assert len(connects) == 1  # one connection, so one transaction
    assert run[0] == "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"
    assert "FROM box_set s" in run[1] and "FROM box b" in run[2] and "box_change" in run[3]


def test_a_tablet_copy_is_looked_up_and_made_under_the_owners_lock(monkeypatch):
    _connection, cursor, connects = sql(monkeypatch, fetchall=[[], []])
    cursor.lastrowid = 5
    sign = {"id": 1, "box": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1}, "sign": "AB01"}
    assert BoxSetDataController().create_from_tablet(7, "HT-1", "scholar", [sign], 10, 10) == (
        5,
        True,
    )
    run = statements(cursor)
    assert len(connects) == 1
    assert run[0] == "SELECT id FROM `user` WHERE id = %s FOR UPDATE"
    assert "FROM box_set WHERE owner_id" in run[1] and run[2].startswith("INSERT INTO box_set")

    _connection, cursor, _ = sql(monkeypatch, fetchall=[[], [{"id": 3}]])
    assert BoxSetDataController().create_from_tablet(7, "HT-1", "scholar", [sign], 10, 10) == (
        3,
        False,
    )
    assert not any(s.startswith("INSERT") for s in statements(cursor))


def test_a_merge_re_checks_its_sources_versions_under_a_share_lock(monkeypatch):
    from backend.app.data_controller.box_set_data_controller import StaleVersion

    _connection, cursor, _ = sql(monkeypatch, fetchall=[[(4, 3), (6, 1)]])
    cursor.lastrowid = 9
    controller = BoxSetDataController()
    assert controller.create_edition(7, "HT-1", None, 10, 10, [], [], {4: 3, 6: 1}) == 9
    first = statements(cursor)[0]
    assert "FROM box_set WHERE id IN (%s, %s)" in first and first.endswith("FOR SHARE")

    _connection, cursor, _ = sql(monkeypatch, fetchall=[[(4, 4), (6, 1)]])  # 4 was saved since
    with pytest.raises(StaleVersion):
        controller.create_edition(7, "HT-1", None, 10, 10, [], [], {4: 3, 6: 1})
    assert not any(s.startswith("INSERT") for s in statements(cursor))
    _connection, cursor, _ = sql(monkeypatch, fetchall=[[(6, 1)]])  # 4 was deleted since
    with pytest.raises(StaleVersion):
        controller.create_edition(7, "HT-1", None, 10, 10, [], [], {4: 3, 6: 1})


# --- corrections: an author withdraws a pending one; submissions are limited ----------------


def test_an_author_withdraws_a_pending_correction_only(monkeypatch):
    from backend.app.data_controller.correction_data_controller import (
        CorrectionDataController,
        ReviewConflict,
    )
    from backend.tests.test_corrections import login as correction_login

    outcomes = {9: True, 10: ReviewConflict(), 11: False}
    calls = []

    def withdraw(self, correction_id, author_id):
        calls.append((correction_id, author_id))
        outcome = outcomes[correction_id]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(CorrectionDataController, "withdraw", withdraw)
    with correction_login(monkeypatch) as author:
        assert author.delete("/corrections/9").status_code == 204
        reviewed = author.delete("/corrections/10")
        assert (reviewed.status_code, reviewed.json()["detail"]) == (
            409,
            "This correction was already reviewed.",
        )
        assert author.delete("/corrections/11").status_code == 404  # missing, or someone else's
        assert author.delete("/corrections/9", headers={"X-CSRF-Token": ""}).status_code == 403
    assert calls == [(9, 7), (10, 7), (11, 7)]


def test_withdrawing_deletes_only_a_pending_correction_of_the_author(monkeypatch):
    from backend.app.data_controller.correction_data_controller import (
        CorrectionDataController,
        ReviewConflict,
    )

    _connection, cursor, _ = sql(monkeypatch)
    cursor.rowcount = 1
    assert CorrectionDataController().withdraw(9, 7) is True
    delete, params = cursor.execute.call_args_list[0].args
    assert "author_id = %s AND status = 'pending'" in delete and params == (9, 7)

    _connection, cursor, _ = sql(monkeypatch, fetchone=[("approved",)])
    cursor.rowcount = 0
    with pytest.raises(ReviewConflict):
        CorrectionDataController().withdraw(9, 7)
    _connection, cursor, _ = sql(monkeypatch, fetchone=[None])
    cursor.rowcount = 0
    assert CorrectionDataController().withdraw(9, 7) is False


def test_submissions_are_limited_per_user(monkeypatch):
    from backend.app.routes.correction_routes import SUBMISSIONS
    from backend.tests.test_corrections import READ, creating
    from backend.tests.test_corrections import login as correction_login

    creating(monkeypatch, READ)
    with correction_login(monkeypatch) as author:
        body = {"sign_id": 3, "proposed_sign": "AB81"}
        for _ in range(SUBMISSIONS.limit):
            assert author.post("/analysis/12/corrections", json=body).status_code == 201
        refused = author.post("/analysis/12/corrections", json=body)
        assert refused.status_code == 429 and refused.headers["Retry-After"]


# --- the reader: an upload waits a bounded time, then 503; orphaned files are swept ---------


def test_a_reading_waits_a_bounded_time_for_the_reader(monkeypatch):
    from backend.app import corpus, tablet_demo

    monkeypatch.setattr(tablet_demo, "READER_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(tablet_demo, "active_weights", lambda: ("w.pt", 1024, True))
    assert tablet_demo.INFERENCE_LOCK.acquire(timeout=5)  # another reading holds the reader
    try:
        with pytest.raises(tablet_demo.ReaderBusy, match="busy"):
            tablet_demo.read_image(MagicMock())
        # A corpus tablet that meets a busy reader says so (503), as when it is busy with another tablet.
        with pytest.raises(corpus.ReaderBusy):
            corpus._read_tablet("HT-1", MagicMock())
    finally:
        tablet_demo.INFERENCE_LOCK.release()


def test_an_upload_that_finds_the_reader_busy_is_told_to_retry(monkeypatch):
    from backend.app import tablet_demo
    from backend.app.data_controller.analysis_data_controller import AnalysisDataController
    from backend.tests.test_history import png

    def busy(self, **_kwargs):
        raise tablet_demo.ReaderBusy("The reader is busy with other images. Please try again.")

    monkeypatch.setattr(AnalysisDataController, "analyze", busy)
    with login(monkeypatch, OWNER) as client:
        answer = client.post("/analysis", files={"file": ("t.png", png(), "image/png")})
    assert answer.status_code == 503 and answer.headers["Retry-After"] == "60"
    assert "busy" in answer.json()["detail"]


def test_orphaned_images_older_than_the_grace_period_are_swept(monkeypatch):
    import os

    from backend.app.image_storage import image_path, store_image, sweep_orphans

    kept, orphan, fresh = (store_image(b"x", "PNG") for _ in range(3))
    old = image_path(orphan).stat().st_mtime - 7200
    for key in (kept, orphan):
        os.utime(image_path(key), (old, old))
    (image_path(kept).parent / "notes.txt").write_text("not an image key")
    assert sweep_orphans({kept}, 3600, remove=False) == [orphan]  # a dry run removes nothing
    assert image_path(orphan).exists()
    assert sweep_orphans({kept}, 3600) == [orphan]
    assert not image_path(orphan).exists()
    assert image_path(kept).exists() and image_path(fresh).exists()  # referenced, or too new
    assert (image_path(kept).parent / "notes.txt").exists()


def test_the_sweep_script_reads_every_referenced_key(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts" / "sweep_orphan_images.py"
    spec = importlib.util.spec_from_file_location("sweep_orphan_images", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _connection, cursor, _ = sql(monkeypatch, fetchall=[[("a" * 32 + ".png",)]])
    seen = {}
    monkeypatch.setattr(
        module.image_storage,
        "sweep_orphans",
        lambda known, seconds, remove: (
            seen.update(known=known, seconds=seconds, remove=remove) or ["b" * 32 + ".png"]
        ),
    )
    assert module.main(["--dry-run", "--hours", "2"]) == 0
    assert seen == {"known": {"a" * 32 + ".png"}, "seconds": 7200.0, "remove": False}
    assert statements(cursor) == ["SELECT storage_key FROM analysis_image"]
    assert "b" * 32 + ".png" in capsys.readouterr().out


# --- the schema: every account has a creation time; decided exactly when reviewed ------------


def test_init_sql_carries_the_followup_migration():
    from pathlib import Path

    database = Path(__file__).resolve().parents[1] / "app" / "database"
    init = (database / "init.sql").read_text(encoding="utf-8")
    migration = (database / "migration-integrity/302_state_machine_followups.sql").read_text(
        encoding="utf-8"
    )
    check = "CHECK ((status = 'pending') = (reviewed_at IS NULL))"
    assert "chk_correction_reviewed" in init and check in init
    assert "chk_correction_reviewed" in migration and check.replace("'", "''") in migration
    user = init.split("CREATE TABLE IF NOT EXISTS `user`")[1].split(") ENGINE")[0]
    assert "created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)" in user
    assert "MODIFY COLUMN created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)" in migration


def test_only_the_voting_rights_transition_writes_can_vote():
    """user.can_vote and the vote_right_change log are kept together by one transaction
    (set_voting_rights); no other code may write the flag on its own."""
    import re
    from pathlib import Path

    app = Path(__file__).resolve().parents[1] / "app"
    writers = sorted(
        path.relative_to(app).as_posix()
        for path in app.rglob("*.py")
        if re.search(
            r"can_vote\s*=\s*%s|SET\s+can_vote|\{\"can_vote\": can_vote\}",
            path.read_text(encoding="utf-8"),
        )
    )
    assert writers == ["data_controller/edition_data_controller.py"]
