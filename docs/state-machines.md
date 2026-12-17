# State machines and the rules that keep them

Several records in the workbench move through states: an edition is released, a vote is cast and
withdrawn, a correction is reviewed, a notification is read. This page lists the transitions that
matter for data integrity, who may make them, and where the rule is enforced. Where it can, the
database enforces the rule too (`migration-integrity/301_state_machine_integrity.sql`, also in
`init.sql`), so a bug in a route or a hand-written query cannot break it.

Tests: `backend/tests/test_state_machine_integrity.py` (routes and SQL, in memory) and
`backend/tests/test_state_machine_integrity_mysql.py` (constraints and triggers, real MySQL).

## Writing a transition

A transition says which state it expects, and the expectation and the write happen in one
statement or one transaction:

* `transition(cursor, table, key, expected, changes)` in `data_controller/data_controller.py` runs
  `UPDATE table SET changes WHERE key AND expected` (NULL-safe) and raises `Conflict` unless one
  row changed. Routes answer 409. Use it on the cursor of the transaction that made the checks.
* When the guard needs a read (does this edition have releases?), lock the row first with
  `SELECT ... FOR UPDATE` in the same transaction as the write.
* Rate limits use `RateLimit.hit`, which checks and counts in one step under a lock.

## Editions and releases

```
edition --release(version = what you saw)--> released edition (open to everyone, >= view)
released edition --save--> released edition (releases are snapshots; they do not change)
released edition --release(new version)--> one more release
```

| Rule | Enforced by |
|---|---|
| A release names the version the releaser reviewed; 409 if the edition was saved since | `create_release` (`SELECT ... FOR UPDATE`, version compared under the lock) |
| The snapshot is read while the edition is locked, so it is exactly that version | `create_release` calls the route's `snapshot_of` under the lock |
| A version is released at most once (409 "already released") | `create_release` compares with the latest release's version |
| An edition with releases cannot be deleted (409) | `BoxSetDataController.delete`; FK `fk_release_set ... ON DELETE RESTRICT` |
| Votes and overrides keep their release | FKs `fk_vote_release`, `fk_override_release` `ON DELETE RESTRICT` |
| A release row never changes and is never deleted | triggers `edition_release_no_update`, `edition_release_no_delete` |
| A released edition stays open to everyone for at least viewing (409 for `none`) | `BoxSetDataController.set_everyone` (row lock); trigger `box_set_released_stays_public` |

**Why "stays public" and not a "withdrawn" state.** Releasing already opens an edition to
everyone, and votes, the admin override and citations all point at releases. Letting a manager
take a released edition private again silently hid every release, left the override active but
invisible (it came back if the edition was reopened), and left voters backing a release nobody
could see. The simplest rule that keeps votes, overrides and permalinks consistent is that a
release, once made, stays visible. Owners and managers can still change the level between view,
comment and edit. If a real need to withdraw a release appears, add an explicit
`edition_release.withdrawn_at` with its own route that clears the override and tells the voters.

**Removing a release anyway** (a legal request, or tests cleaning up): an operator runs, in one
MySQL session, `SET @edition_release_purge = 1;`, deletes the release's votes and override rows,
then the release, then `SET @edition_release_purge = NULL;`. Nothing in the app does this.

## Votes, overrides and voting rights

| Rule | Enforced by |
|---|---|
| One vote per account per tablet | `PRIMARY KEY (tablet_slug, user_id)` |
| A vote may be withdrawn without voting rights (it is not counted then); the panel shows the button whenever you back a release | `DELETE /tablets/{slug}/vote`, `EditionsPanel.vue` |
| At most one active override per tablet; two admins at once: one gets 409 | `edition_override.active_slug` (the slug while not cleared) + `uq_override_active` |
| Removing (or restoring) voting rights only from the other state; a repeat is 409 and is not logged or notified again | `set_voting_rights` with `transition()` |

## Sign corrections

```
pending --approve (reviewer, not the author)--> approved
pending --reject--> rejected
pending | approved --another correction of the same sign is approved--> superseded
```

Approving a correction supersedes the other pending or approved corrections of the same detected
sign (same analysis and sign id) in the same transaction, after locking all of them in id order,
so two reviewers at once serialise. The training export takes only the latest approved
correction per sign, which also covers rows approved before this rule (the migration marks the
older ones superseded).

## Sharing

A person's level on a copy is the higher of their own share and the copy's level for everyone.
Removing a person's share (`DELETE /box-sets/{id}/shares/{user}`) removes only the share: if
everyone may view, comment or edit, so may they, and the share dialog says so next to their name.
Removing a share that does not exist answers 204, so the request can be repeated.

## Notifications

* "Mark all read" sends `up_to`, the newest notification the bell shows, so one that arrived after
  the list was loaded stays unread.
* `notification.kind` is an `ENUM` of the kinds in `notifications.KINDS` and the API's response
  model; a test fails if the three disagree. Adding a kind means changing all three and adding a
  migration.
