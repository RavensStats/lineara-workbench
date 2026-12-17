import os
import pytest

# The app warms its models in a background thread at startup; tests start the
# app many times and mock the models, so they skip it.
os.environ.setdefault("PRELOAD_MODELS", "0")


@pytest.fixture(autouse=True)
def private_tablet_storage(monkeypatch, tmp_path):
    monkeypatch.setenv("TABLET_STORAGE_DIR", str(tmp_path / "tablets"))


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """Rate limits (#98) are per process: start every test from zero."""
    from backend.app.invites import NOTIFIER
    from backend.app.rate_limit import (
        COMMENTS,
        FAILED_LOGINS,
        INVITE_CHECKS,
        INVITE_REQUESTS_DAY,
        INVITE_REQUESTS_HOUR,
        REGISTRATIONS,
        UPLOADS,
    )

    for limit in (
        COMMENTS,
        FAILED_LOGINS,
        UPLOADS,
        INVITE_REQUESTS_HOUR,
        INVITE_REQUESTS_DAY,
        INVITE_CHECKS,
        REGISTRATIONS,
    ):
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
