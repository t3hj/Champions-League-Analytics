"""Shared HTTP GET with retries for the data-source clients.

Every source (ESPN, FotMob, FPL, API-Football) is an unofficial
or free-tier API that occasionally rate-limits or drops a
request. Retrying a transient failure with backoff is what
keeps one blip from failing a whole scheduled refresh, while a
permanent refusal (401, 403, 404) should fail fast instead of
being retried into the same wall.
"""

import random
from time import sleep

import requests

# Statuses worth retrying: rate limiting and server errors.
_RETRYABLE_STATUSES = {408, 425, 429, 500, 502, 503, 504}
_MAX_BACKOFF_SECONDS = 30


def _retry_after_seconds(response):
    headers = getattr(response, "headers", None) or {}
    try:
        value = headers.get("Retry-After")
    except AttributeError:
        return None
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        # Retry-After may be an HTTP date instead of seconds.
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime
        try:
            when = parsedate_to_datetime(str(value))
        except (TypeError, ValueError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    if seconds != seconds or seconds in (float("inf"), float("-inf")):
        # Infinity clamped to a 30s wait the server never
        # asked for; fall back to the normal backoff.
        return None
    # A negative Retry-After crashed sleep() outright.
    return max(0.0, min(seconds, _MAX_BACKOFF_SECONDS))


def _backoff_seconds(attempt, response=None):
    retry_after = _retry_after_seconds(response) if response else None
    if retry_after is not None:
        return retry_after
    # 1s, 2s, 4s, ... capped, plus a little jitter so parallel
    # workers do not all retry in the same instant.
    return min(2 ** attempt, _MAX_BACKOFF_SECONDS) + random.uniform(0, 0.5)


def _status_code(response):
    """An HTTP status as an int, or None. A float or string
    spelling (429.0, "500") is the same refusal; read as no
    status at all, its error body parsed as a successful
    payload and the refresh ingested the refusal."""
    status = getattr(response, "status_code", None)
    if isinstance(status, bool):
        return None
    if isinstance(status, float):
        return int(status) if status.is_integer() else None
    if isinstance(status, str) and status.strip().isdecimal():
        return int(status.strip())
    return status if isinstance(status, int) else None


def fetch_json(session, url, params=None, timeout=20, retries=3):
    """GET url and return the parsed JSON body.

    Retries transient failures (connection errors, timeouts,
    429/5xx, unparseable bodies) with exponential backoff,
    honouring Retry-After. Other HTTP errors raise immediately.
    The last error is re-raised when retries run out, so callers
    wrap it in their own error type.
    """
    # Bounded: retries=10**9 would hammer a free-tier source
    # effectively forever, and True/fractional counts are
    # corrupt, not a retry policy.
    if isinstance(retries, bool) or not isinstance(retries, int):
        retries = 0
    retries = max(0, min(retries, 10))
    if (isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout != timeout or timeout in (float("inf"),)
            or timeout <= 0):
        timeout = 20
    last_error = None
    for attempt in range(retries + 1):
        response = None
        try:
            if params is None:
                response = session.get(url, timeout=timeout)
            else:
                response = session.get(url, params=params, timeout=timeout)
            status = _status_code(response)
            if status is not None and status >= 400:
                if status not in _RETRYABLE_STATUSES:
                    response.raise_for_status()
                raise requests.HTTPError(
                    f"{status} for {url}", response=response
                )
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            # A permanent refusal raised by get() itself
            # carries its response on the exception, not in
            # the local: reading only the local retried a 403
            # into the same wall three more times.
            status = _status_code(response)
            if status is None:
                status = _status_code(
                    getattr(exc, "response", None))
                if status is not None:
                    response = exc.response
            if (
                status is not None
                and 400 <= status < 500
                and status not in _RETRYABLE_STATUSES
            ):
                raise
            if attempt >= retries:
                break
            sleep(_backoff_seconds(attempt, response))
    raise last_error
