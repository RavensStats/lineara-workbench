# Admin and reviewer roles (#80)

Two roles sit on each account, both off by default:

| Role | Lets the user | Set by |
|---|---|---|
| Admin | open the **Admin** page, grant and remove roles, export corrections for training (#87) | another admin, or SQL for the first one |
| Reviewer | approve or reject sign corrections on the **Review** page | an admin, or `SIGN_REVIEWERS` in `.env` (user ids or emails) |

The development account `dev@ase3.com` / `dev` is both. It exists only in databases made by
`docker-compose.yml` (local development and CI), which loads `backend/app/database/dev-seed.sql`;
`init.sql` creates no account. The API checks the role on every request; the frontend only hides
links the API would refuse.

## Setup

For a database created before this feature, apply the migration once. It is safe to
run again, and it makes the development account an admin and a reviewer (only while it still has
the development password):

```bash
mysql -h 127.0.0.1 -P 3306 -u YOUR_MYSQL_USER -p ase3 < backend/app/database/migration-80/080_user_roles.sql
```

To make the first admin on a deployment (which never has the development account):

```sql
UPDATE `user` SET is_admin = TRUE WHERE username = 'their-username';
```

From then on, admins manage roles on the **Admin** page.

## Rules

- An admin cannot remove their own admin role, and nobody can remove the last admin's
  (409): the site always keeps one.
- Accounts listed in `SIGN_REVIEWERS` by user id or email are reviewers whatever their role
  says. The admin page shows them as reviewers and explains why the box is locked. Usernames
  in the list are ignored (and stop a production start): anyone could register a listed name.
- Role changes apply on the user's next request; no new login is needed.

## API

| Route | Who | Does |
|---|---|---|
| `GET /admin/users?q=&limit=&offset=` | admins | users whose username or email contains `q` (literally, `%` and `_` included), by username, 50 per page, with the total |
| `PATCH /admin/users/{id}` | admins, with the CSRF token | sets `admin`, `reviewer` or both; a missing role is left as it is |
| `POST /admin/users/{id}/password-reset` | admins, with the CSRF token | a one-time link for that account to set a new password (see below) |
| `POST /admin/users/{id}/suspend` | admins, with the CSRF token | suspends the account, with a `reason` of at least 15 characters (see below) |
| `POST /admin/users/{id}/unsuspend` | admins, with the CSRF token | lifts the suspension, with a `reason` |

`/users/me` and the login response carry `admin` and `reviewer` flags beside the
user; the user object itself is unchanged.

Each user row carries its `state` (`active`, `suspended` or `deleted`) and, while suspended, when
and why.

Errors: 401 when logged out, 403 for non-admins or a missing CSRF token, 404 for an
unknown user, 409 when removing your own admin role, when suspending yourself, or when the account
is deleted or suspended (see below), 422 for a body with no role or a short reason,
503 when the database is unavailable.

## Accounts and passwords

- **New usernames** have 3 to 64 letters, digits, dots, hyphens and underscores, starting with a
  letter or digit, after NFKC normalisation (full-width letters become plain ones). Names that
  look official (`admin`, `root`, `dev`, `moderator`, `support`, `system`, ...) are reserved.
  Existing accounts keep their names. New passwords need at least 10 characters.
- **Logging in**: failed attempts count per client address (an IPv6 /64 counts as one), 30 in
  15 minutes, and per account from that client, 10 in 15 minutes. The account is the account the
  email or username names, so every spelling of it (email or username, case, accents, full
  width) shares one count. Across all clients an account gets 10 free failures in 15 minutes and
  then a growing wait (2 s, 4 s, ... at most 5 minutes); clients that logged in to it in the last
  30 days skip that wait, so guessing never locks the owner out. Logins for accounts that do not
  exist check a dummy password, so the answer takes as long either way. The counts live in each
  backend process's memory.
- **Changing your password**: the **Profile** page (`POST /users/me/password`, with the current
  password). It logs the account out on every other device and starts a new session here.
- **Forgotten passwords**: an admin makes a one-time reset link on the **Admin** page (*Reset
  link*, `POST /admin/users/{id}/password-reset`) and gives it to the person over a channel they
  trust. The link (`/reset-password?token=...`) works once, for 24 hours; making a new one
  replaces the old one, and only the token's hash is stored (`password_reset`,
  `migration-auth/401_password_reset.sql`). Using it (`POST /users/password-reset`) sets the
  password and logs the account out everywhere. This was chosen over emailed resets: it needs no
  mail server, and it cannot be used to find out which emails have accounts.
- **Suspending an account**: an admin clicks *Suspend* on the **Admin** page and gives a reason
  (kept in `moderation_action`). The account is logged out everywhere and its unused reset links
  stop working. Until an admin lifts the suspension (*Lift suspension*, also with a reason) it
  cannot log in (it gets the same answer as a wrong password), and it cannot be given a reset
  link, roles or voting rights (409). Its votes are kept but not counted, and it is not offered
  in the share and mention searches. Its password is kept, so after the suspension is lifted it
  logs in as before. Admins cannot suspend themselves.
- **Deleted accounts** (`former-member-<id>`, docs/privacy.md) stay deleted: they cannot log in,
  and an admin cannot give them a reset link, roles, voting rights or a suspension (409).
  Nothing undoes a deletion. An invite to a deleted account's `@deleted.example.com` address is
  refused (409).

## Production start checks

With `APP_ENV=production` the backend refuses to start (and logs why) when
`SESSION_COOKIE_SECURE` is off, `REGISTRATION_MODE` is `open`, `SIGN_REVIEWERS` lists a username,
the development account or its password exists, the API docs are on, or the database user may
`DROP`, `GRANT` or otherwise change more than rows (`backend/app/preflight.py`). It also turns
`/docs`, `/redoc` and `/openapi.json` off. `migration-auth/402_retire_dev_account.sql` removes
the development password and roles from any account that still has them.

## Training export (#87)

The **Admin** page's *Training data* section downloads every user's corrected boxes (#83), with
the sign corrections reviewers approved (#52), to train the reader on:

| Route | Gives |
|---|---|
| `GET /admin/export/corrections` | JSON in the training annotations' shape: per copy its image size and each box's sign, pixel `xyxy`, where it came from (`model`, `scholar`, `user`), whether the user changed it, and the original sign; then `label_corrections`, #52's approved export |
| `GET /admin/export/corrections.zip` | a YOLO dataset: `images/copy-<id>.png\|jpg`, `labels/copy-<id>.txt` (`class cx cy w h`), `classes.txt` and the JSON as `corrections.json` |

By default only copies whose owner is an admin or a reviewer are exported: anyone can register
and correct boxes, so other users' copies are not vetted. `?everyone=true` (the *Include copies by
all users* box) adds them; every copy carries `owner_trusted`. Both are admins only (403 for everyone else).
The zip is written to a temporary file and streamed, then deleted. Deleted boxes are left out. Boxes with no sign stay
in the JSON (sign null) but cannot be YOLO labels; the zip counts them in
`corrections.json` (`unnamed_boxes_left_out`). A copy whose image is missing on the server is
listed under `missing_images` and left out of the zip's images and labels. Owners appear only as
account numbers. The editor tells users that corrections may be used for training.
