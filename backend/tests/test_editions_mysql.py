"""The one-pass read of every released tablet agrees with the per-tablet queries, on MySQL."""

import os
from uuid import uuid4

import pytest

from backend.app.data_controller.box_set_data_controller import BoxSetDataController
from backend.app.data_controller.edition_data_controller import EditionDataController
from backend.app.data_controller.user_data_controller import UserDataController

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]


def snapshot(slug: str) -> dict:
    return {
        "tablet": slug,
        "title": "t",
        "notes": None,
        "version": 0,
        "width": 10,
        "height": 10,
        "boxes": [],
        "merged_from": [],
        "contributors": [],
    }


def test_released_state_matches_the_per_tablet_queries():
    name = uuid4().hex[:12]
    users = UserDataController()
    editions = EditionDataController()
    people = [
        users.create_user(f"rs-{name}-{i}@ase3.com", f"rs-{name}-{i}", "secret").id
        for i in range(3)
    ]
    slugs = [f"ZZ-{name}-{i}" for i in range(2)]
    try:
        sets = [
            BoxSetDataController().create_edition(people[0], slug, "t", 10, 10, [], [])
            for slug in slugs
        ]
        releases = [
            editions.create_release(set_id, people[0], snapshot(slug))
            for set_id, slug in zip(sets, slugs)
            for _ in range(2)
        ]
        editions.vote(slugs[0], people[1], releases[1])
        editions.vote(slugs[0], people[2], releases[1])
        editions.vote(slugs[1], people[1], releases[2])
        editions.set_override(slugs[1], releases[3], people[0], "an admin's choice")

        state = editions.released_state()
        for slug in slugs:
            assert [row["id"] for row in state[slug]["releases"]] == [
                row["id"] for row in editions.tablet_releases(slug)
            ]
            assert state[slug]["counts"] == editions.vote_counts(slug)
            override = editions.current_override(slug)
            assert (state[slug]["override"] or {}).get("release_id") == (override or {}).get(
                "release_id"
            )
        assert state[slugs[0]]["counts"] == {releases[1]: (2, 0)}
        assert state[slugs[1]]["override"]["release_id"] == releases[3]
    finally:
        with editions.connection() as connection:
            cursor = connection.cursor()
            for slug in slugs:
                cursor.execute("DELETE FROM edition_override WHERE tablet_slug = %s", (slug,))
                cursor.execute("DELETE FROM edition_vote WHERE tablet_slug = %s", (slug,))
                cursor.execute("DELETE FROM edition_release WHERE tablet_slug = %s", (slug,))
            for identifier in people:
                cursor.execute("DELETE FROM `user` WHERE id = %s", (identifier,))
            cursor.close()
