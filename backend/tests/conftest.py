import os
import pytest

# The app warms its models in a background thread at startup; tests start the
# app many times and mock the models, so they skip it.
os.environ.setdefault("PRELOAD_MODELS", "0")
# Community pages are for members only unless COMMUNITY_VISIBILITY=public. Most tests read them
# as a visitor to test other things; tests of the setting itself set it explicitly.
os.environ.setdefault("COMMUNITY_VISIBILITY", "public")


@pytest.fixture(autouse=True)
def no_real_database(request, monkeypatch):
    """Only tests marked `mysql` reach a real database. Every other test sees one that is down,
    at once: without this, a controller the test did not fake tries to connect and waits for the
    timeout (seconds per call with no server), and in CI it could reach the MySQL container while
    it is still starting, so the answer would depend on timing. A test that fakes the database
    patches `mysql.connector.connect` itself, over this one."""
    if request.node.get_closest_marker("mysql"):
        return
    import mysql.connector

    def down(**kwargs):
        raise mysql.connector.errors.InterfaceError("No database in unit tests (mark it mysql).")

    monkeypatch.setattr(mysql.connector, "connect", down)


@pytest.fixture(autouse=True)
def private_tablet_storage(monkeypatch, tmp_path):
    monkeypatch.setenv("TABLET_STORAGE_DIR", str(tmp_path / "tablets"))


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """Rate limits (#98) are per process: start every test from zero."""
    from backend.app import rate_limit
    from backend.app.invites import NOTIFIER

    for limit in vars(rate_limit).values():
        if isinstance(limit, rate_limit.RateLimit):
            limit.reset()
    NOTIFIER.reset()
    from backend.app.rate_limit import (
        ACCOUNT_BACKOFF,
        FAILED_LOGIN_PAIRS,
        KNOWN_CLIENTS,
        PASSWORD_CHANGES,
    )

    for limit in (ACCOUNT_BACKOFF, FAILED_LOGIN_PAIRS, KNOWN_CLIENTS, PASSWORD_CHANGES):
        limit.reset()
    from backend.app.routes.correction_routes import SUBMISSIONS

    SUBMISSIONS.reset()


class RecordedNotifications:
    """Notifications in memory: rows as NotificationDataController.add takes them."""

    def __init__(self):
        self.rows = []

    def add(self, rows):
        self.rows.extend(rows)

    def to(self, user_id):
        return [row for row in self.rows if row[0] == user_id]


@pytest.fixture(autouse=True)
def notifications(monkeypatch):
    """No test writes notifications to a database; each sees the ones its actions made."""
    from backend.app import notifications as module

    recorder = RecordedNotifications()
    monkeypatch.setattr(module, "SINK", recorder)
    return recorder


@pytest.fixture(autouse=True)
def unpinned_test_weights(monkeypatch):
    """Tests load fake weight files; test_model_integrity.py turns the check back on."""
    from backend.app import model_integrity

    monkeypatch.setattr(model_integrity, "ENFORCE", False)


@pytest.fixture(autouse=True)
def fresh_demo_cache():
    """The HT13 demo caches its answers per model; tests swap the model, so start empty."""
    from backend.app import tablet_demo

    tablet_demo.clear_demo_cache()
    yield
    tablet_demo.clear_demo_cache()


class FrozenClock:
    """A clock that only moves when a test says so: `clock.advance(seconds)`."""

    START = 1_000_000.0

    def __init__(self):
        from datetime import datetime

        self.seconds = 0.0
        self.epoch = datetime(2026, 12, 1, 12, 0, 0)

    def monotonic(self) -> float:
        return self.START + self.seconds

    def now(self):
        from datetime import timedelta

        return self.epoch + timedelta(seconds=self.seconds)

    def advance(self, seconds: float) -> None:
        self.seconds += seconds


@pytest.fixture
def clock(monkeypatch):
    """Freeze time for the app's time-based rules: rate-limit windows (time.monotonic) and the
    timestamps the data controllers write (their `_now`). Tests then move it with advance()."""
    from backend.app import notifications, rate_limit
    from backend.app.data_controller import (
        activity_data_controller,
        box_set_data_controller,
        edition_data_controller,
    )

    frozen = FrozenClock()
    monkeypatch.setattr(rate_limit.time, "monotonic", frozen.monotonic)
    for module in (
        notifications,
        activity_data_controller,
        box_set_data_controller,
        edition_data_controller,
    ):
        monkeypatch.setattr(module, "_now", frozen.now)
    return frozen
