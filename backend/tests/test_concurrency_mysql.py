"""Races on a real MySQL (RUN_MYSQL_TESTS=1): two requests making the same or conflicting
transitions at the same moment, each on its own connection and thread. Whatever the
interleaving, the database must end in one legal state, and every loser must get a clean
refusal (a Conflict, or a deadlock/lock error the routes turn into 503), never a second winner.
"""

import os
import threading

import pytest
from mysql.connector import Error as DatabaseError

from backend.app.data_controller.box_set_data_controller import BoxSetDataController, StaleVersion
from backend.app.data_controller.correction_data_controller import (
    CorrectionDataController,
    ReviewConflict,
)
from backend.app.data_controller.data_controller import Conflict
from backend.app.data_controller.edition_data_controller import EditionDataController
from backend.app.model.box_set import UpdateBox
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


def race(*actions, rounds: int = 1):
    """Run the actions at once (a barrier releases them together); returns each one's result or
    the exception it raised, in order."""
    results = [None] * len(actions)
    start = threading.Barrier(len(actions))

    def run_one(index, action):
        start.wait()
        try:
            results[index] = action()
        except Exception as error:  # noqa: BLE001  (the outcome is what the test checks)
            results[index] = error

    threads = [threading.Thread(target=run_one, args=(i, a)) for i, a in enumerate(actions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


def refused(result) -> bool:
    return isinstance(result, (Conflict, ReviewConflict, StaleVersion, DatabaseError))


def test_two_reviewers_approving_the_same_correction():
    with people(3) as (author, first, second):
        correction = a_correction(an_analysis(author), author)
        results = race(
            lambda: CorrectionDataController().review(correction, first, "approved"),
            lambda: CorrectionDataController().review(correction, second, "rejected"),
        )
        winners = [r for r in results if not refused(r)]
        assert len(winners) == 1 and all(refused(r) for r in results if r not in winners)
        (row,) = run(
            "SELECT status, reviewer_id FROM sign_correction WHERE id = %s",
            (correction,),
            fetch=True,
        )
        assert row["status"] == winners[0].status and row["reviewer_id"] in (first, second)


def test_approving_two_corrections_of_one_sign_at_once_leaves_one_label():
    with people(3) as (author, first, second):
        analysis_id = an_analysis(author)
        one, other = (
            a_correction(analysis_id, author, proposed="AB59"),
            a_correction(analysis_id, author, proposed="AB02"),
        )
        race(
            lambda: CorrectionDataController().review(one, first, "approved"),
            lambda: CorrectionDataController().review(other, second, "approved"),
        )
        statuses = sorted(
            row["status"]
            for row in run(
                "SELECT status FROM sign_correction WHERE analysis_id = %s",
                (analysis_id,),
                fetch=True,
            )
        )
        assert statuses == ["approved", "superseded"]


def test_two_releases_of_the_same_version_make_one():
    with people(1) as (owner,):
        set_id = an_edition(owner)
        results = race(
            *[
                lambda: EditionDataController().create_release(
                    set_id, owner, 0, lambda: snapshot(set_id, 0)
                )
                for _ in range(3)
            ]
        )
        assert sum(isinstance(r, int) for r in results) == 1
        assert all(isinstance(r, int) or refused(r) for r in results)
        assert (
            len(run("SELECT id FROM edition_release WHERE set_id = %s", (set_id,), fetch=True)) == 1
        )


def test_a_save_racing_a_release_never_releases_a_version_it_did_not_freeze():
    with people(1) as (owner,):
        set_id = an_edition(owner)
        (box,) = run("SELECT id FROM box WHERE set_id = %s", (set_id,), fetch=True)
        boxes = BoxSetDataController()

        def snapshot_now():
            copy = boxes.load(set_id)
            return {
                **snapshot(set_id, copy["version"]),
                "boxes": [{"sign": b["sign"]} for b in copy["boxes"]],
            }

        results = race(
            lambda: EditionDataController().create_release(set_id, owner, 0, snapshot_now),
            lambda: boxes.apply(
                set_id,
                owner,
                0,
                [UpdateBox(op="update", box_id=box["id"], sign="AB01")],
                lambda s: s,
            ),
        )
        released = run(
            "SELECT version, boxes FROM edition_release WHERE set_id = %s", (set_id,), fetch=True
        )
        if isinstance(results[0], int):  # the release won: it froze version 0, before the save
            (row,) = released
            assert row["version"] == 0 and '"AB77"' in row["boxes"]
        else:  # the save won: the release named a version that no longer exists
            assert refused(results[0]) and released == []


def test_two_overrides_at_once_leave_one_active():
    with people(3) as (owner, first, second):
        slug = f"RACE-{owner}"
        set_id = an_edition(owner, slug)
        release_id = EditionDataController().create_release(
            set_id, owner, 0, lambda: {**snapshot(set_id, 0), "tablet": slug}
        )
        results = race(
            lambda: EditionDataController().set_override(
                slug, release_id, first, "Matches the new photographs"
            ),
            lambda: EditionDataController().set_override(
                slug, release_id, second, "Matches the old photographs"
            ),
        )
        assert all(r is None or refused(r) for r in results)
        active = run(
            "SELECT id FROM edition_override WHERE tablet_slug = %s AND cleared_at IS NULL",
            (slug,),
            fetch=True,
        )
        assert len(active) == 1


def test_two_votes_by_one_account_at_once_keep_one():
    with people(2) as (owner, voter):
        slug = f"VOTE-{owner}"
        first = an_edition(owner, slug)
        release_a = EditionDataController().create_release(
            first, owner, 0, lambda: {**snapshot(first, 0), "tablet": slug}
        )
        second = an_edition(owner, slug)
        release_b = EditionDataController().create_release(
            second, owner, 0, lambda: {**snapshot(second, 0), "tablet": slug}
        )
        race(
            lambda: EditionDataController().vote(slug, voter, release_a),
            lambda: EditionDataController().vote(slug, voter, release_b),
        )
        rows = run(
            "SELECT release_id FROM edition_vote WHERE tablet_slug = %s AND user_id = %s",
            (slug, voter),
            fetch=True,
        )
        assert len(rows) == 1 and rows[0]["release_id"] in (release_a, release_b)


def test_removing_voting_rights_twice_at_once_logs_once():
    with people(2) as (admin, user):
        results = race(
            *[
                lambda: EditionDataController().set_voting_rights(
                    user, admin, False, "Voting from several accounts"
                )
                for _ in range(2)
            ]
        )
        assert sorted(r is True for r in results) == [False, True]
        log = run("SELECT id FROM vote_right_change WHERE user_id = %s", (user,), fetch=True)
        assert len(log) == 1
