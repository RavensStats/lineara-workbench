"""The follow-up state-machine rules against real MySQL (migration-integrity/302 and the locks).

Needs MySQL initialised with init.sql (RUN_MYSQL_TESTS=1), like the other mysql tests.
"""

import os
import threading
from uuid import uuid4

import pytest
from mysql.connector import Error as DatabaseError

from backend.app.data_controller.activity_data_controller import ActivityDataController
from backend.app.data_controller.box_set_data_controller import (
    BoxSetDataController,
    OwnerOnlyManage,
    StaleVersion,
)
from backend.app.data_controller.correction_data_controller import (
    CorrectionDataController,
    ReviewConflict,
)
from backend.tests.mysql_fixtures import (
    a_correction,
    a_user,
    an_analysis,
    an_edition,
    people,
    remove,
    run,
)

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]

SIGN = {"id": 1, "box": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.2}, "sign": "AB77"}


def test_a_manager_cannot_overwrite_a_promotion_made_after_their_check():
    with people(4) as (owner, manager, target, newcomer):
        set_id = an_edition(owner)
        boxes = BoxSetDataController()
        assert boxes.set_share(set_id, manager, "manage", owner, by_owner=True) == "added"
        assert boxes.set_share(set_id, target, "view", manager, by_owner=False) == "added"
        assert boxes.set_share(set_id, target, "view", manager, by_owner=False) == "same"
        # The owner promotes the target; the manager's write (checked earlier) must not undo it.
        assert boxes.set_share(set_id, target, "manage", owner, by_owner=True) == "changed"
        with pytest.raises(OwnerOnlyManage):
            boxes.set_share(set_id, target, "comment", manager, by_owner=False)
        with pytest.raises(OwnerOnlyManage):
            boxes.remove_share(set_id, target, manager, by_owner=False)
        assert boxes.share_of(set_id, target) == "manage"
        # A manager the owner demoted can no longer share at all.
        boxes.set_share(set_id, manager, "edit", owner, by_owner=True)
        with pytest.raises(OwnerOnlyManage):
            boxes.set_share(set_id, newcomer, "view", manager, by_owner=False)
        boxes.remove_share(set_id, manager, manager, by_owner=False)  # anyone may leave
        assert boxes.share_of(set_id, manager) is None


def test_a_copy_is_loaded_in_one_snapshot():
    with people(1) as (owner,):
        set_id = an_edition(owner)
        found = BoxSetDataController().load(set_id)
        assert (found["version"], len(found["boxes"]), found["contributors"]) == (0, 1, [])
        assert BoxSetDataController().load(10**15) is None


def test_concurrent_first_copies_of_a_tablet_make_one_copy():
    with people(1) as (owner,):
        start, made = threading.Barrier(6), []

        def ask():
            start.wait()
            made.append(
                BoxSetDataController().create_from_tablet(
                    owner, "HT-1", "scholar", [SIGN], 1000, 500
                )
            )

        threads = [threading.Thread(target=ask) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert len({set_id for set_id, _created in made}) == 1
        assert sum(created for _set_id, created in made) == 1
        rows = run("SELECT id FROM box_set WHERE owner_id = %s", (owner,), fetch=True)
        assert len(rows) == 1


def test_a_merge_refuses_a_source_saved_since_it_was_worked_out():
    with people(2) as (owner, other):
        source, _ = BoxSetDataController().create_from_tablet(
            other, "HT-1", "scholar", [SIGN], 1000, 500
        )
        run("UPDATE box_set SET version = 2 WHERE id = %s", (source,))
        boxes = BoxSetDataController()
        with pytest.raises(StaleVersion):
            boxes.create_edition(owner, "HT-1", None, 1000, 500, [], [], {source: 1})
        made = boxes.create_edition(owner, "HT-1", None, 1000, 500, [], [], {source: 2})
        assert run("SELECT kind FROM box_set WHERE id = %s", (made,), fetch=True)[0]["kind"] == (
            "edition"
        )


def test_a_correction_is_decided_exactly_when_reviewed_and_withdrawn_only_while_pending():
    with people(2) as (author, reviewer):
        analysis_id = an_analysis(author)
        first, second = a_correction(analysis_id, author), a_correction(analysis_id, author, 2)
        with pytest.raises(DatabaseError):
            run("UPDATE sign_correction SET reviewed_at = NOW(6) WHERE id = %s", (first,))
        with pytest.raises(DatabaseError):
            run("UPDATE sign_correction SET status = 'rejected' WHERE id = %s", (first,))

        corrections = CorrectionDataController()
        assert corrections.withdraw(first, reviewer) is False  # not theirs
        assert corrections.withdraw(first, author) is True
        assert run("SELECT id FROM sign_correction WHERE id = %s", (first,), fetch=True) == []
        corrections.review(second, reviewer, "rejected")
        with pytest.raises(ReviewConflict):
            corrections.withdraw(second, author)


def test_every_account_has_a_creation_time():
    with pytest.raises(DatabaseError):
        run(
            "INSERT INTO `user` (email, username, password, created_at) "
            "VALUES ('nul@ase3.com', 'nul-created', 'x', NULL)"
        )
    user = run(
        "INSERT INTO `user` (email, username, password) VALUES (%s, %s, 'x')",
        (f"now-{uuid4().hex}@ase3.com", f"now-{uuid4().hex}"),
    )
    try:
        stamp = run("SELECT created_at FROM `user` WHERE id = %s", (user,), fetch=True)
        assert stamp[0]["created_at"] is not None
    finally:
        remove([user])


def test_a_deleted_accounts_activity_still_shows_on_the_glyph():
    slug = f"SM-{uuid4().hex[:12]}"  # a tablet no other test touches
    with people(1) as (owner,):
        commenter = a_user()
        set_id, _ = BoxSetDataController().create_from_tablet(
            owner, slug, "scholar", [SIGN], 1000, 500
        )
        box_id = run("SELECT id FROM box WHERE set_id = %s", (set_id,), fetch=True)[0]["id"]
        BoxSetDataController().add_comment(set_id, box_id, commenter, "Ro, not ra.")
        remove([commenter])  # the comment stays, with no author
        assert ActivityDataController().glyph_activity(owner, slug) == {1: 1}
