# Security notes (#98)

What the app does about abuse, and what is left to the deployment.

## Accounts and sessions
- Sessions are server-side, in an HttpOnly, SameSite=Lax cookie (Secure unless
  `SESSION_COOKIE_SECURE=0`). Every write needs the CSRF token the session gives out.
- Failed logins: at most 10 per account and per client address in 15 minutes (429 with
  `Retry-After`).
- `/users/{id}/email` and `/users/{id}/username` answer only for yourself, or for anyone to an
  admin; others get 404, so accounts cannot be listed by counting ids. The user search for sharing
  returns usernames only, to logged-in users, at most 10.
- The frontend refuses a write if, since the page loaded, another tab logged in as someone else.

## Limits
| What | Limit |
|---|---|
| Upload body | 10 MB, checked from `Content-Length` before the body is read (411 without it) |
| Uploads | 200 per user per day (429) |
| Image size | 40 megapixels, PNG or JPEG only |
| Model reading of a corpus tablet | login needed; one at a time, busy is 503; results cached for the whole corpus |
| Comments on copies | 2000 characters; 10 a minute per person; lists return the newest 500 |
| Saves | 500 changes per save, 2000 boxes per copy; coordinates must be finite and inside the image |
| The reader (uploads, demo, crop and sketch search) | one request at a time; a request waits at most `INFERENCE_WAIT_SECONDS` (5 s) and then gets 503 "busy" with `Retry-After`, so waiting requests cannot fill the worker threads |
| Public HT13 demo | `confidence` is rounded to steps of 0.05; each step is read once per model and then served from memory |
| Tablet thumbnails | `width` is rounded up to 120, 240, 480 or 960 px; renderings are cached |
| Edition PNG/SVG exports | rendered once per release and kept in memory (32 most recent) |
| Edition search | reads every accepted edition with three queries on one connection |
| Page sizes | every `limit` and `offset` has a maximum; `test_every_page_size_and_offset_is_capped` fails for a new list endpoint without one |
| Tablet readings | served only for tablets in the downloaded corpus; requests never fetch from lineara.eu (an admin downloads the corpus) |
| CSV exports | cells starting with `=`, `+`, `-`, `@`, tab or carriage return get a leading `'`, so spreadsheets show them as text |

The rate limits are counted in the server process's memory: they reset on restart and are per
worker. A deployment with several workers should also limit at the reverse proxy.

## Model files
Weights are pickles, so a replaced file could run code in the API process. The backend:
- loads a model file (weights, sign catalogue, reader config, neighbour bank, comparer, glyph
  embeddings) only if its SHA-256 is pinned for its name in `scripts/release_manifest.json`, and
  refuses and logs any other (`backend/app/model_integrity.py`); the routes then answer 503 as when
  no reader is installed. `MODEL_INTEGRITY=off` is for local training only.
- loads Ultralytics weights in restricted mode (`ULTRALYTICS_SAFE_LOAD=1`, set before Ultralytics
  is imported and forced again after), with `YOLO_AUTOINSTALL=False` and `YOLO_OFFLINE=1`, so a
  checkpoint cannot install packages and Ultralytics does not phone home;
- loads the comparer with `weights_only=True` and only numpy arrays allowed;
- only uses the classifier itself as the neighbour bank's backbone: `knn.backbone` values that
  would download code or weights at run time (`dinov2`, `resnet50`) are refused.

A new model is a new release and a new entry in the manifest, reviewed in a pull request.

## Training data
Anyone can register and correct boxes, so the admin export takes admins' and reviewers' copies
unless asked for everyone's (`owner_trusted` marks each copy).

## Account deletion and moderation
See docs/privacy.md: deleting an account pseudonymises it and removes its private data and
uploaded image files; removals of community content are recorded in `moderation_action`.
Admins suspend accounts from the Admin page (docs/roles.md); suspensions and lifted suspensions
are recorded there too. Deleted and suspended accounts are refused on every path that could
make them usable again: login, sessions, reset links (made or used), roles and voting rights
(docs/state-machines.md, "Accounts").

## Left for later
- There is no per-user disk quota beyond the daily upload count.
