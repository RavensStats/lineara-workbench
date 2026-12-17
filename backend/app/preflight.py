"""Fail-closed checks before a production backend starts (APP_ENV=production).

Each check guards a setting that is convenient in development and unsafe on the public site.
When any fails, the backend logs every problem and refuses to start, so a mistake in the
deployment's environment stops the deploy instead of going live. Outside production nothing is
checked.
"""

import logging
import os
import re

from backend.app import invites, scripts
from backend.app.auth import cookie_secure, env_reviewers
from backend.app.data_controller.data_controller import DataController
from backend.app.data_controller.user_data_controller import DEV_SEED_HASH

log = logging.getLogger(__name__)
DEV_EMAIL = "dev@ase3.com"
# Privileges the application's database user must not hold: it only reads and writes rows.
# Schema changes run as a separate migration user.
FORBIDDEN = re.compile(r"\b(ALL PRIVILEGES|DROP|GRANT OPTION|SUPER|CREATE USER|FILE|SHUTDOWN)\b")


class PreflightError(RuntimeError):
    """The production configuration is unsafe; the message lists every problem."""


def production() -> bool:
    return invites.production()


class PreflightDataController(DataController):
    def dev_accounts(self) -> int:
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "SELECT COUNT(*) FROM `user` WHERE email = %s OR password = %s",
                    (DEV_EMAIL, DEV_SEED_HASH),
                )
                return int(cursor.fetchone()[0])
            finally:
                cursor.close()

    def grants(self) -> list[str]:
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute("SHOW GRANTS FOR CURRENT_USER()")
                return [row[0] for row in cursor.fetchall()]
            finally:
                cursor.close()


def problems(app, controller: PreflightDataController) -> list[str]:
    """Everything unsafe about this configuration for production (empty when it is fine)."""
    found = []
    if not cookie_secure():
        found.append("SESSION_COOKIE_SECURE is off: session cookies would be sent over plain HTTP.")
    if os.getenv("REGISTRATION_MODE", "").strip().lower() == "open":
        found.append("REGISTRATION_MODE=open: anyone could register. Use invite.")
    _, _, names = env_reviewers()
    if names:
        found.append(
            "SIGN_REVIEWERS lists names that are not user ids or emails "
            f"({', '.join(sorted(names))}); list reviewers by id or email."
        )
    if os.getenv("MODEL_INTEGRITY", "").strip().lower() == "off":
        found.append("MODEL_INTEGRITY=off: model files would load without their pinned SHA-256.")
    try:
        scripts.check()  # a rune site needs only its inventory, not the Linear A model files
    except (ValueError, OSError) as error:
        found.append(f"SCRIPT: {error}")
    if app.docs_url or app.redoc_url or app.openapi_url:
        found.append("The API docs (/docs, /redoc, /openapi.json) are enabled.")
    try:
        if controller.dev_accounts():
            found.append(
                f"The development account ({DEV_EMAIL} or its published password) exists. "
                "Run migration-auth/402_retire_dev_account.sql or delete it."
            )
        risky = [grant for grant in controller.grants() if FORBIDDEN.search(grant.upper())]
        if risky:
            found.append(
                "The database user may change the schema or grant privileges: "
                + "; ".join(risky)
                + ". Give the app a user with SELECT, INSERT, UPDATE and DELETE only."
            )
    except Exception as error:  # noqa: BLE001  (fail closed: an unchecked database is a problem)
        found.append(f"The database could not be checked: {type(error).__name__}.")
    return found


def run(app, controller: PreflightDataController | None = None) -> None:
    """Raise PreflightError when APP_ENV=production and the configuration is unsafe."""
    if not production():
        return
    found = problems(app, controller or PreflightDataController())
    if found:
        for problem in found:
            log.critical("Preflight: %s", problem)
        raise PreflightError("Refusing to start in production:\n- " + "\n- ".join(found))
    log.info("Preflight: production configuration checked")
