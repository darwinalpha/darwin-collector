"""Built-in defaults.

These are code constants, not values read from any configuration file.
Callers may override them by passing a ``Policies`` object.

Only *generic* defaults live here. A vendor's base URL, timeout or retry knob
is not generic: it belongs to the consumer that knows that vendor (see
``darwin_collector.adapters``).
"""

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_RETRY_BASE_DELAY_MS = 500
DEFAULT_RETRY_BACKOFF = 2.0
DEFAULT_REAUTH_ONCE = True

DEFAULT_INTERVAL_MS = 500
DEFAULT_COOLDOWN_MS = 5_000

DEFAULT_MAX_ITERATIONS = 100
DEFAULT_MAX_PAGES = 100
DEFAULT_PAGE_SIZE = 500
DEFAULT_DATE_FIELD = "trade_date"
DEFAULT_MAX_EMPTY_CHUNKS = 3

# Key rotation (code constants, overridable via KeyRotationPolicy).
DEFAULT_KEY_COOLDOWN_SECONDS = 30.0
DEFAULT_KEY_AUTH_COOLDOWN_SECONDS = 300.0
DEFAULT_KEY_MAX_ROTATIONS = 3
DEFAULT_MAX_PARALLEL_LANES = 8

__all__ = [
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_RETRY_BASE_DELAY_MS",
    "DEFAULT_RETRY_BACKOFF",
    "DEFAULT_REAUTH_ONCE",
    "DEFAULT_INTERVAL_MS",
    "DEFAULT_COOLDOWN_MS",
    "DEFAULT_MAX_ITERATIONS",
    "DEFAULT_MAX_PAGES",
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_DATE_FIELD",
    "DEFAULT_MAX_EMPTY_CHUNKS",
    "DEFAULT_KEY_COOLDOWN_SECONDS",
    "DEFAULT_KEY_AUTH_COOLDOWN_SECONDS",
    "DEFAULT_KEY_MAX_ROTATIONS",
    "DEFAULT_MAX_PARALLEL_LANES",
]
