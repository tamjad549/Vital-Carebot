"""Security helpers: strict HS256 JWT, rate limiting with eviction/Redis, CSRF, hashing, and origin checks."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException, Request

logger = logging.getLogger("vital_carebot.security")


class JWTValidationError(ValueError):
    """Raised when a JWT fails structure, algorithm, signature, or claims checks."""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode("ascii"))


def jwt_encode(claims: dict[str, Any], secret: str) -> str:
    """Encode an HS256 JWT using Python's standard library (no algorithm confusion surface)."""
    header = {"alg": "HS256", "typ": "JWT"}
    normalized: dict[str, Any] = {}
    for key, value in claims.items():
        if isinstance(value, datetime):
            normalized[key] = int(value.astimezone(timezone.utc).timestamp()) if value.tzinfo else int(value.timestamp())
        else:
            normalized[key] = value
    head_seg = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    body_seg = _b64url_encode(json.dumps(normalized, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{head_seg}.{body_seg}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{head_seg}.{body_seg}.{_b64url_encode(signature)}"


def jwt_decode(token: str, secret: str) -> dict[str, Any]:
    """Decode and strictly verify an HS256 JWT (rejects 'none', other algs, bad sig, or expired tokens)."""
    if not token or not isinstance(token, str):
        raise JWTValidationError("Missing token")
    parts = token.split(".")
    if len(parts) != 3:
        raise JWTValidationError("Malformed token")
    head_seg, body_seg, sig_seg = parts
    try:
        header = json.loads(_b64url_decode(head_seg).decode("utf-8"))
        payload = json.loads(_b64url_decode(body_seg).decode("utf-8"))
        provided_sig = _b64url_decode(sig_seg)
    except Exception as exc:
        raise JWTValidationError("Invalid token encoding") from exc
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise JWTValidationError("Unsupported JWT algorithm")
    typ = header.get("typ")
    if typ is not None and typ != "JWT":
        raise JWTValidationError("Invalid token type")
    if not isinstance(payload, dict):
        raise JWTValidationError("Invalid token payload")
    signing_input = f"{head_seg}.{body_seg}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise JWTValidationError("Invalid token signature")
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        raise JWTValidationError("Missing expiration")
    if exp <= time.time():
        raise JWTValidationError("Token expired")
    if "sub" not in payload:
        raise JWTValidationError("Missing subject")
    return payload


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def verify_csrf_token(cookie_token: str | None, header_token: str | None) -> bool:
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)


def normalize_doctor_key(name: str) -> str:
    """Case-insensitive whitespace-normalized key for doctor slot & availability matching."""
    return " ".join(name.strip().lower().split())


def sanitize_csv_cell(value: object) -> str:
    """Prevent spreadsheet formula injection in exported CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _ip_matches_trusted(candidate: str, trusted_entries: list[str]) -> bool:
    if not candidate or not trusted_entries:
        return False
    try:
        ip_obj = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    for entry in trusted_entries:
        try:
            if "/" in entry:
                if ip_obj in ipaddress.ip_network(entry, strict=False):
                    return True
            elif ip_obj == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def client_ip(request: Request, trusted_proxies: list[str] | None = None) -> str:
    """Return real client IP; trust X-Forwarded-For only from explicitly configured proxy IPs/CIDRs."""
    peer = request.client.host if request.client else "unknown"
    if not trusted_proxies or not _ip_matches_trusted(peer, trusted_proxies):
        return peer[:64]
    forwarded = request.headers.get("X-Forwarded-For", "")
    if not forwarded:
        return peer[:64]
    hops = [part.strip() for part in forwarded.split(",") if part.strip()]
    for hop in reversed(hops):
        if not _ip_matches_trusted(hop, trusted_proxies):
            return hop[:64]
    return hops[0][:64] if hops else peer[:64]


def _extract_origin_from_referer(referer: str | None) -> str | None:
    if not referer:
        return None
    parsed = urlparse(referer)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def validate_origin(request: Request, allowed_origins: list[str], *, require_header: bool = False) -> bool:
    """Validate Origin (or Referer origin fallback) against the exact allowlist."""
    allowed = {item.strip().rstrip("/") for item in allowed_origins if item.strip()}
    origin = request.headers.get("Origin")
    if origin:
        return origin.strip().rstrip("/") in allowed
    referer_origin = _extract_origin_from_referer(request.headers.get("Referer"))
    if referer_origin:
        return referer_origin in allowed
    return not require_header


class RateLimiter:
    """Thread-safe sliding-window rate limiter with stale-key eviction and optional Redis backend.

    When REDIS_URL is configured and the `redis` package is installed, enforces shared limits
    across workers via Redis sorted sets. Otherwise falls back to a bounded in-memory limiter.
    """

    def __init__(self, max_keys: int = 10000) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._max_keys = max(100, max_keys)
        self._last_cleanup = time.monotonic()
        self._redis_client: Any = None
        self._redis_url_loaded = ""

    def _get_redis(self, redis_url: str) -> Any:
        if not redis_url:
            return None
        if self._redis_url_loaded == redis_url and self._redis_client is not None:
            return self._redis_client
        try:
            import redis  # type: ignore[import-not-found]
            client = redis.Redis.from_url(redis_url, socket_timeout=1.5, socket_connect_timeout=1.5)
            client.ping()
            self._redis_client = client
            self._redis_url_loaded = redis_url
            return client
        except Exception:
            logger.warning("Redis rate limiter unavailable; falling back to in-memory limiter")
            self._redis_client = None
            self._redis_url_loaded = ""
            return None

    def _evict_stale(self, now: float, window_seconds: int) -> None:
        cutoff = now - window_seconds
        stale_keys = [k for k, bucket in self._events.items() if not bucket or bucket[-1] <= cutoff]
        for key in stale_keys:
            self._events.pop(key, None)
        while len(self._events) >= self._max_keys:
            # Drop the oldest-seen key to guarantee bounded memory under key-flood attacks.
            oldest_key = min(self._events, key=lambda k: self._events[k][-1] if self._events[k] else 0.0)
            self._events.pop(oldest_key, None)
        self._last_cleanup = now

    def check(self, key: str, limit: int, window_seconds: int = 60, *, redis_url: str = "", max_keys: int | None = None) -> None:
        if limit <= 0:
            return
        if redis_url:
            client = self._get_redis(redis_url)
            if client is not None:
                try:
                    self._check_redis(client, key, limit, window_seconds)
                    return
                except HTTPException:
                    raise
                except Exception:
                    logger.warning("Redis rate limit check failed; falling back to in-memory limiter")
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if max_keys is not None and max_keys >= 100:
                self._max_keys = max_keys
            if (now - self._last_cleanup) >= max(30, window_seconds) or (key not in self._events and len(self._events) >= self._max_keys):
                self._evict_stale(now, window_seconds)
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - bucket[0])))
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests. Please try again shortly.",
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)

    @staticmethod
    def _check_redis(client: Any, key: str, limit: int, window_seconds: int) -> None:
        now = time.time()
        cutoff = now - window_seconds
        namespaced = f"vc:rl:{key}"
        member = f"{now}:{secrets.token_hex(4)}"
        pipe = client.pipeline()
        pipe.zremrangebyscore(namespaced, 0, cutoff)
        pipe.zcard(namespaced)
        _, count = pipe.execute()
        if int(count) >= limit:
            oldest = client.zrange(namespaced, 0, 0, withscores=True)
            retry_after = max(1, math.ceil(window_seconds - (now - float(oldest[0][1])))) if oldest else window_seconds
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )
        pipe = client.pipeline()
        pipe.zadd(namespaced, {member: now})
        pipe.expire(namespaced, window_seconds + 5)
        pipe.execute()

    def tracked_key_count(self) -> int:
        with self._lock:
            return len(self._events)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self._last_cleanup = time.monotonic()


rate_limiter = RateLimiter()
