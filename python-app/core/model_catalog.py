"""Persistent OpenRouter free-model discovery and Labs role preferences."""
from __future__ import annotations

import os
import threading
import time
from dataclasses import asdict

from . import budget, config, model_health, storage

CATALOG_KEY = "openrouter_free_catalog"
ROLE_KEY = "labs_role_models"
DEFAULT_SCAN_HOURS = 6
_SYNC_LOCK = threading.RLock()
_SCAN_LOCK = threading.Lock()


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
    # Failed requests retry after five minutes; successful scans use the chosen interval.
    return now - checked >= scan_hours() * 3600 and now - attempted >= 300


def assignments() -> dict[str, str]:
    saved = storage.get_setting(ROLE_KEY, {})
    if not isinstance(saved, dict):
        return {}
    catalog = budget.FREE_MODELS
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
        selected = assignments()
        if model:
            selected[role] = model
        else:
            selected.pop(role, None)
        storage.set_setting(ROLE_KEY, selected)


def role_plan() -> dict[str, list[str]]:
    """Snapshot a run's defaults and promote the user's selected model per role."""
    with _SYNC_LOCK:
        catalog = budget.FREE_MODELS
        plan = {role: [mid for mid in models if mid in catalog and catalog[mid].chat_eligible]
                for role, models in budget.ROLE_MODELS.items()}
        all_models = [mid for mid, info in catalog.items() if info.chat_eligible]
        for role, models in plan.items():
            if not models:
                plan[role] = list(all_models)
        for role, model in assignments().items():
            plan[role] = [model, *(mid for mid in plan[role] if mid != model)]
        return {role: models for role, models in plan.items() if models}


def _selection_settings(catalog: dict[str, budget.ModelInfo]) -> dict:
    """Remove unavailable saved choices, including a blocked chat selection."""
    values = {ROLE_KEY: assignments()}
    selected = storage.get_setting("openrouter_model", "") or storage.get_model()
    if storage.get_api_provider() == "openrouter" and (
            selected not in catalog or not catalog[selected].chat_eligible
            or budget.model_is_blocked(selected)):
        preferred = (config.DEFAULT_MODEL if config.DEFAULT_MODEL in catalog
                     and catalog[config.DEFAULT_MODEL].chat_eligible else
                     next((mid for mid, info in catalog.items() if info.chat_eligible), ""))
        if preferred:
            values["openrouter_model"] = preferred
    return values


def sync_catalog(fetcher=None, *, now: float | None = None, prober=None) -> dict:
    """Probe sequentially before publishing; prior passes skip until a runtime error."""
    # Network waits must not hold the lock used when saving a picker choice.
    with _SCAN_LOCK:
        checked = time.time() if now is None else now
        storage.set_setting("models_scan_attempted_at", checked)
        try:
            found = budget.discover_free_models(fetcher, include_existing=True)
            if not any(info.chat_eligible for info in found.values()):
                raise ValueError("OpenRouter returned no usable free catalog; the previous list was kept.")
            tested, skipped, failed = [], [], []
            accepted = {}
            for mid, info in found.items():
                if not info.chat_eligible:
                    continue
                if model_health.can_skip(info):
                    model_health.record_skip(info, now=checked)
                    skipped.append(mid)
                    accepted[mid] = info
                    continue
                revision = model_health.failure_revision(mid)
                result = (prober or model_health.probe_model)(info, storage.get_openrouter_api_key())
                tested.append(mid)
                health = model_health.record_probe(info, result, started_revision=revision, now=checked)
                if health["status"] == "passed":
                    accepted[mid] = info
                else:
                    failed.append(mid)
                if (result.get("provider_error") or {}).get("code") in (401, 402):
                    raise ValueError("The model scan was blocked by account authentication or credit limits; check Settings.")
        except Exception as exc:
            storage.set_setting("models_scan_error", str(exc)[:500])
            raise

        with _SYNC_LOCK:
            # A runtime request can fail while another model is being probed.
            accepted = {mid: info for mid, info in accepted.items() if model_health.can_skip(info)}
            failed = list(dict.fromkeys([*failed, *(mid for mid in tested + skipped if mid not in accepted)]))
            changes = budget.reconcile_free_models(accepted)
            values = {
                CATALOG_KEY: {"schema": 1, "checked_at": checked, "probe_policy": 1,
                              "models": [asdict(info) for info in accepted.values()],
                              "tested": tested, "skipped": skipped, "failed": failed, **changes},
                **_selection_settings(accepted),
                "models_scan_error": "",
            }
            storage.set_settings(values)
            return {**changes, "count": len(accepted), "checked_at": checked,
                    "tested": tested, "skipped": skipped, "failed": failed}


def available_role_plan(saved: dict[str, list[str]]) -> dict[str, list[str]]:
    """Prune retired models from a checkpoint while preserving its remaining order."""
    catalog = budget.FREE_MODELS
    plan = {}
    for role, models in saved.items():
        valid = [mid for mid in models if mid in catalog and catalog[mid].chat_eligible]
        if not valid:
            valid = [mid for mid in budget.ROLE_MODELS.get(role, [])
                     if mid in catalog and catalog[mid].chat_eligible]
        if valid:
            plan[role] = valid
    return plan


def restore_catalog() -> bool:
    """Restore the last successful snapshot before building model pickers; no network."""
    with _SYNC_LOCK:
        record = storage.get_setting(CATALOG_KEY, {})
        health = model_health.records()
        if health:
            usable = {mid: info for mid, info in budget.FREE_MODELS.items()
                      if health.get(mid, {}).get("status") != "failed"}
            budget.reconcile_free_models(usable)
        restored = False
        values = {}
        if (isinstance(record, dict) and record.get("schema") == 1
                and isinstance(record.get("models"), list)
                and (record["models"] or record.get("probe_policy") == 1)):
            try:
                found = {}
                for row in record["models"]:
                    row = dict(row)
                    if isinstance(row.get("id"), str) and budget.model_is_blocked(row["id"]):
                        continue
                    if health.get(row.get("id"), {}).get("status") == "failed":
                        continue
                    row["reasoning_efforts"] = tuple(row.get("reasoning_efforts", ()))
                    info = budget.ModelInfo(**row)
                    if (not isinstance(info.id, str) or info.id != info.id.strip()
                            or not isinstance(info.name, str) or type(info.context) is not int
                            or type(info.max_out) is not int or type(info.vision) is not bool
                            or type(info.chat_eligible) is not bool or type(info.reasoning_required) is not bool
                            or any(not isinstance(value, str) for value in info.reasoning_efforts)):
                        raise ValueError("Invalid saved model metadata.")
                    found[info.id] = info
                if any(info.chat_eligible for info in found.values()) or record.get("probe_policy") == 1:
                    budget.reconcile_free_models(found)
                    restored = True
                values[CATALOG_KEY] = {**record, "models": [asdict(info) for info in found.values()]}
            except (ValueError, TypeError, AttributeError):
                pass
        values.update(_selection_settings(budget.FREE_MODELS))
        storage.set_settings(values)
        return restored
