"""The one-pass read of every released tablet agrees with the per-tablet queries, on MySQL."""

import os

import pytest

from backend.app.data_controller.edition_data_controller import EditionDataController
from backend.tests.mysql_fixtures import an_edition, people, snapshot

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]


def test_released_state_matches_the_per_tablet_queries():
    editions = EditionDataController()
    with people(3) as (owner, first_voter, second_voter):
        slugs = [f"STATE-{owner}-{i}" for i in range(2)]
        releases = []
        for slug in slugs:
            for _ in range(2):  # two editions of each tablet, one release each
                set_id = an_edition(owner, slug)
                releases.append(
                    editions.create_release(
                        set_id, owner, 0, lambda s=set_id, t=slug: {**snapshot(s, 0), "tablet": t}
                    )
                )
        editions.vote(slugs[0], first_voter, releases[1])
        editions.vote(slugs[0], second_voter, releases[1])
        editions.vote(slugs[1], first_voter, releases[2])
        editions.set_override(slugs[1], releases[3], owner, "An admin's choice for this tablet.")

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
