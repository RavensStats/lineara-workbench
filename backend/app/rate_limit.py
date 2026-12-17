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
from collections import OrderedDict, deque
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

    def forget(self, key: str, stamp: float | None = None) -> None:
        """Take back one attempt counted by `hit` (e.g. a login that succeeded): the one with
        `stamp` if given (exact even when parallel attempts interleave), else the latest."""
        with self._lock:
            events = self._events.get(key)
            if not events:
                return
            if stamp is None:
                events.pop()
                return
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


class Backoff:
    """Failures per key in a sliding window. The first `free` cost nothing; after that each
    attempt must wait `base * 2**(failures - free)` seconds (at most `cap`) after the last one.

    Unlike a hard lock, the owner of the key is never shut out for long, and a guesser gets
    only a few tries an hour."""

    def __init__(self, free: int, seconds: float, base: float, cap: float) -> None:
        self.free, self.seconds, self.base, self.cap = free, seconds, base, cap
        self._failures = RateLimit(limit=10**9, seconds=seconds)

    def wait(self, key: str) -> float:
        now = time.monotonic()
        with self._failures._lock:
            events = self._failures._recent(key, now)
            if len(events) < self.free:
                return 0.0
            delay = min(self.base * 2 ** (len(events) - self.free), self.cap)
            return max(events[-1] + delay - now, 0.0)

    def check(self, key: str, message: str) -> None:
        wait = self.wait(key)
        if wait:
            raise HTTPException(429, message, headers={"Retry-After": str(int(wait) + 1)})

    def record(self, key: str) -> None:
        self._failures.record(key)

    def clear(self, key: str) -> None:
        with self._failures._lock:
            self._failures._events.pop(key, None)

    def reset(self) -> None:
        self._failures.reset()


class KnownClients:
    """(account, client) pairs that logged in successfully lately: they skip the per-account
    backoff, so someone guessing an account's password cannot keep its owner out."""

    def __init__(self, seconds: float, size: int = 100_000) -> None:
        self.seconds, self.size = seconds, size
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = Lock()

    def add(self, key: str) -> None:
        with self._lock:
            self._seen[key] = time.monotonic()
            self._seen.move_to_end(key)
            while len(self._seen) > self.size:
                self._seen.popitem(last=False)

    def __contains__(self, key: str) -> bool:
        with self._lock:
            seen = self._seen.get(key)
            return seen is not None and time.monotonic() - seen < self.seconds

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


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


# Login attempts (failed ones; a success is forgotten) per client address or IPv6 /64, and per
# account and client. Every account also has a backoff across all clients after 10 failures in
# 15 minutes, which clients that logged in to it lately skip.
FAILED_LOGINS = RateLimit(limit=30, seconds=15 * 60)
FAILED_LOGIN_PAIRS = RateLimit(limit=10, seconds=15 * 60)
ACCOUNT_BACKOFF = Backoff(free=10, seconds=15 * 60, base=2, cap=5 * 60)
KNOWN_CLIENTS = KnownClients(seconds=30 * 24 * 60 * 60)
# Password changes and resets per client address (each hashes a password).
PASSWORD_CHANGES = RateLimit(limit=10, seconds=60 * 60)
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

# Community writes per user (moderation): discussions started, discussion comments and glyph
# annotations, each short-term and per day.
DISCUSSIONS = RateLimit(limit=5, seconds=60 * 60)
COMMUNITY_COMMENTS = RateLimit(limit=10, seconds=60)
COMMUNITY_COMMENTS_DAILY = RateLimit(limit=200, seconds=24 * 60 * 60)
ANNOTATIONS = RateLimit(limit=10, seconds=60)
ANNOTATIONS_DAILY = RateLimit(limit=200, seconds=24 * 60 * 60)
# Mention notifications one user may send per hour: further mentions are saved but notify no one.
MENTION_FANOUT = RateLimit(limit=50, seconds=60 * 60)
# Account deletions tried per user (each checks a password).
ACCOUNT_DELETIONS = RateLimit(limit=5, seconds=15 * 60)


def check_all(limits: tuple[RateLimit, ...], key: str, message: str) -> None:
    for limit in limits:
        limit.check(key, message)


def record_all(limits: tuple[RateLimit, ...], key: str) -> None:
    for limit in limits:
        limit.record(key)


def take(limit: RateLimit, key: str, wanted: int) -> int:
    """Record up to `wanted` events for `key` within the limit; how many were allowed."""
    allowed = 0
    for _ in range(wanted):
        if limit.blocked_for(key):
            break
        limit.record(key)
        allowed += 1
    return allowed
