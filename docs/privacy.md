# Privacy and moderation: how the app handles personal data

This page describes what the code does. It is not legal advice. Points marked
**to confirm with the data protection office** are our reading of the law and must be checked
with the University of Fribourg's data protection office before the site is public.

## Uploaded photos

- **Metadata is removed on upload.** `image_storage.strip_metadata` re-encodes every upload with
  Pillow: EXIF (GPS position, camera make and serial, time), XMP, IPTC, JPEG comments and PNG
  text chunks are dropped. Only the colour profile and PNG transparency are kept. The EXIF
  orientation is applied to the pixels first, so the reader, the stored file and every page see
  the same upright image.
- **Uploads stored before this change:** run `python scripts/strip_upload_metadata.py` once on
  the server (`--dry-run` first; back up `TABLET_STORAGE_DIR`). It keeps their pixel orientation,
  because their saved boxes were read from the pixels as stored.
- **Who sees a shared photo.** Starting a discussion asks the uploader whether visitors who are
  not logged in may see the image (`image_public`, off unless ticked). Otherwise the image and its
  symbol crops are served to logged-in users only.

## Community visibility

`COMMUNITY_VISIBILITY` (environment) decides who may read discussions, their comments and
images, public symbols, linked discussions and glyph comments:

| Value | Readers |
|---|---|
| `members` (the default, and anything other than `public`) | logged-in users only |
| `public` | anyone; images still follow the uploader's choice above |

Writing always needs an account. The test suite sets `public` in `backend/tests/conftest.py`
so older tests can read as a visitor; tests of the setting set it explicitly.

## Limits on writing

Per user, in process memory (`rate_limit.py`): 5 new discussions an hour; 10 discussion comments
a minute and 200 a day; 10 glyph comments a minute and 200 a day. A comment may mention at most
5 people. One user's mentions notify at most 50 people an hour: further mentions are saved in the
comment but notify no one.

## Removing content

- **Authors** delete their own discussion comments and their own discussions; they already could
  delete their own glyph comments.
- **Admins** remove any discussion, discussion comment or glyph comment.
- Removal is soft. The row stays with `removed_at`, `removed_by` and `removed_reason`
  (`author` or `moderator`), and its text is cleared. A removed comment keeps its place in the
  thread as "Deleted by its author." or "Removed by a moderator.", without its author. A removed
  discussion is no longer listed, and its image and comments are no longer served. Its title is
  freed for others, and the upload cannot be shared again. A removed glyph comment is no longer
  listed.
- Every removal writes one row in `moderation_action` (who, what, when, an optional reason).
  An admin's removal keeps a snapshot of the removed content there, as evidence. An author's own
  deletion keeps no snapshot, because the author asked for the text to be gone.

## Deleting your account

`DELETE /users/me`, from the Profile page, needs the password again and is limited to 5 wrong
attempts in 15 minutes. The only admin cannot delete their account.

**Deleted:**
- sessions (logged out everywhere) and notifications;
- uploads: the analyses, their image files, sign corrections and private notes;
  discussions started on those uploads go with them, including other people's comments in them;
- private copies of corpus tablets (shared with nobody, not open to everyone, never released);
- bookmarks, the record of which glyphs you opened, edition and discussion votes, and access you
  were given to other people's copies;
- invite requests made with your email address (any `invite*` table with an `email` column).

**Kept, under the pseudonym `former-member-<id>`:** discussion and glyph comments, edits to
shared copies, released editions, and shared or released copies you own. The account row stays
with no email (`former-member-<id>@deleted.example.com`), no usable password, no roles and
`deleted_at` set. The `former-member-` names and that email domain cannot be registered.
Deletion is final: the account cannot log in, and an admin cannot give it a password reset link,
roles, voting rights or an invite at its address (docs/state-machines.md, "Accounts").

**Release contributors** are now stored as user ids and named when read, so a release shows
`former-member-<id>` once its contributor deletes their account. Releases made before this change
stored usernames, and those are left as they are. Citations and exports that people already
downloaded cannot be changed.

### Why public contributions are kept (to confirm with the data protection office)

- Erasure (GDPR Art. 17; Swiss revFADP Art. 32(2)(c)) is met for the private data above.
- For public scholarly contributions we rely on the exception for archiving and scientific
  research (GDPR Art. 17(3)(d), with the Art. 89 safeguard of pseudonymisation) and on a
  legitimate interest in an intact, citable scholarly record. Deleting a comment would break the
  threads others replied in; deleting a released edition would break citations.
- revFADP has no absolute right to erasure but needs a justification for keeping data; the same
  reasoning is meant to be that justification.
- Users can delete individual comments themselves before deleting the account if they want the
  text gone too.
- Database backups keep deleted data until they are rotated out.

**To confirm with the data protection office:** whether the university or the operator is the
controller; whether the Art. 17(3)(d) exception covers comments and edits as well as released
editions; whether keeping the discussions of deleted uploads would be preferable to deleting them
with the upload; and the backup retention period to state in the privacy notice.
