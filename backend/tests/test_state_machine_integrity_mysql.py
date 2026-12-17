"""The database itself keeps the workbench's state-machine invariants (migration-integrity).

Needs MySQL initialised with init.sql (RUN_MYSQL_TESTS=1), like the other mysql tests.
"""

import os

import pytest
from mysql.connector import Error as DatabaseError

from backend.app.data_controller.box_set_data_controller import BoxSetDataController, Released
from backend.app.data_controller.correction_data_controller import (
    CorrectionDataController,
    ReviewConflict,
)
from backend.app.data_controller.edition_data_controller import (
    AlreadySo,
    EditionDataController,
    NothingNewToRelease,
    StaleEdition,
)
from backend.app.notifications import NotificationDataController
from backend.tests.mysql_fixtures import (
    a_correction,
    an_analysis,
    an_edition,
    people,
    run,
    snapshot,
)

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]


def _release(set_id, owner, version=0):
    return EditionDataController().create_release(
        set_id, owner, version, lambda: snapshot(set_id, version)
    )


def test_a_release_is_permanent_and_its_edition_stays_public():
    with people(2) as (owner, voter):
        set_id = an_edition(owner)
        release_id = _release(set_id, owner)
        assert (
            run("SELECT everyone FROM box_set WHERE id = %s", (set_id,), fetch=True)[0]["everyone"]
            == "view"
        )
        EditionDataController().vote("HT-1", voter, release_id)

        with pytest.raises(NothingNewToRelease):
            _release(set_id, owner)
        with pytest.raises(StaleEdition):
            _release(set_id, owner, version=3)

        boxes = BoxSetDataController()
        with pytest.raises(Released):
            boxes.delete(set_id)
        with pytest.raises(Released):
            boxes.set_everyone(set_id, "none")
        boxes.set_everyone(set_id, "edit")  # widening is fine

        # Below the app: the foreign key and the triggers refuse it too.
        with pytest.raises(DatabaseError):
            run("DELETE FROM box_set WHERE id = %s", (set_id,))
        with pytest.raises(DatabaseError, match="cannot be changed"):
            run("UPDATE edition_release SET notes = 'rewritten' WHERE id = %s", (release_id,))
        with pytest.raises(DatabaseError, match="cannot be deleted"):
            run("DELETE FROM edition_release WHERE id = %s", (release_id,))
        with pytest.raises(DatabaseError, match="stays open"):
            run("UPDATE box_set SET everyone = 'none' WHERE id = %s", (set_id,))
        assert (
            len(run("SELECT id FROM edition_release WHERE set_id = %s", (set_id,), fetch=True)) == 1
        )


def test_an_unreleased_edition_can_be_made_private_and_deleted():
    with people(1) as (owner,):
        set_id = an_edition(owner)
        boxes = BoxSetDataController()
        boxes.set_everyone(set_id, "view")
        boxes.set_everyone(set_id, "none")
        boxes.delete(set_id)
        assert run("SELECT id FROM box_set WHERE id = %s", (set_id,), fetch=True) == []


def test_one_active_override_per_tablet():
    with people(2) as (owner, admin):
        slug = f"SM-{owner}"
        set_id = an_edition(owner, slug)
        release_id = EditionDataController().create_release(
            set_id, owner, 0, lambda: {**snapshot(set_id, 0), "tablet": slug}
        )
        editions = EditionDataController()
        editions.set_override(slug, release_id, admin, "Matches the new photographs")
        editions.set_override(slug, release_id, admin, "Matches the newer photographs")
        rows = run(
            "SELECT cleared_at FROM edition_override WHERE tablet_slug = %s", (slug,), fetch=True
        )
        assert sorted(row["cleared_at"] is None for row in rows) == [False, True]
        with pytest.raises(DatabaseError):  # a second active row is a duplicate key
            run(
                "INSERT INTO edition_override (tablet_slug, release_id, admin_id, comment, created_at) "
                "VALUES (%s, %s, %s, 'another active one', NOW(6))",
                (slug, release_id, admin),
            )
        assert editions.clear_override(slug, admin, "Back to the community vote")
        assert not editions.clear_override(slug, admin, "Back to the community vote")


def test_voting_rights_change_only_from_the_other_state():
    with people(2) as (admin, user):
        editions = EditionDataController()
        assert editions.set_voting_rights(user, admin, False, "Voting from several accounts")
        with pytest.raises(AlreadySo):
            editions.set_voting_rights(user, admin, False, "Voting from several accounts")
        assert editions.set_voting_rights(user, admin, True, "Explained, rights restored")
        assert editions.set_voting_rights(2**63, admin, True, "No such account here") is False
        log = run(
            "SELECT granted FROM vote_right_change WHERE user_id = %s ORDER BY id",
            (user,),
            fetch=True,
        )
        assert [bool(row["granted"]) for row in log] == [False, True]


def test_approving_a_correction_supersedes_its_siblings_and_the_export_has_one_label():
    with people(2) as (author, reviewer):
        analysis_id = an_analysis(author)
        first = a_correction(analysis_id, author, proposed="AB59")
        second = a_correction(analysis_id, author, proposed="AB02")
        other_sign = a_correction(analysis_id, author, sign_id=2, proposed="AB01")
        corrections = CorrectionDataController()
        assert corrections.review(second, reviewer, "approved").status == "approved"
        with pytest.raises(ReviewConflict):
            corrections.review(first, reviewer, "approved")
        statuses = {
            row["id"]: row["status"]
            for row in run(
                "SELECT id, status FROM sign_correction WHERE analysis_id = %s",
                (analysis_id,),
                fetch=True,
            )
        }
        assert statuses == {first: "superseded", second: "approved", other_sign: "pending"}
        (tablet,) = [t for t in corrections.export_approved() if t.analysis_id == analysis_id]
        assert [sign.sign for sign in tablet.signs] == ["AB02"]


def test_mark_all_read_stops_at_up_to_and_kinds_are_checked():
    with people(1) as (user,):
        ids = [
            run(
                "INSERT INTO notification (user_id, kind, message, created_at) VALUES (%s, 'share', 'm', NOW(6))",
                (user,),
            )
            for _ in range(3)
        ]
        notes = NotificationDataController()
        notes.mark_read(user, None, up_to=ids[1])
        assert notes.unread(user) == 1
        with pytest.raises(DatabaseError):
            run(
                "INSERT INTO notification (user_id, kind, message, created_at) VALUES (%s, 'bogus', 'm', NOW(6))",
                (user,),
            )
