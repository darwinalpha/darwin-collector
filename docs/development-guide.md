# darwin-collector development guide

[English](development-guide.md) · [简体中文](development-guide.cn.md)

Version: 0.2.0 · Python >= 3.10

---

## 1. Scope

`darwin-collector` performs **collection only**: register an adapter, initialize / log in, call the SDK, apply policies, and return a `CollectResult`. It never reads config, writes files, cleans data, or routes across sources.

The only hard dependency is `pandas`. Data-source SDKs are optional extras and are imported lazily inside the adapter methods that need them.

---

## 2. The execution chain of one collection

```text
AdapterManager.collect(request)
  -> resolve_backend(source)          # always direct for now; worker branch reserved
  -> get_adapter(source)              # registry lookup; instance is cached
  -> Executor.execute(adapter, request)
      -> adapter.configure(policies)
      -> adapter.ensure_ready(credentials)
      -> select Paginator by pagination_mode
      -> call_once = retry(RateLimit(adapter.collect_once))
      -> paginate(...) or single call
      -> CollectResult
```

`request.fake=True` short-circuits `call_once`: no SDK call is made and an empty DataFrame is returned. `ensure_ready()` still runs, so a fake request also exercises initialization.

---

## 3. Writing an adapter (in your project)

This library ships the contract, not the adapters. Put the adapter in the project
that owns the vendor relationship:

1. Create `my_project/adapters/<source>.py` (your package, not this one);
2. Subclass `BaseAdapter` and implement `get_source_name()` and `collect_once(method, **kwargs)`;
3. In `ensure_ready(credentials)`, initialize the SDK with the **passed-in** credentials. Never read environment variables or config files;
4. Declare `pagination_mode`:
   - `NONE`: a single call;
   - `FRAMEWORK`: `collect_once()` returns one page; the Paginator loops;
   - `ADAPTER`: the SDK returns the complete result and the framework does not paginate.
   If the source needs an API key, declare `key_fields = ("token",)` in priority order.
5. Map SDK exceptions to `AdapterAuthError`, `AdapterRateLimitError`, `AdapterNetworkError` or `AdapterDataError`;
6. Add behavior-lock tests (fake mode) next to your adapter;
7. Register the class at startup: `manager.register("source", SourceAdapter)`.

`collect_once()` must return a DataFrame. `_to_dataframe()` accepts a DataFrame, a list of records or `None`, but an explicit DataFrame is preferred.

### 3.1 Where an adapter belongs (the boundary)

This library ships **generic capabilities** only: the executor, retry, rate limiting,
pagination, key rotation, and the `BaseAdapter` contract. The first-party adapters that
used to live under `adapters/` moved to the reference consumer (darwin-fetcher) in
0.2.0 -- this package now contains no vendor knowledge at all.

There is one test: **whom does this knowledge hold for?**

| Knowledge | Belongs to |
| --- | --- |
| Endpoint route table, business code -> exception mapping, response envelope, auth header, base_url / timeout defaults | **The consumer** (only that one source uses it) |
| A new pagination strategy, generic retry/backoff rules, key pool and rotation, chunk splitting | **This library** (true for any source) |

So a consumer adding its own source does not fork this library or send a PR:

```python
from darwin_collector.adapters import BaseAdapter
from my_project.adapters.vendor import VendorAdapter

manager = AdapterManager()
manager.register("vendor", VendorAdapter)   # out-of-tree subclass, same treatment
```

`BaseAdapter`'s protected helpers (`_run_with_keys` / `_cached_client` / `_to_dataframe` /
`_init_key_pool`) are part of the public contract, so an out-of-tree subclass still gets
key rotation -- it is not a second-class citizen.

**Anti-pattern** (fixed in this round): putting one source's base_url constants in
`defaults.py` and its REST routes plus error-code table in `adapters/<source>/`. That is
not a generic capability, and it makes this library follow that vendor's release cadence.

---

## 4. Policy injection

The caller passes `Policies(retry=..., rate_limit=..., paginator=..., pagination_mode=..., key_rotation=...)` in `CollectRequest`. Unset fields use the constants in `defaults.py`. The library reads no global configuration.

- `RetryPolicy`: retries only rate-limit / network errors. An authentication error calls `reauth()` once, then raises `AdapterAuthError` if it still fails.
- `RateLimitPolicy`: `before_call()` spaces out SDK calls; `on_rate_limit()` controls cooldown. The current Executor uses `before_call`, while retry waiting provides the effective cooldown.
- `KeyRotationPolicy`: controls multi-key rotation — `cooldown_seconds` / `auth_cooldown_seconds` set the cooldown for rate-limit and auth failures, `max_rotations` bounds rotations per call, and `rotate_on_auth` / `rotate_on_rate_limit` decide which errors trigger rotation.
- `Paginator`: in `framework` mode, trigger keys in `options` select a strategy, checked in this order:
  - `max_lines`: reverse-date pagination;
  - `chunk_months`: calendar-month chunks replacing `since_ts_millis` / `until_ts_millis`;
  - `chunk_ms`: day-sized millisecond chunks replacing `start_time` / `end_time`;
  - `paginate`: forward page-number pagination replacing `page`;
  - `chunk_days`: day-sized chunks replacing `start_date` / `end_date`.

  Every chunk strategy is bounded by `max_iterations` / `max_pages` and stops after `max_empty_chunks` consecutive empty results. The paginator itself never sleeps: spacing is the `RateLimitPolicy`'s job, so chunk helpers receive `interval_ms=0` to avoid double waiting.

---

## 5. Multiple API keys and rotation

Rotation is a library capability, never implemented per adapter. A keyed adapter only needs to:

1. Declare `key_fields` (credential fields holding its keys, in priority order);
2. Call `self._init_key_pool(credentials)` in `ensure_ready()`; raise `AdapterAuthError` when the pool is empty, otherwise warm the first client with `self._warm_client(factory)`;
3. Write the single SDK call as a `def invoke(key): ...` closure, fetch the client for that key with `self._cached_client(key, factory)`, and return `self._run_with_keys(invoke)`;
4. Clear cached clients and cooldowns with `self._reset_key_state()` in `reauth()` / `close()`.

Library behavior:

- Comma-separated credential values (strings or list elements) are split into keys;
- Rate-limit and auth failures rotate to the next key; the failed key cools down and becomes eligible again automatically;
- With a single key there is no internal rotation, preserving the legacy behavior delegated to the framework retry layer;
- Rotation state lives on the adapter instance, so a resident worker keeps cooldowns across `collect()` calls with no shared storage;
- Customize via `Policies(key_rotation=...)`; `Executor.execute()` calls `adapter.configure(policies)` before `ensure_ready()`.

### Parallel lanes

`AdapterManager.collect_parallel(requests, max_workers=None)` is a thin fan-out for callers that split one download into single-key sub-requests. It calls `BaseAdapter.resolve_key(credentials)` to require exactly one key per request, then runs `collect(request, key=key)` in a thread pool. Instances are cached by `(source, key)`, so each lane keeps its own client and cooldown state; `close()` releases all of them. Results follow input order and the first error propagates after started lanes finish.

Serial rotation stays the default `collect()` path. Because a parallel request must contain exactly one key, `_run_with_keys()` cannot rotate inside a lane; the two modes are mutually exclusive by construction. The caller owns date-range splitting and result merging — the collector never parses date parameters or changes pagination.

---

## 6. Sessions and worker

Adapter instances are cached by `AdapterManager` and reusable across `collect()` calls. The host calls `close()` at shutdown. `resolve_backend(source)` is the only backend selection point; it currently always returns `direct`, so switching to a worker later requires no changes in callers or adapters.

Stateful sources follow this contract so a reused worker does not log in for every request:

- `ensure_ready()`: idempotent initialization -- a source that needs a login round trip does it here;
- `close()`: logout / release connections at host shutdown;
- `reauth()`: rebuild the session after an auth error (log in again, or rebuild the SDK reference / client). Keyed adapters also clear cached clients and cooldowns.

---

## 7. Prohibited dependencies

- Do not import `darwin_config`, `darwin_logger`, writer, cleaner or loader code;
- Do not read `adapter.json`, `adapter_clean.json` or `mapping.json`;
- Do not add vendor knowledge (endpoint routes, business error codes, base URLs) to this package;
- Do not implement deduplication, persistence or cross-source failover inside the library.
