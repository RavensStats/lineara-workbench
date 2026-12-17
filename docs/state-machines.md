# State machines and the rules that keep them

Several records in the workbench move through states: an edition is released, a vote is cast and
withdrawn, a correction is reviewed, a notification is read. This page lists the transitions that
matter for data integrity, who may make them, and where the rule is enforced. Where it can, the
database enforces the rule too (`migration-integrity/301_state_machine_integrity.sql` and
`302_state_machine_followups.sql`, also in `init.sql`), so a bug in a route or a hand-written
query cannot break it.

Tests: `backend/tests/test_state_machine_integrity.py` and `test_state_machine_followups.py`
(routes and SQL, in memory), and their `*_mysql.py` twins (constraints, triggers and locks, real
MySQL).

## Writing a transition

A transition says which state it expects, and the expectation and the write happen in one
statement or one transaction:

* `transition(cursor, table, key, expected, changes)` in `data_controller/data_controller.py` runs
  `UPDATE table SET changes WHERE key AND expected` (NULL-safe) and raises `Conflict` unless one
  row changed. Routes answer 409. Use it on the cursor of the transaction that made the checks.
* When the guard needs a read (does this edition have releases?), lock the row first with
  `SELECT ... FOR UPDATE` in the same transaction as the write.
* Rate limits use `RateLimit.hit`, which checks and counts in one step under a lock.

## Copies and merges

| Rule | Enforced by |
|---|---|
| A copy is read in one consistent snapshot: its `version` always belongs to the boxes returned with it | `BoxSetDataController.load` (`START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY`, one connection) |
| "Correct the boxes" on a tablet gives one copy even when two tabs (or a double click) ask at once | `create_from_tablet` looks up and inserts under `SELECT ... FOR UPDATE` on the owner's row |
| A merge names the version of every copy it merges (422 without) | `merge_versions` |
| ...and those versions are checked again where the edition is written, with the copies share-locked until it commits; 409 if one was saved or deleted since | `create_edition(..., source_versions)` (`SELECT ... FOR SHARE`, `StaleVersion`) |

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
| `user.can_vote` and its log `vote_right_change` change together, in that one transaction; no other code writes the flag | `set_voting_rights`; `test_only_the_voting_rights_transition_writes_can_vote` |
| Every account has a creation time, so the one-day wait before voting is always computed | `user.created_at NOT NULL DEFAULT CURRENT_TIMESTAMP(6)` (302; accounts from before the column get 2000-01-01, which is what NULL meant) |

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

| Rule | Enforced by |
|---|---|
| A correction is pending exactly when it has no review time | `CHECK ((status = 'pending') = (reviewed_at IS NULL))` (`chk_correction_reviewed`, 302). `reviewer_id` cannot be in the check (its FK sets it NULL when the reviewer's account goes) |
| The author may withdraw a correction while it is pending: it is deleted (it was never used). Reviewed: 409; not theirs or missing: 404 | `DELETE /corrections/{id}`, `CorrectionDataController.withdraw` (one conditional `DELETE`; a reviewer's row locks serialise the two) |
| At most 60 submissions an hour per account, so the review queue cannot be flooded | `correction_routes.SUBMISSIONS` (`RateLimit.hit`) |

**Decided: a decision is final.** A reviewer cannot reopen an approved or rejected correction:
the training export may already hold it, and a reopened row would need its supersede undone. If
a decision was wrong, the author (or anyone with the analysis) submits a new correction, and
approving it supersedes the old one.

## Sharing

A person's level on a copy is the higher of their own share and the copy's level for everyone.
Removing a person's share (`DELETE /box-sets/{id}/shares/{user}`) removes only the share: if
everyone may view, comment or edit, so may they, and the share dialog says so next to their name.
Removing a share that does not exist answers 204, so the request can be repeated.

| Rule | Enforced by |
|---|---|
| Sharing again at the same level changes nothing and notifies nobody; a new share or a changed level notifies the person once | `set_share` returns `added`, `changed` or `same`; the route notifies unless `same` |
| Only the owner grants, changes or removes `manage`, and a manager must still manage the copy when their change is written. The check reads the shares after locking the copy's row (as `set_everyone` and `create_release` do), so an owner's promotion made after a manager's request was let in is not overwritten | `set_share`, `remove_share` (`SELECT ... FOR UPDATE` on `box_set`, `OwnerOnlyManage` → 403) |

**Decided: no notification for losing access.** Removing a share sends nothing; the notification
would link to a copy the person can no longer open. A changed level (also a lower one) is
notified like a new share.

## Comments

A box's thread outlives a delete of the box (deletes are soft, so an undo brings the box back).
The API marks each such comment `box_deleted`, the thread says "This box was deleted", and
nobody can add to it (422) until the delete is undone.

## Glyph activity

* `POST /glyphs/seen` only marks a glyph of the corpus (its tablet and position are in the glyph
  index; 404 otherwise), so an account keeps at most one row per real glyph.
* Others' activity is counted with `NOT (author_id <=> me)`: a comment or change whose author's
  account was deleted (author NULL) still counts.

## The reader and uploaded images

* A reading waits at most `tablet_demo.INFERENCE_WAIT_SECONDS` for the reader, then gives up
  with `ReaderBusy` (503 with `Retry-After`), so a burst cannot hold every worker thread.
* An upload writes its image file before the analysis rows commit. If the server stops in
  between, the file has nothing pointing to it. `scripts/sweep_orphan_images.py` deletes image
  files that no `analysis_image` row names and that are older than an hour (so an upload in
  progress is never touched); run it daily on the server (`--dry-run` lists them).

## Invites

* An invite link is checked with `POST /invites/check` and the token in the body (with
  `X-Requested-With`), like a password reset link, so the token stays out of access logs. The
  link itself is still `/register?invite=…`, a page URL, not an API call.
* A new invite request counts the pending ones and inserts under one named lock
  (`GET_LOCK('invite_request_cap')`, released when its connection closes after the commit), so
  concurrent requests cannot pass the 200-pending cap. If the lock is not free within 5 s the
  request is answered like a full queue (429, "try again later").

## Accounts

```
active --suspend (admin, reason)--> suspended --lift (admin, reason)--> active
active or suspended --delete (the account's owner, with its password)--> deleted (final)
```

`user.deleted_at` and `user.suspended_at` (`migration-accounts/601_account_states.sql`) hold the
state; `account_state()` in `user_data_controller.py` reads it (deleted wins). Only an active
account can be used or changed:

| Rule | Enforced by |
|---|---|
| A deleted or suspended account cannot log in, and gets the wrong-password answer at the same cost (one dummy password check; a deleted account's `!` would fail at once and the timing would tell) | `authenticate` |
| ...nor use a session it still has | `get_session_user` (joins on the account's state) |
| Suspending ends every session and unused reset link, in the suspending transaction | `set_suspended` |
| No reset link is made for a deleted or suspended account (409), and one made before cannot be checked or used | `create_password_reset`, `password_reset_user`, `reset_password` |
| A suspension and a reset of the same account at once run one after the other: the reset either finishes first (and the suspension then ends its sessions) or sees the suspension and changes nothing | both lock the account's row first (`lock_account_state`, `SELECT ... FOR UPDATE`), then the reset link's row; `test_account_states_mysql.py` |
| Roles and voting rights of a deleted or suspended account cannot change (409) | `set_roles`, `set_voting_rights` (each locks the account's row first) |
| Suspending and lifting only from the other state (409 otherwise); deletion is final, so neither applies to a deleted account (409) | `set_suspended` |
| Two admins suspending each other at once: one is refused, so the site keeps an admin who can log in | `set_suspended` locks both rows in id order and checks the acting admin is still an active admin |
| A suspended admin does not count as "another admin" for the last-admin rules | `set_roles`, `delete_account` |
| Every suspension and lifted suspension is logged with the admin and reason | `moderation_action` (`action` `suspend`/`unsuspend`, `content_type` `user`) in the same transaction |
| Votes of a suspended account are kept but not counted | the vote tallies in `edition_data_controller.py` |
| Deleted and suspended accounts are not offered when sharing or mentioning | `search_usernames`, `search_user_mentions` |
| An invite cannot revive a deleted account: its email was replaced by `former-member-<id>@deleted.example.com`, which cannot register, and admins cannot invite that address (409). An invite to a suspended account's address cannot register a second account (the email is taken) | `create_user`, `POST /admin/invites` |

Decisions: suspension keeps the password, roles and voting rights as they were, so lifting it
restores the account exactly; roles cannot be changed while suspended, so the admin list shows
what the account will have again. A suspended account is not told why it cannot log in (the login
answer is the same as for a wrong password); the reason is for admins. Suspending replaces the
earlier operator practice of editing the password hash by hand, which a reset link silently
undid.

## Notifications

* "Mark all read" sends `up_to`, the newest notification the bell shows, so one that arrived after
  the list was loaded stays unread.
* `notification.kind` is an `ENUM` of the kinds in `notifications.KINDS` and the API's response
  model; a test fails if the three disagree. Adding a kind means changing all three and adding a
  migration.
