"""Deleting your own account (docs/privacy.md).

The account is pseudonymised, not removed: its row stays, renamed former-member-<id>, with no
email, password or roles, so the public scholarly record (discussion comments, glyph comments,
box edits, released editions, shared copies) stays attributed and citations keep working.
Everything private goes: sessions, notifications, uploads with their images, private notes,
private copies, bookmarks, what they have seen, their votes and access grants, and invite
requests made with their email.
"""

import logging
from datetime import UTC, datetime

from backend.app.data_controller.data_controller import DataController
from backend.app.data_controller.user_data_controller import (
    DELETED_EMAIL_DOMAIN,
    DELETED_USERNAME_PREFIX,
    verify_password,
)
from backend.app.image_storage import remove_image

log = logging.getLogger(__name__)
UNUSABLE_PASSWORD = "!"  # verify_password never accepts it


class WrongPassword(Exception):
    pass


class LastAdmin(Exception):
    """The only admin cannot delete their account: the site would have none."""


def pseudonym(user_id: int) -> str:
    return f"{DELETED_USERNAME_PREFIX}{user_id}"


class AccountDataController(DataController):
    def delete_account(self, user_id: int, password: str) -> None:
        """Pseudonymise the user and delete their private data, in one transaction; then remove
        their uploaded image files. Raises WrongPassword or LastAdmin and changes nothing."""
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    "SELECT id, email, password, is_admin FROM `user` "
                    "WHERE id = %s AND deleted_at IS NULL FOR UPDATE",
                    (user_id,),
                )
                user = cursor.fetchone()
                if user is None or not verify_password(password, user["password"]):
                    raise WrongPassword
                if user["is_admin"]:
                    cursor.execute(
                        # A suspended admin cannot log in, so does not count.
                        "SELECT COUNT(*) AS n FROM `user` WHERE is_admin AND id <> %s "
                        "AND suspended_at IS NULL AND deleted_at IS NULL",
                        (user_id,),
                    )
                    if cursor.fetchone()["n"] == 0:
                        raise LastAdmin
                cursor.execute(
                    "SELECT i.storage_key FROM analysis a JOIN analysis_image i ON i.analysis_id = a.id "
                    "WHERE a.user_id = %s",
                    (user_id,),
                )
                images = [row["storage_key"] for row in cursor.fetchall()]
                for statement in PRIVATE_DATA:
                    cursor.execute(statement, {"user": user_id})
                self._delete_invite_requests(cursor, user["email"])
                name = pseudonym(user_id)
                cursor.execute(
                    "UPDATE `user` SET username = %s, email = %s, password = %s, is_admin = FALSE, "
                    "is_reviewer = FALSE, can_vote = FALSE, deleted_at = %s WHERE id = %s",
                    (
                        name,
                        f"{name}@{DELETED_EMAIL_DOMAIN}",
                        UNUSABLE_PASSWORD,
                        datetime.now(UTC).replace(tzinfo=None),
                        user_id,
                    ),
                )
            finally:
                cursor.close()
        for key in images:  # after the commit: a failed transaction keeps every file
            try:
                remove_image(key)
            except (OSError, ValueError):
                log.warning("Could not remove an image of deleted account %s", user_id)

    def _delete_invite_requests(self, cursor, email: str) -> None:
        """Invite requests hold the applicant's email; any table named invite* with an email
        column is cleared of theirs (the invite feature's tables are not fixed here)."""
        cursor.execute(
            "SELECT TABLE_NAME AS name FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME LIKE 'invite%%' AND COLUMN_NAME = 'email'"
        )
        for row in cursor.fetchall():
            table = row["name"]
            if table.replace("_", "").isalnum():
                cursor.execute(f"DELETE FROM `{table}` WHERE email = %s", (email,))


# Run in order, each with %(user)s. Uploads go last but one: deleting an analysis also deletes
# its discussions (and the comments in them), its corrections, notes and copies (ON DELETE CASCADE).
PRIVATE_DATA = (
    "DELETE FROM user_session WHERE user_id = %(user)s",
    "DELETE FROM notification WHERE user_id = %(user)s",
    "DELETE FROM glyph_seen WHERE user_id = %(user)s",
    "DELETE FROM tablet_bookmark WHERE user_id = %(user)s",
    "DELETE FROM edition_vote WHERE user_id = %(user)s",
    "DELETE FROM community_vote WHERE user_id = %(user)s",
    "DELETE FROM box_set_share WHERE user_id = %(user)s",
    "DELETE FROM analysis_comment WHERE author_id = %(user)s",
    # Private copies of corpus tablets: shared with nobody, open to nobody, never released.
    (
        "DELETE s FROM box_set s WHERE s.owner_id = %(user)s AND s.analysis_id IS NULL "
        "AND s.everyone = 'none' "
        "AND NOT EXISTS (SELECT 1 FROM box_set_share sh WHERE sh.set_id = s.id) "
        "AND NOT EXISTS (SELECT 1 FROM edition_release r WHERE r.set_id = s.id)"
    ),
    "DELETE FROM analysis WHERE user_id = %(user)s",
)
