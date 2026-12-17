"""Simple in-process rate limits (#98): failed logins, comments and uploads.

A sliding window per key: at most `limit` events in `seconds`. The counts live in this
process's memory, so they reset on restart and are per worker; that is enough to stop a
script hammering one server, and a deployment with several workers can put a shared limit
(e.g. at the reverse proxy) in front.

Use `hit`: it checks and records in one step under the lock, so concurrent requests cannot all
pass the check before any of them is recorded. An attempt counts when it is let through; a
caller that should not count a success (a login) takes it back with `forget`.
"""

import ipaddress
import time
from collections import deque
from threading import Lock

from fastapi import HTTPException


class RateLimit:
    def __init__(self, limit: int, seconds: float) -> None:
        self.limit = limit
        self.seconds = seconds
        self._events: dict[str, deque] = {}
        self._lock = Lock()

    def _recent(self, key: str, now: float) -> deque:
        events = self._events.setdefault(key, deque())
        while events and events[0] <= now - self.seconds:
            events.popleft()
        return events

    def blocked_for(self, key: str) -> float:
        """Seconds until `key` may act again; 0 when it may act now."""
        now = time.monotonic()
        with self._lock:
            events = self._recent(key, now)
            if len(events) < self.limit:
                return 0.0
            return max(events[0] + self.seconds - now, 0.0)

    def _forget_idle(self) -> None:
        if len(self._events) > 50_000:  # forget idle keys rather than grow without bound
            for idle in [k for k, v in self._events.items() if not v]:
                del self._events[idle]

    def record(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._recent(key, now).append(now)
            self._forget_idle()

    def hit(self, key: str, message: str) -> float:
        """Check and count one attempt for `key` under one lock (so a concurrent burst cannot all
        pass the check first), or raise 429 with Retry-After (counting nothing) when
        it is over the limit. Returns the attempt's stamp, for `forget`."""
        now = time.monotonic()
        with self._lock:
            events = self._recent(key, now)
            if len(events) >= self.limit:
                wait = max(events[0] + self.seconds - now, 0.0)
                raise HTTPException(429, message, headers={"Retry-After": str(int(wait) + 1)})
            events.append(now)
            self._forget_idle()
            return now

    def forget(self, key: str, stamp: float) -> None:
        """Take back one attempt counted by `hit` (e.g. a login that succeeded)."""
        with self._lock:
            events = self._events.get(key)
            if events is not None:
                try:
                    events.remove(stamp)
                except ValueError:
                    pass  # already expired

    def check(self, key: str, message: str) -> None:
        """Raise 429 with Retry-After when `key` is over the limit."""
        wait = self.blocked_for(key)
        if wait:
            raise HTTPException(429, message, headers={"Retry-After": str(int(wait) + 1)})

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


def client_key(request) -> str:
    """The rate-limit key for a request's client: its IPv4 address, or its IPv6 /64 network
    (one subscriber usually holds a whole /64, so per-address limits would not hold them)."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return f"address:{host}"
    if address.version == 6:
        if address.ipv4_mapped is not None:
            return f"address:{address.ipv4_mapped}"
        return f"network:{ipaddress.ip_network(f'{host}/64', strict=False)}"
    return f"address:{address}"


# Failed logins per account and per client address.
FAILED_LOGINS = RateLimit(limit=10, seconds=15 * 60)
# Comments on corrected copies per user.
COMMENTS = RateLimit(limit=10, seconds=60)
# Uploads per user per day (each keeps up to 10 MB on disk and runs the reader).
UPLOADS = RateLimit(limit=200, seconds=24 * 60 * 60)
# Sketch searches per client address (public; each runs the classifier on one small image).
SKETCHES = RateLimit(limit=60, seconds=60)
# Invite requests per client address (public; each may notify the admins).
INVITE_REQUESTS_HOUR = RateLimit(limit=3, seconds=60 * 60)
INVITE_REQUESTS_DAY = RateLimit(limit=10, seconds=24 * 60 * 60)
# Invite link checks per client address (public; slows down guessing).
INVITE_CHECKS = RateLimit(limit=10, seconds=60)
# Registrations per client address (public; each hashes a password, ~0.8 s of CPU).
REGISTRATIONS = RateLimit(limit=5, seconds=60 * 60)
