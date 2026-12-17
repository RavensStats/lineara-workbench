"""SQL for edition releases, votes, the admin override and voting rights (workbench, story E).
The rules (who may vote, which edition is accepted) are in backend/app/routes/edition_routes.py."""

import json
from collections.abc import Callable
from datetime import UTC, datetime

from mysql.connector.errors import IntegrityError

from backend.app.data_controller.data_controller import Conflict, DataController, transition
from backend.app.data_controller.user_data_controller import AccountInactive, lock_account_state

ER_DUP_ENTRY = 1062


class StaleEdition(Conflict):
    """The edition was saved since the releaser saw it."""


class NothingNewToRelease(Conflict):
    """The latest release already froze the edition's current version."""


class AlreadySo(Conflict):
    """The account's voting rights already are what the admin asked for."""


class OverrideRace(Conflict):
    """Another admin set the tablet's override at the same time."""


RELEASE_COLUMNS = (
    "r.id, r.set_id, r.number, r.tablet_slug, r.title, r.notes, r.version, r.width, r.height, r.boxes, "
    "r.merged_from, r.contributors, r.created_at, u.username AS owner, s.everyone, s.owner_id"
)
RELEASE_FROM = (
    "FROM edition_release r JOIN box_set s ON s.id = r.set_id JOIN `user` u ON u.id = s.owner_id"
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _decoded(row: dict) -> dict:
    for name in ("boxes", "merged_from", "contributors"):
        if isinstance(row.get(name), (str, bytes)):
            row[name] = json.loads(row[name])
    return row


def contributor_names(stored: list, names: dict[int, str]) -> list[str]:
    """Stored contributors (user ids, or usernames in older releases) as sorted usernames."""
    shown = {
        names.get(item, "former member") if isinstance(item, int) else str(item) for item in stored
    }
    return sorted(shown, key=str.casefold)


class EditionDataController(DataController):
    # Releases.

    def create_release(
        self, set_id: int, created_by: int, version: int, snapshot_of: Callable[[], dict]
    ) -> int:
        """Release the edition at `version`, the version the releaser saw (number = the next one),
        and open it to everyone for viewing if it was private, since a release is for others to
        vote on.

        The edition's row stays locked from the version check to the insert, so no save can land
        in between: `snapshot_of()` is called under that lock and sees exactly `version`.
        Raises StaleEdition when the edition is at another version, and NothingNewToRelease when
        the latest release already froze this version."""
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    "SELECT version, everyone FROM box_set WHERE id = %s FOR UPDATE", (set_id,)
                )
                locked = cursor.fetchone()
                if locked is None or locked["version"] != version:
                    raise StaleEdition()
                cursor.execute(
                    "SELECT number, version FROM edition_release WHERE set_id = %s "
                    "ORDER BY number DESC LIMIT 1",
                    (set_id,),
                )
                latest = cursor.fetchone()
                if latest is not None and latest["version"] == version:
                    raise NothingNewToRelease()
                number = (latest["number"] if latest else 0) + 1
                snapshot = snapshot_of()
                if snapshot["version"] != version:  # cannot happen while the row is locked
                    raise StaleEdition()
                cursor.execute(
                    "INSERT INTO edition_release (set_id, number, tablet_slug, title, notes, version, width, height, "
                    "boxes, merged_from, contributors, created_by, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        set_id,
                        number,
                        snapshot["tablet"],
                        snapshot["title"],
                        snapshot["notes"],
                        snapshot["version"],
                        snapshot["width"],
                        snapshot["height"],
                        json.dumps(snapshot["boxes"]),
                        json.dumps(snapshot["merged_from"]),
                        json.dumps(snapshot["contributors"]),
                        created_by,
                        _now(),
                    ),
                )
                release_id = cursor.lastrowid
                cursor.execute(
                    "UPDATE box_set SET everyone = 'view' WHERE id = %s AND everyone = 'none'",
                    (set_id,),
                )
            finally:
                cursor.close()
        return release_id

    def release(self, release_id: int) -> dict | None:
        rows = self._rows(f"SELECT {RELEASE_COLUMNS} {RELEASE_FROM} WHERE r.id = %s", (release_id,))
        return self._named([_decoded(rows[0])])[0] if rows else None

    def releases_of(self, set_id: int) -> list[dict]:
        return self._named(
            [
                _decoded(row)
                for row in self._rows(
                    f"SELECT {RELEASE_COLUMNS} {RELEASE_FROM} WHERE r.set_id = %s ORDER BY r.number DESC",
                    (set_id,),
                )
            ]
        )

    def tablet_releases(self, slug: str) -> list[dict]:
        """Releases of the tablet's editions that are open to everyone, oldest first."""
        return self._named(
            [
                _decoded(row)
                for row in self._rows(
                    f"SELECT {RELEASE_COLUMNS} {RELEASE_FROM} WHERE r.tablet_slug = %s "
                    "AND s.everyone <> 'none' ORDER BY r.created_at, r.id",
                    (slug,),
                )
            ]
        )

    def _named(self, rows: list[dict]) -> list[dict]:
        """Contributors as usernames. Releases store user ids, resolved here when read, so a deleted
        account shows as its pseudonym (former-member-<id>); releases from before that stored
        usernames, which are shown as they are."""
        ids = sorted(
            {
                item
                for row in rows
                for item in row.get("contributors") or []
                if isinstance(item, int)
            }
        )
        if not ids:
            return rows
        names = {
            row["id"]: row["username"]
            for row in self._rows(
                f"SELECT id, username FROM `user` WHERE id IN ({', '.join(['%s'] * len(ids))})",
                tuple(ids),
            )
        }
        for row in rows:
            row["contributors"] = contributor_names(row.get("contributors") or [], names)
        return rows

    def released_tablets(self) -> list[str]:
        """Tablets with a release of an edition open to everyone."""
        return [
            row["tablet_slug"]
            for row in self._rows(
                "SELECT DISTINCT r.tablet_slug FROM edition_release r JOIN box_set s ON s.id = r.set_id "
                "WHERE s.everyone <> 'none' ORDER BY r.tablet_slug",
                (),
            )
        ]

    def released_state(self) -> dict[str, dict]:
        """For every tablet with a release open to everyone, everything `_editions` reads for
        anonymous visitors: {slug: {"releases": [...] oldest first, "counts": {release id: (votes,
        reviewers)}, "override": row or None}}. Three queries on one connection, so a search over
        every accepted edition does not open connections per tablet."""
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    f"SELECT {RELEASE_COLUMNS} {RELEASE_FROM} WHERE s.everyone <> 'none' "
                    "ORDER BY r.tablet_slug, r.created_at, r.id"
                )
                releases = [_decoded(row) for row in cursor.fetchall()]
                cursor.execute(
                    "SELECT v.tablet_slug, v.release_id, COUNT(*) AS votes, "
                    "COALESCE(SUM(u.is_reviewer), 0) AS reviewers "
                    "FROM edition_vote v JOIN `user` u ON u.id = v.user_id "
                    "WHERE u.can_vote AND u.suspended_at IS NULL GROUP BY v.tablet_slug, v.release_id"
                )
                votes = cursor.fetchall()
                cursor.execute(
                    "SELECT o.tablet_slug, o.release_id, u.username AS admin, o.comment, o.created_at "
                    "FROM edition_override o LEFT JOIN `user` u ON u.id = o.admin_id "
                    "WHERE o.cleared_at IS NULL ORDER BY o.created_at, o.id"
                )
                overrides = cursor.fetchall()
            finally:
                cursor.close()
        state: dict[str, dict] = {}
        for row in releases:
            state.setdefault(row["tablet_slug"], {"releases": [], "counts": {}, "override": None})[
                "releases"
            ].append(row)
        for row in votes:
            if row["tablet_slug"] in state:
                state[row["tablet_slug"]]["counts"][row["release_id"]] = (
                    int(row["votes"]),
                    int(row["reviewers"]),
                )
        for row in overrides:  # oldest first, so the newest live override is kept
            slug = row.pop("tablet_slug")
            if slug in state:
                state[slug]["override"] = row
        return state

    # Votes. Only accounts that may vote, and are not suspended, are counted; their votes are kept
    # while they may not.

    def vote_counts(self, slug: str) -> dict[int, tuple[int, int]]:
        """release id -> (votes, of which by reviewers)."""
        rows = self._rows(
            "SELECT v.release_id, COUNT(*) AS votes, COALESCE(SUM(u.is_reviewer), 0) AS reviewers "
            "FROM edition_vote v JOIN `user` u ON u.id = v.user_id "
            "WHERE v.tablet_slug = %s AND u.can_vote AND u.suspended_at IS NULL GROUP BY v.release_id",
            (slug,),
        )
        return {row["release_id"]: (int(row["votes"]), int(row["reviewers"])) for row in rows}

    def my_vote(self, slug: str, user_id: int) -> int | None:
        rows = self._rows(
            "SELECT release_id FROM edition_vote WHERE tablet_slug = %s AND user_id = %s",
            (slug, user_id),
        )
        return rows[0]["release_id"] if rows else None

    def voter(self, user_id: int) -> dict | None:
        """{can_vote, old_enough}: whether the account may vote and has existed for a day."""
        rows = self._rows(
            "SELECT can_vote, (created_at <= NOW(6) - INTERVAL 1 DAY) AS old_enough "
            "FROM `user` WHERE id = %s",
            (user_id,),
        )
        return (
            {"can_vote": bool(rows[0]["can_vote"]), "old_enough": bool(rows[0]["old_enough"])}
            if rows
            else None
        )

    def vote(self, slug: str, user_id: int, release_id: int) -> None:
        self._rows(
            "INSERT INTO edition_vote (tablet_slug, user_id, release_id, created_at) VALUES (%s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE release_id = VALUES(release_id), created_at = VALUES(created_at)",
            (slug, user_id, release_id, _now()),
            fetch=False,
        )

    def unvote(self, slug: str, user_id: int) -> None:
        self._rows(
            "DELETE FROM edition_vote WHERE tablet_slug = %s AND user_id = %s",
            (slug, user_id),
            fetch=False,
        )

    # The admin override.

    def current_override(self, slug: str) -> dict | None:
        rows = self._rows(
            "SELECT o.release_id, u.username AS admin, o.comment, o.created_at FROM edition_override o "
            "LEFT JOIN `user` u ON u.id = o.admin_id WHERE o.tablet_slug = %s AND o.cleared_at IS NULL "
            "ORDER BY o.created_at DESC, o.id DESC LIMIT 1",
            (slug,),
        )
        return rows[0] if rows else None

    def set_override(self, slug: str, release_id: int, admin_id: int, comment: str) -> None:
        """Replace the tablet's override (the old one is kept, cleared, for the record)."""
        stamp = _now()
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "UPDATE edition_override SET cleared_at = %s, cleared_by = %s, clear_comment = %s "
                    "WHERE tablet_slug = %s AND cleared_at IS NULL",
                    (stamp, admin_id, "Replaced: " + comment, slug),
                )
                try:
                    cursor.execute(
                        "INSERT INTO edition_override (tablet_slug, release_id, admin_id, comment, created_at) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (slug, release_id, admin_id, comment, stamp),
                    )
                except IntegrityError as error:  # uq_override_active: another admin's won
                    if error.errno == ER_DUP_ENTRY:
                        raise OverrideRace() from error
                    raise
            finally:
                cursor.close()

    def clear_override(self, slug: str, admin_id: int, comment: str) -> bool:
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "UPDATE edition_override SET cleared_at = %s, cleared_by = %s, clear_comment = %s "
                    "WHERE tablet_slug = %s AND cleared_at IS NULL",
                    (_now(), admin_id, comment, slug),
                )
                return cursor.rowcount > 0
            finally:
                cursor.close()

    # Voting rights.

    def voting_rights(self, user_id: int) -> dict | None:
        rows = self._rows(
            "SELECT u.can_vote, c.reason, a.username AS changed_by, c.created_at AS changed_at FROM `user` u "
            "LEFT JOIN vote_right_change c ON c.id = (SELECT MAX(id) FROM vote_right_change WHERE user_id = u.id) "
            "LEFT JOIN `user` a ON a.id = c.admin_id WHERE u.id = %s",
            (user_id,),
        )
        return {**rows[0], "can_vote": bool(rows[0]["can_vote"])} if rows else None

    def set_voting_rights(self, user_id: int, admin_id: int, can_vote: bool, reason: str) -> bool:
        """Grant or remove; False when there is no such user. The change and its reason are kept.
        Raises AlreadySo when the rights already are `can_vote` (nothing is logged twice), and
        AccountInactive for a deleted or suspended account."""
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                state = lock_account_state(cursor, user_id)
                if state is None:
                    return False
                if state != "active":
                    raise AccountInactive(state)
                try:
                    transition(
                        cursor,
                        "user",
                        {"id": user_id},
                        {"can_vote": not can_vote},
                        {"can_vote": can_vote},
                    )
                except Conflict:
                    cursor.execute("SELECT id FROM `user` WHERE id = %s", (user_id,))
                    if cursor.fetchone() is None:
                        return False
                    raise AlreadySo() from None
                cursor.execute(
                    "INSERT INTO vote_right_change (user_id, admin_id, granted, reason, created_at) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (user_id, admin_id, can_vote, reason, _now()),
                )
            finally:
                cursor.close()
        return True

    def _rows(self, query: str, params: tuple, fetch: bool = True) -> list[dict]:
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(query, params)
                return cursor.fetchall() if fetch else []
            finally:
                cursor.close()
