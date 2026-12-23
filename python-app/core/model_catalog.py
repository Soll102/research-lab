"""Persistent OpenRouter free-model discovery and Labs role preferences."""
from __future__ import annotations

import math
import os
import threading
import time
from uuid import uuid4
from contextlib import contextmanager
from dataclasses import asdict

from . import budget, config, credentials, model_health, storage

CATALOG_KEY = "openrouter_free_catalog"
ROLE_KEY = "labs_role_models"
POOL_KEY = "openrouter_routing_pool_v1"
PRICE_POLICY = 3
VERIFICATION_CATALOG_MAX_AGE = 48 * 3600
DEFAULT_SCAN_HOURS = 6
_SYNC_LOCK = threading.RLock()
_SCAN_LOCK = threading.Lock()


class CatalogBusy(RuntimeError):
    pass


class PoolVerificationError(RuntimeError):
    """Stable categories plus fixed UI-safe text; never upstream diagnostics."""
    MESSAGES = {
        **model_health.PROBE_MESSAGES,
        "missing_key": "Save a valid OpenRouter API key in Settings before testing.",
        "credential_store": "Could not read the saved OpenRouter key. Re-enter it in Settings.",
        "invalid_model": "Select an exact eligible model in My pool.",
        "stale_catalog": "The free-model catalog is outdated for this model. Scan the catalog and try again.",
        "pool_changed": "Add and enable the selected model in My pool before testing again.",
        "context_changed": "The OpenRouter account or saved key changed during the test. Start a new test.",
        "cancelled": "The compatibility test was stopped.",
        "busy": "Another scan or compatibility test is still running.",
    }

    def __init__(self, category):
        self.category = category if category in self.MESSAGES else "internal"
        super().__init__(self.MESSAGES[self.category])


@contextmanager
def _scan_slot():
    if not _SCAN_LOCK.acquire(blocking=False):
        raise CatalogBusy("An OpenRouter model scan is already in progress.")
    try:
        yield
    finally:
        _SCAN_LOCK.release()


def scan_hours() -> int:
    value = storage.get_setting("models_scan_hours", DEFAULT_SCAN_HOURS)
    return value if type(value) is int and value in (1, 6, 12, 24) else DEFAULT_SCAN_HOURS


def automatic_scan_due(now: float | None = None) -> bool:
    if (os.environ.get("NEWSREPORTS_NO_AUTO_MODEL_REFRESH")
            or storage.get_api_provider() != "openrouter"
            or not storage.get_setting("models_auto_refresh", True)):
        return False
    now = time.time() if now is None else now
    record = storage.get_setting(CATALOG_KEY, {})
    try:
        checked = float(record.get("checked_at", 0)) if isinstance(record, dict) else 0
        attempted = float(storage.get_setting("models_scan_attempted_at", 0))
    except (ValueError, TypeError):
        checked = attempted = 0
    partial = (isinstance(record, dict) and record.get("status") in {"partial", "cancelled"})
    # Partial coverage retries after the backoff, not a full scheduled interval.
    return now - attempted >= 300 and (partial or now - checked >= scan_hours() * 3600)


def assignments() -> dict[str, str]:
    saved = storage.get_setting(ROLE_KEY, {})
    if not isinstance(saved, dict):
        return {}
    catalog = _current_usable()
    return {role: model for role, model in saved.items()
            if role in budget.ROLE_MODELS and isinstance(model, str)
            and model in catalog and catalog[model].chat_eligible}


def set_assignment(role: str, model: str = "") -> None:
    if role not in budget.ROLE_MODELS:
        raise ValueError("Unknown Labs role.")
    with _SYNC_LOCK:
        if model:
            from .model_policy import require_free_model
            require_free_model(model)
        saved = storage.get_setting(ROLE_KEY, {})
        selected = dict(saved) if isinstance(saved, dict) else {}
        if model:
            selected[role] = model
        else:
            selected.pop(role, None)
        storage.set_setting(ROLE_KEY, selected)


def role_plan() -> dict[str, list[str]]:
    """Snapshot a run's defaults and promote the user's selected model per role."""
    with _SYNC_LOCK:
        catalog = _current_usable()
        plan = {role: [mid for mid in models if mid in catalog and catalog[mid].chat_eligible]
                for role, models in budget.ROLE_MODELS.items()}
        all_models = [mid for mid, info in catalog.items() if info.chat_eligible]
        for role, models in plan.items():
            if not models:
                plan[role] = list(all_models)
        for role, model in assignments().items():
            plan[role] = [model, *(mid for mid in plan[role] if mid != model)]
        return {role: models for role, models in plan.items() if models}


def _selection_settings(catalog: dict[str, budget.ModelInfo], known=None) -> dict:
    """Keep unavailable choices as preferences, not as runnable entries."""
    known = catalog if known is None else known
    saved = storage.get_setting(ROLE_KEY, {})
    values = {ROLE_KEY: {role: mid for role, mid in saved.items()
                        if role in budget.ROLE_MODELS and isinstance(mid, str) and mid in known
                        and known[mid].chat_eligible and not budget.model_is_blocked(mid)}
              if isinstance(saved, dict) else {}}
    selected = storage.get_setting("openrouter_model", "") or storage.get_model()
    if storage.get_api_provider() == "openrouter" and (
            selected not in known or not known[selected].chat_eligible
            or budget.model_is_blocked(selected)):
        preferred = (config.DEFAULT_MODEL if config.DEFAULT_MODEL in catalog
                     and catalog[config.DEFAULT_MODEL].chat_eligible else
                     next((mid for mid, info in catalog.items() if info.chat_eligible), ""))
        if preferred:
            values["openrouter_model"] = preferred
    return values


def sync_catalog(fetcher=None, *, now: float | None = None, prober=None,
                 should_stop=None, automatic=False) -> dict:
    # Legacy callers supplying explicit test transports retain the reference
    # sync semantics until the managed pool has been initialized. Production
    # sync never probes every catalog listing or adds newly published models.
    if (fetcher is None and prober is None) or storage.get_setting(POOL_KEY, None) is not None:
        return scan_available_models(fetcher, now=now, should_stop=should_stop, automatic=automatic)
    with _scan_slot():
        if storage.get_api_provider() != "openrouter":
            raise ValueError("Model discovery is available for OpenRouter only.")
        scope = storage.openrouter_quota_scope()
        checked = time.time() if now is None else now
        deadline = time.monotonic() + (25 if automatic else 60)
        max_probes = 3 if automatic else 6

        def interrupted():
            return ((should_stop is not None and should_stop())
                    or storage.openrouter_quota_scope() != scope)

        def ensure_scope():
            if storage.openrouter_quota_scope() != scope:
                raise budget.OpenRouterOperationStopped("OpenRouter credential changed during model scan.")

        if interrupted():
            raise budget.OpenRouterOperationStopped("OpenRouter model scan stopped.")
        storage.set_setting("models_scan_attempted_at", checked)
        try:
            found = budget.discover_free_models(fetcher, include_existing=True,
                                                deadline=min(deadline, time.monotonic() + 15),
                                                should_stop=interrupted)
            if interrupted():
                raise budget.OpenRouterOperationStopped("OpenRouter model scan stopped.")
            found = {mid: info for mid, info in found.items() if info.chat_eligible}
            if not found:
                raise ValueError("OpenRouter returned no usable free catalog; the previous list was kept.")
            tested, skipped, pending = [], [], []
            failures = {}
            known_results = model_health.records()
            candidates = [mid for mid, info in found.items() if not model_health.can_skip(info)]

            def age(mid):
                value = known_results.get(mid, {}).get("tested_at", -1)
                return value if type(value) in (int, float) else -1

            # Untested first, then oldest, so capped automatic scans still make progress.
            candidates.sort(key=age)
            for mid in candidates:
                if interrupted() or time.monotonic() >= deadline or len(tested) >= max_probes:
                    pending.append(mid)
                    continue
                info = found[mid]
                revision = model_health.failure_revision(mid)
                key = storage.get_openrouter_api_key()
                if interrupted():
                    pending.append(mid)
                    continue
                try:
                    result = (prober(info, key) if prober is not None else
                              model_health.probe_model(info, key, scan_deadline=deadline,
                                                       should_stop=interrupted, scope=scope))
                except budget.OpenRouterOperationStopped:
                    pending.append(mid)
                    continue
                ensure_scope()
                if interrupted():
                    pending.append(mid)
                    continue
                tested.append(mid)
                if model_health.provider_code(result) in model_health.ACCOUNT_BLOCKERS:
                    raise ValueError("The model scan was blocked by account authentication or credit limits; check Settings.")
                health = model_health.record_probe(info, result, started_revision=revision, now=checked)
                if health["status"] != "passed":
                    failures[mid] = health["status"]

            for mid, info in found.items():
                if mid not in candidates and model_health.can_skip(info):
                    if not interrupted():
                        model_health.record_skip(info, now=checked)
                    skipped.append(mid)
            ensure_scope()
        except Exception as exc:
            # A scan must not store transport diagnostics that may contain proxy credentials.
            message = str(exc)[:500] if not isinstance(exc, OSError) else "OpenRouter model catalog metadata could not be read."
            if storage.openrouter_quota_scope() == scope:
                storage.set_setting("models_scan_error", message)
            raise

        with _SYNC_LOCK:
            ensure_scope()
            # A runtime request can fail while another model is being probed.
            accepted = {mid: info for mid, info in found.items() if model_health.can_skip(info)}
            failures.update({mid: failures.get(mid, "needs_retest")
                             for mid in tested + skipped if mid not in accepted})
            unavailable = [mid for mid, status in failures.items() if status in model_health.TEMPORARY]
            failed = list(failures)  # compatibility: all unsuccessful completed probes
            pending = [mid for mid in pending if mid not in accepted]
            cancelled = should_stop is not None and should_stop()
            partial = bool(unavailable or pending or cancelled)
            status = "cancelled" if cancelled else "partial" if partial else "complete"
            prior = storage.get_setting(CATALOG_KEY, {})
            last_complete = prior.get("checked_at", 0) if isinstance(prior, dict) else 0
            # Distinguish real listing removals from temporarily excluded picker entries.
            rows = prior.get("known_models", prior.get("models")) if isinstance(prior, dict) else None
            try:
                previous_known = set(_stored_models(rows)) if isinstance(rows, list) else set(budget.FREE_MODELS)
            except (ValueError, TypeError, AttributeError, KeyError):
                previous_known = set(budget.FREE_MODELS)
            changes = budget.reconcile_free_models(accepted)
            no_longer_usable = changes["removed"]
            changes["removed"] = sorted(previous_known - set(found))
            snapshot = {**changes, "count": len(accepted), "known_count": len(found),
                        "no_longer_usable": no_longer_usable, "tested": tested, "skipped": skipped,
                        "failed": failed, "unavailable": unavailable, "pending": pending,
                        "status": status, "checked_at": last_complete if partial else checked}
            record = {**snapshot, "schema": 1, "probe_policy": 2, "metadata_checked_at": checked,
                      "models": [asdict(info) for info in accepted.values()],
                      "known_models": [asdict(info) for info in found.values()]}
            storage.set_settings({CATALOG_KEY: record,
                                  **_selection_settings(accepted, found), "models_scan_error": ""})
            return snapshot


def available_role_plan(saved: dict[str, list[str]]) -> dict[str, list[str]]:
    """Prune retired models from a checkpoint while preserving its remaining order."""
    catalog = _current_usable()
    plan = {}
    for role, models in saved.items():
        valid = [mid for mid in models if mid in catalog and catalog[mid].chat_eligible]
        if not valid:
            valid = [mid for mid in budget.ROLE_MODELS.get(role, [])
                     if mid in catalog and catalog[mid].chat_eligible]
        if valid:
            plan[role] = valid
    return plan


def _stored_models(rows: list) -> dict[str, budget.ModelInfo]:
    found = {}
    for item in rows:
        row = dict(item)
        if isinstance(row.get("id"), str) and budget.model_is_blocked(row["id"]):
            continue
        row["reasoning_efforts"] = tuple(row.get("reasoning_efforts", ()))
        info = budget.ModelInfo(**row)
        if (not isinstance(info.id, str) or info.id != info.id.strip() or not info.id.endswith(":free")
                or not isinstance(info.name, str) or type(info.context) is not int or info.context <= 0
                or type(info.max_out) is not int or info.max_out <= 0 or type(info.vision) is not bool
                or type(info.chat_eligible) is not bool or type(info.reasoning_required) is not bool
                or not isinstance(info.canonical_id, str) or len(info.canonical_id) > 256
                or any(c.isspace() or ord(c) < 32 for c in info.canonical_id)
                or any(not isinstance(value, str) for value in info.reasoning_efforts)):
            raise ValueError("Invalid saved model metadata.")
        found[info.id] = info
    return found


def restore_catalog() -> bool:
    """Compatibility for legacy fixtures; the application restores the managed pool."""
    if storage.get_setting(POOL_KEY, None) is not None:
        return restore_model_pool()
    with _SYNC_LOCK:
        record = storage.get_setting(CATALOG_KEY, {})
        health = model_health.records()
        excluded = model_health.TEMPORARY | {"failed"}
        known = dict(budget.FREE_MODELS)
        usable = {mid: info for mid, info in known.items()
                  if health.get(mid, {}).get("status") not in excluded}
        restored = False
        values = {}
        if (isinstance(record, dict) and record.get("schema") == 1
                and isinstance(record.get("models"), list)):
            policy = record.get("probe_policy")
            try:
                found = _stored_models(record["models"])
                if policy == 2:
                    metadata = _stored_models(record["known_models"])
                    # Cache fields are separate: a metadata row added to the
                    # picker list must still have a matching successful probe.
                    usable = {mid: info for mid, info in found.items() if mid in metadata
                              and metadata[mid] == info and model_health.can_skip(info)}
                    known = metadata
                    restored = True
                else:
                    admitted = {mid: info for mid, info in found.items()
                                if health.get(mid, {}).get("status") not in excluded}
                    if any(info.chat_eligible for info in admitted.values()) or policy == 1:
                        known, usable, restored = found, admitted, True
                if restored:
                    values[CATALOG_KEY] = {**record, "models": [asdict(info) for info in usable.values()]}
                    if policy == 2:
                        values[CATALOG_KEY]["known_models"] = [asdict(info) for info in known.values()]
            except (ValueError, TypeError, AttributeError, KeyError):
                pass
        if restored or health:
            budget.reconcile_free_models(usable)
        values.update(_selection_settings(usable, known))
        storage.set_settings(values)
        return restored


def _current_usable():
    return {mid: info for mid, info in budget.FREE_MODELS.items()
            if info.chat_eligible and pool_authorizes(info)}


def _valid_pool_id(mid) -> bool:
    return (isinstance(mid, str) and 6 < len(mid) <= 256 and mid.endswith(":free")
            and "/" in mid and not mid.startswith("~") and not budget.model_is_blocked(mid)
            and not any(c.isspace() or ord(c) < 32 for c in mid))


def _catalog_metadata() -> dict[str, budget.ModelInfo]:
    record = storage.get_setting(CATALOG_KEY, {}, strict=True)
    if (not isinstance(record, dict) or record.get("schema") != 1
            or record.get("price_policy") != PRICE_POLICY):
        return {}
    rows = record.get("known_models")
    if not isinstance(rows, list):
        raise ValueError("Invalid saved free-model catalog.")
    return {mid: info for mid, info in _stored_models(rows).items()
            if _valid_pool_id(mid) and info.chat_eligible}


def _pool_settings(*, initialize=False):
    raw = storage.get_setting(POOL_KEY, None, strict=True)
    if raw is None:
        if not initialize:
            return None
        # Older builds auto-published catalog entries. Do not treat those rows
        # as consent. Only previously persisted Chat/role choices are migrated;
        # they need separate metadata and health verification in this policy.
        old = storage.get_setting(CATALOG_KEY, {})
        try:
            rows = old.get("known_models", old.get("models", [])) if isinstance(old, dict) else []
            known = {**budget._BUNDLED_FREE_MODELS, **_stored_models(rows)}
        except (ValueError, TypeError, AttributeError, KeyError):
            known = dict(budget._BUNDLED_FREE_MODELS)
        saved = storage.get_setting(ROLE_KEY, {})
        choices = [storage.get_setting("openrouter_model", ""),
                   *(saved.values() if isinstance(saved, dict) else ())]
        members = {mid: _new_member(known[mid]) for mid in choices
                   if _valid_pool_id(mid) and mid in known and known[mid].chat_eligible}
        _write_pool(members)
        return members
    if not isinstance(raw, dict) or raw.get("schema") != 1 or not isinstance(raw.get("members"), dict):
        raise ValueError("Invalid saved model pool; review Settings.")
    members = {}
    for mid, member in raw["members"].items():
        if not _valid_pool_id(mid):
            continue
        if (not isinstance(member, dict) or type(member.get("enabled")) is not bool
                or any(not isinstance(member.get(key), str) or not member[key]
                       for key in ("enrollment", "revision", "label"))):
            raise ValueError("Invalid saved model pool membership.")
        members[mid] = member
    return members


def _new_member(info: budget.ModelInfo) -> dict:
    return {"enabled": True, "label": info.name or info.id,
            "enrollment": uuid4().hex, "revision": uuid4().hex}


def _write_pool(members: dict) -> None:
    storage.set_setting(POOL_KEY, {"schema": 1, "members": members})


def _verification(mid, info, member, health, scope):
    if info is None:
        return "not_listed"
    if (not member or not scope or health.get("pool_enrollment") != member["enrollment"]
            or health.get("verified_scope") != scope or health.get("fingerprint") != model_health.fingerprint(info)):
        return "pending"
    if health.get("status") == "passed":
        return "verified"
    if health.get("status") in model_health.TEMPORARY:
        return "temporarily_unavailable"
    if health.get("status") == "failed":
        return "incompatible"
    return "pending"


def _row(mid, info, member, health, scope):
    status = _verification(mid, info, member, health, scope)
    enabled = bool(member and member["enabled"])
    result = {"id": mid, "label": (info.name if info else (member or {}).get("label") or mid),
              "eligible": info is not None, "selected": member is not None,
              "enabled": enabled, "verification": status, "usable": enabled and status == "verified"}
    probe = health.get("last_probe")
    if (status in {"temporarily_unavailable", "incompatible"} and health.get("status") in {"unavailable", "failed"}
            and isinstance(probe, dict)):
        reason = model_health.probe_reason(probe)
        if reason:
            result["verification_reason"] = reason
    return result


def _rows(*, pool=False):
    with _SYNC_LOCK:
        try:
            # Display reads must not rewrite settings, especially while a saved
            # credential is inaccessible. Startup/scan/membership actions own
            # the explicit legacy-pool initialization.
            members = _pool_settings() or {}
            catalog = _catalog_metadata()
        except (ValueError, OSError, TypeError, AttributeError, KeyError):
            return []
        health = model_health.records()
        scope = storage.openrouter_quota_scope()
        ids = members if pool else catalog
        return [_row(mid, catalog.get(mid), members.get(mid), health.get(mid, {}), scope)
                for mid in sorted(ids)]


def catalog_rows() -> list[dict]:
    """Available zero-price metadata, independent of enrollment or health."""
    return _rows()


def pool_rows() -> list[dict]:
    """Persisted members, including disabled and no-longer-listed models."""
    return _rows(pool=True)


def _publish_pool(*, members=None, catalog=None) -> dict:
    members = _pool_settings(initialize=True) if members is None else members
    catalog = _catalog_metadata() if catalog is None else catalog
    health = model_health.records()
    scope = storage.openrouter_quota_scope()
    usable = {mid: info for mid, info in catalog.items()
              if _row(mid, info, members.get(mid), health.get(mid, {}), scope)["usable"]}
    budget.reconcile_free_models(usable)
    return usable


def restore_model_pool() -> bool:
    """Used at app start before populating any inference model picker."""
    with _SYNC_LOCK:
        try:
            _publish_pool()
            return True
        except (ValueError, OSError, TypeError, AttributeError, KeyError):
            budget.reconcile_free_models({})
            return False


def pool_authorizes(info: budget.ModelInfo, *, for_verification=False) -> bool:
    """Transport rechecks current membership, not a stale role/worker snapshot."""
    with _SYNC_LOCK:
        try:
            members = _pool_settings()
            if members is None:
                # Legacy non-app fixtures can still exercise the curated policy.
                # GUI initializes the managed pool before exposing inference.
                return True
            member = members.get(info.id)
            if not member or not member["enabled"]:
                return False
            current = _catalog_metadata().get(info.id)
            scope = storage.openrouter_quota_scope()
            if current != info or scope is None:
                return False
            return for_verification or _verification(info.id, current, member,
                        model_health.records().get(info.id, {}), scope) == "verified"
        except (ValueError, OSError, TypeError, AttributeError, KeyError):
            return False


def scan_available_models(fetcher=None, *, now=None, should_stop=None, automatic=False) -> dict:
    """Read the public model listing. Never reads a key or sends generation."""
    del automatic  # Both schedules use the same bounded, public GET.
    with _scan_slot():
        if storage.get_api_provider() != "openrouter":
            raise ValueError("Free-model catalog is available for OpenRouter only.")
        if should_stop is not None and should_stop():
            raise budget.OpenRouterOperationStopped("OpenRouter catalog scan stopped.")
        checked = time.time() if now is None else now
        storage.set_setting("models_scan_attempted_at", checked)
        try:
            found = budget.discover_free_models(
                fetcher, include_existing=True, deadline=time.monotonic() + 15,
                should_stop=should_stop, require_valid_listing=True)
            if should_stop is not None and should_stop():
                raise budget.OpenRouterOperationStopped("OpenRouter catalog scan stopped.")
            found = {mid: info for mid, info in found.items()
                     if _valid_pool_id(mid) and info.chat_eligible}
        except Exception:
            storage.set_setting("models_scan_error", "Catalog scan did not complete; prior metadata was kept.")
            raise
        with _SYNC_LOCK:
            if storage.get_api_provider() != "openrouter":
                raise budget.OpenRouterOperationStopped("Selected provider changed during the catalog scan.")
            try:
                previous = _catalog_metadata()
            except (ValueError, OSError, TypeError, AttributeError, KeyError):
                # A fresh validated listing can repair a bad metadata section;
                # it neither grants membership nor brings back an old pass.
                previous = {}
            members = _pool_settings(initialize=True)
            added, removed = sorted(set(found) - set(previous)), sorted(set(previous) - set(found))
            record = {"schema": 1, "price_policy": PRICE_POLICY, "checked_at": checked,
                      "metadata_checked_at": checked, "status": "complete",
                      "known_models": [asdict(info) for info in found.values()]}
            storage.set_settings({CATALOG_KEY: record, "models_scan_error": ""})
            usable = _publish_pool(members=members, catalog=found)
            rows = catalog_rows()
            return {"status": "complete", "checked_at": checked, "metadata_only": True,
                    "count": len(usable), "known_count": len(found), "added": added, "removed": removed,
                    "tested": [], "skipped": [], "failed": [],
                    "pending": [row["id"] for row in rows if row["verification"] == "pending"],
                    "unavailable": [row["id"] for row in rows
                                    if row["verification"] == "temporarily_unavailable"], "rows": rows}


def set_pool_model(mid: str, enabled: bool=True) -> dict:
    """Add an eligible exact ID, or toggle a member; no implicit verification."""
    if not _valid_pool_id(mid) or type(enabled) is not bool:
        raise ValueError("Choose an exact eligible free model ID.")
    with _SYNC_LOCK:
        members = _pool_settings(initialize=True)
        try:
            catalog = _catalog_metadata()
        except (ValueError, OSError, TypeError, AttributeError, KeyError):
            if enabled:
                raise ValueError("Refresh the free-model catalog before enabling this model.") from None
            catalog = {}
        old, info = members.get(mid), catalog.get(mid)
        if (old is None and (info is None or not enabled)) or (enabled and info is None):
            raise ValueError("Scan first and choose a currently eligible free model.")
        if old is None:
            members[mid] = _new_member(info)
        elif old["enabled"] != enabled:
            members[mid] = {**old, "enabled": enabled, "revision": uuid4().hex}
        if old != members[mid]:
            _write_pool(members)
        _publish_pool(members=members, catalog=catalog)
        return _row(mid, info, members[mid], model_health.records().get(mid, {}),
                    storage.openrouter_quota_scope())


def remove_pool_model(mid: str) -> dict | None:
    """Remove membership; later scans never re-enroll it."""
    if not _valid_pool_id(mid):
        raise ValueError("Choose an exact model from your pool.")
    with _SYNC_LOCK:
        members = _pool_settings(initialize=True)
        if members.pop(mid, None) is None:
            return None
        # Commit removal and drop role overrides in the same storage update.
        old_roles = storage.get_setting(ROLE_KEY, {})
        roles = ({role: value for role, value in old_roles.items() if value != mid}
                 if isinstance(old_roles, dict) else {})
        storage.set_settings({POOL_KEY: {"schema": 1, "members": members}, ROLE_KEY: roles})
        try:
            _publish_pool(members=members)
        except (ValueError, OSError, TypeError, AttributeError, KeyError):
            budget.reconcile_free_models({})
        return next((row for row in catalog_rows() if row["id"] == mid), None)



def _verification_catalog():
    record = storage.get_setting(CATALOG_KEY, {}, strict=True)
    timestamp = record.get("metadata_checked_at") if isinstance(record, dict) else None
    if type(timestamp) not in (int, float) or not math.isfinite(timestamp):
        raise PoolVerificationError("stale_catalog")
    age = time.time() - timestamp
    if age < -300 or age > VERIFICATION_CATALOG_MAX_AGE:
        raise PoolVerificationError("stale_catalog")
    return _catalog_metadata()


def verify_pool_model(mid: str, *, should_stop=None, prober=None) -> dict:
    """Verify once; distinguish account/selection/transport without raw diagnostics."""
    if not _valid_pool_id(mid):
        raise PoolVerificationError("invalid_model")
    try:
        with _scan_slot():
            return _verify_pool_model(mid, should_stop=should_stop, prober=prober)
    except CatalogBusy:
        raise PoolVerificationError("busy") from None


def _verify_pool_model(mid, *, should_stop, prober):
    with _SYNC_LOCK:
        if should_stop is not None and should_stop():
            raise PoolVerificationError("cancelled")
        if storage.get_api_provider() != "openrouter":
            raise PoolVerificationError("context_changed")
        try:
            member = _pool_settings(initialize=True).get(mid)
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            raise PoolVerificationError("pool_changed") from None
        if not member or not member["enabled"]:
            raise PoolVerificationError("pool_changed")
        try:
            info = _verification_catalog().get(mid)
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            raise PoolVerificationError("stale_catalog") from None
        if info is None:
            raise PoolVerificationError("stale_catalog")
        try:
            credential = storage.openrouter_quota_credential()
        except (credentials.CredentialStoreError, OSError):
            raise PoolVerificationError("credential_store") from None
        except ValueError:
            # The API switched or the active OpenRouter slot is empty.
            raise PoolVerificationError("context_changed" if storage.openrouter_quota_scope() is None
                                        else "missing_key") from None
        started = model_health.failure_revision(mid)

    def changed():
        if should_stop is not None and should_stop():
            return "cancelled"
        with _SYNC_LOCK:
            if storage.openrouter_quota_scope() != credential.scope:
                return "context_changed"
            try:
                if (_pool_settings() or {}).get(mid) != member:
                    return "pool_changed"
            except (ValueError, TypeError, KeyError, AttributeError, OSError):
                return "pool_changed"
            try:
                if _verification_catalog().get(mid) != info:
                    return "stale_catalog"
            except (PoolVerificationError, ValueError, TypeError, KeyError, AttributeError, OSError):
                return "stale_catalog"
        return ""

    try:
        result = (prober(info, credential.key) if prober is not None else model_health.probe_model(
            info, credential.key, should_stop=lambda:bool(changed()), scope=credential.scope))
    except budget.BudgetExhausted:
        raise PoolVerificationError(changed() or "quota") from None
    except budget.OpenRouterOperationStopped:
        raise PoolVerificationError(changed() or "cancelled") from None
    except Exception:
        raise PoolVerificationError(changed() or "internal") from None

    with _SYNC_LOCK:
        if reason := changed():
            raise PoolVerificationError(reason)
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise PoolVerificationError("internal")
        if (reason := model_health.probe_reason(result)) in {"authentication", "credit", "quota"}:
            # An account/workflow limit is not evidence a model is incompatible.
            raise PoolVerificationError(reason)
        try:
            health = model_health.record_probe(info, result, started_revision=started,
                                               pool_enrollment=member["enrollment"],
                                               verified_scope=credential.scope)
            _publish_pool()
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            raise PoolVerificationError("internal") from None
        return _row(mid, info, member, health, credential.scope)
