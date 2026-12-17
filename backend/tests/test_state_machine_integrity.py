"""Regression tests for the workbench's state machines (docs/state-machines.md).

Each test states a transition rule the app must keep: releases are permanent and are what their
releaser saw, a released edition stays public, a repeated admin action is not logged twice,
"mark all read" stops at what was shown, one approved label per detected sign, rate limits that
cannot be raced, and a database schema that agrees with the API. The real database behaviour
(constraints, triggers, concurrency) is tested in test_state_machine_integrity_mysql.py.
"""

import re
import threading
import typing
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from backend.app.data_controller.correction_data_controller import CorrectionDataController
from backend.app.data_controller.data_controller import Conflict, transition
from backend.app.notifications import KINDS, NotificationDataController
from backend.app.rate_limit import RateLimit
from backend.app.routes.notification_routes import Notification
from backend.tests.test_corpus_tablets import corpus_index, fake, tracing  # noqa: F401  (fixtures)
from backend.tests.test_editions import an_edition, editions, person, release  # noqa: F401

DATABASE = Path(__file__).resolve().parents[1] / "app" / "database"


def _seen(client, set_id):
    return client.get(f"/box-sets/{set_id}").json()


def _save(client, set_id, version, sign="AB01"):
    box_id = _seen(client, set_id)["boxes"][0]["id"]
    return client.patch(
        f"/box-sets/{set_id}",
        json={"version": version, "changes": [{"op": "update", "box_id": box_id, "sign": sign}]},
    )


# --- releases are what the releaser saw, and only once per version -------------------------


def test_a_release_names_the_version_it_freezes(monkeypatch, corpus_index, fake, editions):
    set_id = an_edition(fake)
    fake.share_rows[(set_id, 8)] = "edit"
    with person(monkeypatch, 7) as owner:
        assert _seen(owner, set_id)["version"] == 0  # the owner reviews version 0
    with person(monkeypatch, 8) as editor:  # meanwhile a collaborator saves
        assert _save(editor, set_id, 0).status_code == 200
    with person(monkeypatch, 7) as owner:
        stale = owner.post(f"/box-sets/{set_id}/releases", json={"version": 0})
        assert stale.status_code == 409 and "saved by someone else" in stale.json()["detail"]
        assert editions.releases == {}
        missing = owner.post(f"/box-sets/{set_id}/releases", json={})
        assert missing.status_code == 422  # the version is required
        made = owner.post(f"/box-sets/{set_id}/releases", json={"version": 1})
        assert made.status_code == 201
        assert (made.json()["version"], made.json()["boxes"][0]["sign"]) == (1, "AB01")


def test_releasing_the_same_version_twice_is_refused(monkeypatch, corpus_index, fake, editions):
    set_id = an_edition(fake)
    with person(monkeypatch, 7) as owner:
        assert release(owner, set_id).status_code == 201
        again = release(owner, set_id)
        assert again.status_code == 409 and "already released" in again.json()["detail"]
        assert _save(owner, set_id, 0).status_code == 200
        assert release(owner, set_id).json()["number"] == 2  # a changed edition can be released
    assert len(editions.releases) == 2


# --- releases are permanent: no delete, no going private ----------------------------------


def test_an_edition_with_releases_cannot_be_deleted(monkeypatch, corpus_index, fake, editions):
    set_id, spare = an_edition(fake), an_edition(fake, title="Draft")
    with person(monkeypatch, 7) as owner:
        release_id = release(owner, set_id).json()["id"]
    with person(monkeypatch, 9) as voter:
        assert voter.put("/tablets/HT-1/vote", json={"release_id": release_id}).status_code == 200
    with person(monkeypatch, 7) as owner:
        refused = owner.delete(f"/box-sets/{set_id}")
        assert refused.status_code == 409 and "releases" in refused.json()["detail"]
        assert owner.delete(f"/box-sets/{spare}").status_code == 204  # never released: fine
    with person(monkeypatch, 9) as voter:
        page = voter.get("/tablets/HT-1/editions").json()
        assert page["my_vote"] == release_id and page["items"][0]["votes"] == 1
        assert voter.get(f"/editions/{release_id}").status_code == 200


@pytest.mark.parametrize("who,level", [(7, None), (8, "manage")])
def test_a_released_edition_cannot_be_made_private(
    monkeypatch, corpus_index, fake, editions, who, level
):
    set_id = an_edition(fake)
    if level:
        fake.share_rows[(set_id, who)] = level
    with person(monkeypatch, 7) as owner:
        release_id = release(owner, set_id).json()["id"]
    with person(monkeypatch, 11, admin=True) as boss:
        boss.put(
            "/tablets/HT-1/edition-override",
            json={"release_id": release_id, "comment": "Matches the new photographs"},
        )
    with person(monkeypatch, who) as manager:
        refused = manager.put(f"/box-sets/{set_id}/everyone", json={"permission": "none"})
        assert refused.status_code == 409
        assert (
            manager.put(f"/box-sets/{set_id}/everyone", json={"permission": "comment"}).status_code
            == 200
        )
    with person(monkeypatch, 9) as voter:  # the release, its override and its permalink stay
        page = voter.get("/tablets/HT-1/editions").json()
        assert page["override"]["release_id"] == release_id
        assert [item["id"] for item in page["items"]] == [release_id]
        assert voter.get(f"/editions/{release_id}").status_code == 200


def test_an_unreleased_edition_can_still_be_made_private(monkeypatch, corpus_index, fake, editions):
    set_id = an_edition(fake)
    with person(monkeypatch, 7) as owner:
        assert (
            owner.put(f"/box-sets/{set_id}/everyone", json={"permission": "view"}).status_code
            == 200
        )
        assert (
            owner.put(f"/box-sets/{set_id}/everyone", json={"permission": "none"}).status_code
            == 200
        )


# --- votes and voting rights ----------------------------------------------------------------


def test_removing_voting_rights_twice_is_refused_and_logged_once(
    monkeypatch, corpus_index, fake, editions, notifications
):
    with person(monkeypatch, 11, admin=True) as boss:
        body = {"can_vote": False, "reason": "Voting from several accounts"}
        assert boss.put("/admin/users/9/voting", json=body).status_code == 200
        again = boss.put("/admin/users/9/voting", json=body)
        assert again.status_code == 409 and "already removed" in again.json()["detail"]
    assert len(editions.rights_log) == 1
    assert len([row for row in notifications.to(9) if row[1] == "voting_rights"]) == 1


def test_a_vote_can_be_withdrawn_without_voting_rights(monkeypatch, corpus_index, fake, editions):
    set_id = an_edition(fake)
    with person(monkeypatch, 7) as owner:
        release_id = release(owner, set_id).json()["id"]
    with person(monkeypatch, 9) as voter:
        voter.put("/tablets/HT-1/vote", json={"release_id": release_id})
    editions.users[9]["can_vote"] = False
    with person(monkeypatch, 9) as voter:
        page = voter.delete("/tablets/HT-1/vote")
        assert page.status_code == 200 and page.json()["my_vote"] is None


def test_a_concurrent_override_answers_409(monkeypatch, corpus_index, fake, editions):
    from backend.app.data_controller.edition_data_controller import OverrideRace

    set_id = an_edition(fake)
    with person(monkeypatch, 7) as owner:
        release_id = release(owner, set_id).json()["id"]
    monkeypatch.setattr(editions, "set_override", MagicMock(side_effect=OverrideRace()))
    with person(monkeypatch, 11, admin=True) as boss:
        lost = boss.put(
            "/tablets/HT-1/edition-override",
            json={"release_id": release_id, "comment": "Matches the new photographs"},
        )
        assert lost.status_code == 409


# --- sharing: removing a share leaves the everyone-level (documented) ------------------------


def test_unsharing_removes_the_share_but_not_the_everyone_level(
    monkeypatch, corpus_index, fake, editions
):
    set_id = an_edition(fake)
    with person(monkeypatch, 7) as owner:
        owner.put(f"/box-sets/{set_id}/everyone", json={"permission": "edit"})
        owner.put(f"/box-sets/{set_id}/shares/8", json={"permission": "view"})
        assert owner.delete(f"/box-sets/{set_id}/shares/8").status_code == 204
        assert owner.delete(f"/box-sets/{set_id}/shares/8").status_code == 204  # repeatable
    with person(monkeypatch, 8) as removed:
        assert _save(removed, set_id, 0).status_code == 200  # through "everyone may edit"


# --- notifications --------------------------------------------------------------------------


def test_mark_all_read_stops_at_the_newest_notification_shown(monkeypatch):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    monkeypatch.setattr("mysql.connector.connect", lambda **kwargs: connection)
    NotificationDataController().mark_read(7, None, up_to=41)
    sql, params = cursor.execute.call_args.args
    assert sql.endswith("AND read_at IS NULL AND id <= %s") and params[1:] == (7, 41)


def test_notification_kinds_agree_in_code_api_and_schema():
    api = set(typing.get_args(Notification.model_fields["kind"].annotation))
    pattern = re.compile(r"\bkind ENUM\(('share'[^)]*)\)")
    for path in (
        DATABASE / "init.sql",
        DATABASE / "migration-integrity/301_state_machine_integrity.sql",
    ):
        (found,) = pattern.findall(path.read_text(encoding="utf-8"))
        assert set(re.findall(r"'(\w+)'", found)) == set(KINDS) == api, path.name


# --- corrections: one approved label per detected sign --------------------------------------


class _Cursor:
    def __init__(self):
        self.queries, self.rowcount = [], 1

    def execute(self, query, params=()):
        self.queries.append((query, params))

    def fetchone(self):
        return {"analysis_id": 12, "sign_id": 3, "author_id": 7, **ROW}

    def fetchall(self):
        return []

    def close(self):
        pass


ROW = dict(
    id=9,
    created_at=None,
    box_x=0.1,
    box_y=0.2,
    box_w=0.05,
    box_h=0.06,
    original_sign="AB59",
    original_label="AB59 (ta)",
    original_confidence=41.5,
    model_version="v2",
    proposed_sign="AB81",
    uncertain=0,
    note=None,
    status="approved",
)


def _review(monkeypatch, decision):
    cursor = _Cursor()

    @contextmanager
    def connection(self):
        yield MagicMock(cursor=lambda **_: cursor)

    monkeypatch.setattr(CorrectionDataController, "connection", connection)
    from datetime import datetime

    ROW["created_at"] = datetime(2026, 11, 18)
    CorrectionDataController().review(9, 8, decision)
    return [query for query, _ in cursor.queries]


def test_approving_supersedes_the_other_corrections_of_the_sign(monkeypatch):
    queries = _review(monkeypatch, "approved")
    lock = next(i for i, q in enumerate(queries) if "FOR UPDATE" in q)
    decide = next(i for i, q in enumerate(queries) if "status = 'pending' AND author_id <> %s" in q)
    supersede = next(i for i, q in enumerate(queries) if "'superseded'" in q)
    assert lock < decide < supersede  # siblings locked first, then decided, then superseded
    assert "ORDER BY id FOR UPDATE" in queries[lock]
    assert "status IN ('pending', 'approved')" in queries[supersede]


def test_rejecting_supersedes_nothing(monkeypatch):
    assert not any("'superseded'" in query for query in _review(monkeypatch, "rejected"))


def test_the_export_takes_only_the_latest_approved_label(monkeypatch):
    seen = []

    def rows(self, query, params):
        seen.append(query)
        return []

    monkeypatch.setattr(CorrectionDataController, "_rows", rows)
    CorrectionDataController().export_approved()
    assert "NOT EXISTS" in seen[0] and "later.id > c.id" in seen[0]


# --- the transition helper ------------------------------------------------------------------


def test_transition_is_a_conditional_update():
    cursor = MagicMock(rowcount=1)
    transition(cursor, "user", {"id": 9}, {"can_vote": True}, {"can_vote": False})
    sql, params = cursor.execute.call_args.args
    assert sql == "UPDATE `user` SET `can_vote` = %s WHERE `id` <=> %s AND `can_vote` <=> %s"
    assert params == (False, 9, True)


def test_transition_raises_conflict_when_no_row_was_in_the_expected_state():
    with pytest.raises(Conflict):
        transition(
            MagicMock(rowcount=0), "user", {"id": 9}, {"can_vote": True}, {"can_vote": False}
        )


@pytest.mark.parametrize("table", ["user; DROP TABLE x", "a b", ""])
def test_transition_refuses_anything_but_plain_names(table):
    with pytest.raises(ValueError):
        transition(MagicMock(rowcount=1), table, {"id": 1}, {}, {"x": 1})


# --- rate limits cannot be raced ------------------------------------------------------------


def test_parallel_attempts_cannot_all_pass_the_limit():
    limit = RateLimit(limit=5, seconds=60)
    start, passed, refused = threading.Barrier(20), [], []

    def attempt():
        start.wait()
        try:
            limit.hit("user:1", "slow down")
            passed.append(1)
        except HTTPException as error:
            assert error.status_code == 429 and "Retry-After" in error.headers
            refused.append(1)

    threads = [threading.Thread(target=attempt) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert (len(passed), len(refused)) == (5, 15)


def test_a_forgotten_attempt_frees_its_slot():
    limit = RateLimit(limit=1, seconds=60)
    stamp = limit.hit("k", "slow down")
    with pytest.raises(HTTPException):
        limit.hit("k", "slow down")
    limit.forget("k", stamp)
    limit.hit("k", "slow down")


# --- the schema and its migration declare the same invariants -------------------------------


def test_init_sql_carries_the_integrity_migration():
    init = (DATABASE / "init.sql").read_text(encoding="utf-8")
    migration = (DATABASE / "migration-integrity/301_state_machine_integrity.sql").read_text(
        encoding="utf-8"
    )
    for name in (
        "edition_release_no_update",
        "edition_release_no_delete",
        "box_set_released_stays_public",
        "fk_release_set",
        "fk_vote_release",
        "fk_override_release",
        "uq_override_active",
        "'superseded'",
    ):
        assert name in init and name in migration, name
    assert "ON DELETE CASCADE" not in init.split("CREATE TABLE IF NOT EXISTS edition_release")[
        1
    ].split("CREATE TABLE IF NOT EXISTS vote_right_change")[0].replace(
        "REFERENCES `user`(id) ON DELETE CASCADE", ""
    )


def test_a_rate_limit_window_opens_again_exactly_when_it_ends(clock):
    limit = RateLimit(limit=2, seconds=60)
    limit.hit("k", "slow down")
    clock.advance(30)
    limit.hit("k", "slow down")
    with pytest.raises(HTTPException) as refused:
        limit.hit("k", "slow down")
    assert refused.value.headers["Retry-After"] == "31"  # the first attempt leaves in 30 s
    clock.advance(30)  # the first attempt is now exactly a window old
    limit.hit("k", "slow down")


def test_timestamps_follow_the_frozen_clock(clock, monkeypatch):
    connection = MagicMock()
    monkeypatch.setattr("mysql.connector.connect", lambda **kwargs: connection)
    NotificationDataController().mark_read(7, None)
    stamp = connection.cursor.return_value.execute.call_args.args[1][0]
    clock.advance(5)
    NotificationDataController().mark_read(7, None)
    later = connection.cursor.return_value.execute.call_args.args[1][0]
    assert (later - stamp).total_seconds() == 5
