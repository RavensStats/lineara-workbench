"""Removing community content (moderation-review F3): authors delete their own discussions and
comments; admins remove any discussion, comment or glyph annotation.

Removal is soft: the row stays with `removed_at`, `removed_by` and `removed_reason` ('author' or
'moderator'), its text is cleared, and every read path leaves it out or shows a placeholder.
Each removal also writes one `moderation_action` row in the same transaction, so there is a
record of who removed what. An admin's removal keeps what was removed in that row's snapshot
(evidence); an author's own deletion keeps nothing, since they asked for it to be gone.
"""

import json
from datetime import UTC, datetime

REMOVED_BY_AUTHOR = "Deleted by its author."
REMOVED_BY_MODERATOR = "Removed by a moderator."
CONTENT_TYPES = ("discussion", "community_comment", "glyph_annotation")


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def placeholder(reason: str | None) -> str:
    return REMOVED_BY_AUTHOR if reason == "author" else REMOVED_BY_MODERATOR


def record_account(
    cursor, *, actor_id: int, suspend: bool, user_id: int, reason: str, stamp: datetime
) -> None:
    """Append the audit row for suspending an account or lifting its suspension (call inside
    that transaction). The account is the item: content_type 'user', content_id its id."""
    cursor.execute(
        "INSERT INTO moderation_action (actor_id, action, content_type, content_id, target_user_id, "
        "reason, snapshot, created_at) VALUES (%s, %s, 'user', %s, %s, %s, NULL, %s)",
        (actor_id, "suspend" if suspend else "unsuspend", user_id, user_id, reason, stamp),
    )


def record(
    cursor,
    *,
    actor_id: int,
    by_author: bool,
    content_type: str,
    content_id: int,
    target_user_id: int | None,
    reason: str | None = None,
    snapshot: dict | None = None,
    stamp: datetime | None = None,
) -> None:
    """Append the audit row for one removal (call inside the removal's transaction)."""
    assert content_type in CONTENT_TYPES, content_type
    cursor.execute(
        "INSERT INTO moderation_action (actor_id, action, content_type, content_id, target_user_id, "
        "reason, snapshot, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            actor_id,
            "author_delete" if by_author else "remove",
            content_type,
            content_id,
            target_user_id,
            reason,
            None if by_author or snapshot is None else json.dumps(snapshot, default=str),
            stamp or now(),
        ),
    )
