"""Process observations, separate from settings and integration acceptance."""

from hashlib import sha256
import logging
from pathlib import Path
from threading import Lock
import time

from .config import read_secret
from .contracts import JsonEndpoint, MissingTradeBackend
from .wecom_group_channel import ARRIVAL_PURPOSE, CORRECTION_PURPOSE, MATCHED_PURPOSE, NEW_SELLER_PURPOSE, PURPOSE, TRANSPORT, ScrmWeComGroupChannel
from .wecom_group_outbound import OfflineWeComChannel


LOGGER = logging.getLogger(__name__)
MODULES = {
    "batches": ("platform", "recognizer", "phone_catalog"),
    "maintenance": ("platform",),
    "refresh": ("platform",),
    "followups": ("platform", "message_channel"),
    "dispatch": ("platform", "message_channel"),
    "coalesce": (),
    "reconciliation": ("platform", "message_channel"),
    "patrol": ("route_catalog", "posting_classifier", "roster", "posting_product_evidence"),
    "first_lookup": ("route_catalog", "group_catalog", "product_evidence"),
    "first_reply": ("native_quote_channel",),
    "arrivals": ("group_catalog", "product_evidence", "native_mention_quote_channel", "arrival_target_reader", "same_day_arrival_contract"),
    "new_seller": ("seller_history", "native_quote_channel"),
    "notifications": ("notification_destination",),
    "orchestrator_outbox": ("orchestrator",),
}


def _fingerprint(files):
    digest = sha256()
    for path in sorted(files):
        digest.update(path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def workbench_asset_fingerprint():
    return _fingerprint((Path(__file__).parent / "web" / "workbench").glob("*.*"))


def _credential(filename):
    try:
        return bool(read_secret(filename))
    except (ValueError, UnicodeError):
        return False


def _loaded(adapter, *, model=False):
    if adapter is None or isinstance(adapter, MissingTradeBackend):
        return False
    adapter = getattr(adapter, "controlled", adapter)
    if isinstance(endpoint := getattr(adapter, "endpoint", None), JsonEndpoint):
        return bool(endpoint.url and _credential(endpoint.key_file) and (not model or getattr(adapter, "model", None)))
    return True


class RuntimeReadiness:
    def __init__(self, settings, *, mode=None, source=None, version=None):
        self.mode = mode or settings.runtime_mode
        self.source = source or settings.runtime_source
        self.version = version or settings.runtime_version or None
        self.fingerprint = _fingerprint(Path(__file__).parent.glob("*.py"))
        self.asset_fingerprint = workbench_asset_fingerprint()
        self.started_at = time.time()
        self.lock = Lock()
        self.runners = {"internal_run": {}}
        self.modules = {}

    def execute(self, entries, name, operation, *, isolate=False, retain_counts=False):
        with self.lock:
            entry = entries.setdefault(name, {})
            entry.update(last_started_at=time.time(), executing=True)
        try:
            result = operation()
        except Exception as error:
            with self.lock:
                entry.update(last_error=type(error).__name__, last_error_at=time.time())
            if not isolate:
                raise
            LOGGER.error("trade runtime stage %s failed (%s)", name, type(error).__name__)
            return None
        else:
            with self.lock:
                entry.update(last_success_at=time.time())
                if retain_counts and isinstance(result, dict):
                    entry["last_counts"] = {key: count for key, count in result.items() if type(count) is int}
            return result
        finally:
            with self.lock:
                entry.update(last_finished_at=time.time(), executing=False)

    def stage(self, name, operation):
        return self.execute(self.modules, name, operation, isolate=True, retain_counts=True)

    def observe(self, name, operation):
        return self.execute(self.runners, name, operation)

    def track_thread(self, name, thread, interval):
        with self.lock:
            self.runners.setdefault(name, {}).update(thread=thread, interval=interval)

    def _runner(self, record, now):
        thread = record.get("thread")
        last = record.get("last_finished_at")
        if thread is not None and not thread.is_alive():
            status = "stopped"
        elif record.get("executing"):
            status = "executing"
        elif not last:
            status = "starting" if thread is not None else "not_observed"
        elif thread is not None and now - last > max(5, record["interval"] * 3):
            status = "stale"
        elif record.get("last_error_at", 0) > record.get("last_success_at", 0):
            status = "error"
        else:
            status = "heartbeat" if thread is not None else "observed_invocation"
        return {**{key: value for key, value in record.items() if key not in {"thread", "interval"}},
                "status": status, "thread_alive": thread.is_alive() if thread is not None else None}

    def snapshot(self, manager):
        now = time.time()
        with self.lock:
            runners = {name: self._runner(entry, now) for name, entry in self.runners.items()}
            observed = {name: dict(entry) for name, entry in self.modules.items()}
        service, settings = manager.service, manager.service.settings
        result = {"mode": self.mode, "source": self.source, "version": self.version, "source_fingerprint": self.fingerprint,
                  "expected_asset_fingerprint": self.asset_fingerprint,
                  "started_at": self.started_at, "observed_at": now, "runners": runners,
                  "verification": {"live": "not_verified", "basis": "process_observations_not_acceptance"}}
        if self.mode != "full":
            return {**result, "modules": observed}

        whitelist = service.group_whitelist.snapshot()
        routes = [entry["route"] for entry in whitelist["routes"] if entry["active"]]
        rules = service.group_rules
        activation = {key: rules._activation(key) for key in rules.routes}
        active = {name: [route["group_id"] for key, route in rules.routes.items()
                         if activation.get(key, {}).get(name, {}).get("enabled") is True]
                  for name in rules.available_rules}
        controls = manager.management.list("control")
        policy = manager.policy()
        legacy = settings.readiness()
        from .workbench_group_send import AutomaticGroupFollowupMessenger
        ordinary = isinstance(service.messenger, AutomaticGroupFollowupMessenger)
        result["automatic_group_followup"] = service.messenger.readiness() if ordinary else {
            "configured": False, "adapter_loaded": False, "reason": "automatic_followup_adapter_missing",
            "contract_verified": False, "live": "not_verified"}
        notifier = getattr(manager.notifications, "notifier", None)
        channel = service.group_replies.outbound.channel
        native = type(channel) is ScrmWeComGroupChannel
        offline = type(channel) is OfflineWeComChannel
        capabilities = list(channel.observed_capabilities.values()) if native else []
        lookup_routes = [route for key, route in rules.routes.items()
                         if activation.get(key, {}).get("purchase_lookup", {}).get("enabled") is True]
        contract_loaded = offline or bool(lookup_routes) and all(any(proof.get("route") == route
            and proof.get("contract", {}).get("domain") == "provider_verified" and proof.get("purposes") == [PURPOSE]
            and proof.get("operations") == ["native_quote"] for proof in capabilities) for route in lookup_routes)
        matched_contract = offline or settings.wecom_matched_native_enabled and bool(lookup_routes) and all(any(
            proof.get("route") == route and proof.get("contract", {}).get("domain") == "provider_verified"
            and proof.get("purposes") == [MATCHED_PURPOSE] and proof.get("operations") == ["native_mention_and_quote"]
            for proof in capabilities) for route in lookup_routes)
        arrival_routes = [route for key, route in rules.routes.items()
                          if activation.get(key, {}).get("purchase_followup", {}).get("enabled") is True]
        arrival_contract = offline or settings.wecom_arrival_native_enabled and bool(arrival_routes) and all(any(
            proof.get("route") == route and proof.get("contract", {}).get("domain") == "provider_verified"
            and proof.get("purposes") == [ARRIVAL_PURPOSE] and proof.get("operations") == ["native_mention_and_quote"]
            for proof in capabilities) for route in arrival_routes)
        seller_routes = [route for key, route in rules.routes.items()
                         if activation.get(key, {}).get("new_seller", {}).get("enabled") is True]
        seller_contract = settings.wecom_new_seller_native_enabled and bool(seller_routes) and all(any(
            proof.get("route") == route and proof.get("contract", {}).get("domain") == "provider_verified"
            and proof.get("purposes") == [NEW_SELLER_PURPOSE] and proof.get("operations") == ["native_quote"]
            for proof in capabilities) for route in seller_routes)
        seller_records = service.store.list(service.new_seller.kind)
        seller_history_contract = service.new_seller.reader is not None and bool(seller_routes) and all(any(
            row["route"] == route and row.get("route_epoch") == service.group_whitelist.epoch(route)
            and row.get("gate", {}).get("activation_id") == activation[route_key]["new_seller"]["activation_id"]
            and not row.get("gaps") and (row.get("membership") or {}).get("current") is True
            and (row.get("membership") or {}).get("source", {}).get("domain") == "provider"
            and all((row.get("coverage") or {}).get(name, {}).get("complete") is True
                and (row.get("coverage") or {}).get(name, {}).get("domain") == "provider"
                for name in ("originals", "claims", "orders")) for row in seller_records)
            for route_key, route in rules.routes.items() if route in seller_routes)
        result["native_channel"] = {"deployment_configured": settings.wecom_group_native_enabled,
            "adapter_loaded": native or offline, "transport": TRANSPORT if native else "offline_fixture" if offline else None,
            "operations": (["native_quote"] + (["native_mention_and_quote"] if settings.wecom_matched_native_enabled or settings.wecom_arrival_native_enabled or settings.wecom_correction_native_enabled else [])) if native else [],
            "purposes": ([PURPOSE] + ([NEW_SELLER_PURPOSE] if settings.wecom_new_seller_native_enabled else [])
                         + ([MATCHED_PURPOSE] if settings.wecom_matched_native_enabled else [])
                         + ([ARRIVAL_PURPOSE] if settings.wecom_arrival_native_enabled else [])
                         + ([CORRECTION_PURPOSE] if settings.wecom_correction_native_enabled else [])) if native else [],
            "observed_capabilities": capabilities, "live": "not_verified"}
        dependencies = {
            "platform": (legacy["platform_configured"], _loaded(service.backend)),
            "recognizer": (legacy["recognizer_configured"], _loaded(service.recognizer, model=True)),
            "phone_catalog": (bool(settings.phone_catalog_file), getattr(service.recognizer, "catalog", None) is not None),
            "message_channel": (legacy["messenger_configured"], _loaded(service.messenger.fallback if ordinary else service.messenger)),
            "automatic_followup_channel": (result["automatic_group_followup"]["configured"], ordinary),
            "route_catalog": (service.group_whitelist.reader is not None, whitelist["available"]),
            "posting_classifier": (legacy["recognizer_configured"], _loaded(service.posting.classifier, model=True)),
            "roster": (False, service.posting.roster.reader is not None),
            "posting_product_evidence": (False, service.posting.publication.reader is not None),
            "group_catalog": (False, rules.catalog is not None),
            "product_evidence": (False, service.group_product_posts.evidence.reader is not None),
            "native_quote_channel": (settings.wecom_group_native_enabled, native or offline),
            "native_mention_quote_channel": (False, offline),
            "first_lookup_empty_contract": (False, contract_loaded),
            "first_lookup_matched_contract": (settings.wecom_matched_native_enabled, matched_contract),
            "matched_target_reader": (False, offline or native and channel.target_reader is not None),
            "arrival_target_reader": (False, offline or native and channel.target_reader is not None),
            "same_day_arrival_contract": (settings.wecom_arrival_native_enabled, arrival_contract),
            "seller_history": (False, service.new_seller.reader is not None),
            "seller_history_contract": (False, seller_history_contract),
            "new_seller_contract": (settings.wecom_new_seller_native_enabled, seller_contract),
            "notification_destination": (legacy["feishu_configured"], bool(notifier and notifier.configured)),
            "orchestrator": (legacy["orchestrator_configured"], manager.dispatcher is not None),
        }
        rule_modules = {"first_lookup": "purchase_lookup", "first_reply": "purchase_lookup",
                        "arrivals": "purchase_followup", "new_seller": "new_seller"}
        switches = {"patrol": settings.posting_compliance_enabled, "followups": settings.reply_planning_enabled,
                    "first_reply": settings.send_enabled and bool(active.get("purchase_lookup")),
                    "arrivals": settings.send_enabled and bool(active.get("purchase_followup")),
                    "new_seller": settings.send_enabled and bool(active.get("new_seller")),
                    "dispatch": settings.send_enabled, "notifications": settings.feishu_enabled,
                    "orchestrator_outbox": manager.dispatcher is not None}
        scoped = {name: active.get(rule, []) for name, rule in rule_modules.items()}
        patrol_controls = service.posting.controls()
        capabilities = list(channel.observed_capabilities.values()) if native else []
        result["native_channel"]["observed_capabilities"] = capabilities
        reminder_routes = [row["route"] for row in patrol_controls["routes"] if row["reminders"]["effective"]]
        correction_contract = settings.wecom_correction_native_enabled and bool(reminder_routes) and all(any(
            proof.get("route") == route and proof.get("contract", {}).get("domain") == "provider_verified"
            and proof.get("purposes") == [CORRECTION_PURPOSE] and proof.get("operations") == ["native_mention_and_quote"]
            for proof in capabilities) for route in reminder_routes)
        if service.group_whitelist.managed:
            scoped["patrol"] = [row["route"]["group_id"] for row in patrol_controls["routes"] if row["patrol"]["effective"]]
            switches["patrol"] = bool(scoped["patrol"])
        group_ids = [route["group_id"] for route in routes]
        paused = {group_id: manager._blocked(group_id) for group_id in group_ids}
        modules = {}
        for name, required in MODULES.items():
            if name == "followups" and service.group_whitelist.managed:
                required = ("platform", "automatic_followup_channel")
            module_groups = scoped.get(name, group_ids)
            switch_on = switches.get(name, bool(module_groups) if name in scoped else True)
            if name == "followups" and service.group_whitelist.managed:
                switch_on = switch_on and settings.automatic_group_followup_enabled
            current_dependencies = {**dependencies}
            if name == "new_seller":
                current_dependencies["native_quote_channel"] = (settings.wecom_new_seller_native_enabled,
                    offline or native and settings.wecom_new_seller_native_enabled)
                if settings.wecom_new_seller_native_enabled or service.new_seller.reader is not None:
                    required = (*required, "seller_history_contract", "new_seller_contract")
            if name == "arrivals":
                current_dependencies["native_mention_quote_channel"] = (settings.wecom_arrival_native_enabled,
                    offline or native and settings.wecom_arrival_native_enabled)
            missing = [dependency for dependency in required if not current_dependencies[dependency][1]]
            if (name == "followups" and service.group_whitelist.managed
                    and not result["automatic_group_followup"]["configured"] and "automatic_followup_channel" not in missing):
                missing.append("automatic_followup_channel")
            scoped_to_groups = name in scoped or name == "patrol"
            if scoped_to_groups and not module_groups and not missing:
                missing.append("no_enabled_group")
            modules[name] = {**observed.get(name, {}), "switch_on": switch_on,
                "groups": module_groups, "missing": missing,
                "dependencies": {dependency: {"deployment_configured": current_dependencies[dependency][0],
                                               "adapter_loaded": current_dependencies[dependency][1],
                                               "contract_verified": False} for dependency in required}}
            if name == "patrol":
                modules[name]["routes"] = patrol_controls["routes"]
                reminder_dependencies = {
                    "posting_correction_target_reader": {"deployment_configured": False,
                        "adapter_loaded": native and channel.target_reader is not None, "contract_verified": False},
                    "posting_publication_correction_contract": {"deployment_configured": settings.wecom_correction_native_enabled,
                        "adapter_loaded": native and settings.wecom_correction_native_enabled,
                        "contract_verified": correction_contract}}
                modules[name]["reminders"] = {"switch_on": bool(reminder_routes) if service.group_whitelist.managed else settings.posting_reminders_enabled,
                    "groups": [route["group_id"] for route in reminder_routes], "dependencies": reminder_dependencies,
                    "missing": [key for key, dependency in reminder_dependencies.items() if not dependency["adapter_loaded"]
                        or key == "posting_publication_correction_contract" and not dependency["contract_verified"]]}
        first_reply = modules["first_reply"]
        first_reply["functions"] = {}
        for name, required in {"empty_quote": ("native_quote_channel", "first_lookup_empty_contract"),
                               "matched_recommendations": ("native_mention_quote_channel", "matched_target_reader", "first_lookup_matched_contract")}.items():
            current_dependencies = {**dependencies}
            if name == "matched_recommendations":
                current_dependencies["native_mention_quote_channel"] = (settings.wecom_matched_native_enabled,
                    offline or native and settings.wecom_matched_native_enabled)
            first_reply["functions"][name] = {"switch_on": first_reply["switch_on"], "groups": list(first_reply["groups"]),
                "missing": [dependency for dependency in required if not current_dependencies[dependency][1]],
                "dependencies": {dependency: {"deployment_configured": current_dependencies[dependency][0],
                    "adapter_loaded": current_dependencies[dependency][1], "contract_verified": False} for dependency in required}}
        arrival = modules["arrivals"]
        manual_required = ("route_catalog", "group_catalog", "product_evidence")
        manual_missing = [dependency for dependency in manual_required if not dependencies[dependency][1]]
        if not arrival["groups"]:
            manual_missing.append("no_enabled_group")
        arrival["functions"] = {"manual_suggestions": {"switch_on": bool(arrival["groups"]),
            "groups": list(arrival["groups"]), "missing": manual_missing,
            "dependencies": {dependency: {"deployment_configured": dependencies[dependency][0],
                "adapter_loaded": dependencies[dependency][1], "contract_verified": False} for dependency in manual_required}},
            "same_day_push": {field: arrival[field] for field in ("switch_on", "groups", "missing", "dependencies")}}
        receipts = [{"kind": action["kind"], "state": action["state"], "recorded_at": action["updated_at"]}
                    for action in service.store.actions() if action["kind"] in {"backend", "message", "notification"}
                    and action["state"] in {"submitted", "confirmed", "unknown", "blocked", "failed"}]
        receipts.extend({"kind": "native", "state": action["status"], "recorded_at": action["updated_at"]}
                        for action in service.store.list(service.group_replies.outbound.kind))
        result["verification"]["latest_ledger_result"] = max(receipts, key=lambda item: item["recorded_at"], default=None)
        return {**result, "modules": modules, "scope": service.store.scope, "group_mode": whitelist["mode"],
                "phone_catalog": {key: value for key, value in getattr(service.recognizer, "catalog_status", {}).items()
                                  if key in {"state", "reason", "sha256"}},
                "active_groups": group_ids, "blocked_groups": paused, "controls": controls, "policy": policy,
                "business_started_at": service.runtime_send_after,
                "business_trigger": "orchestrator" if manager.autoloop is not None else
                    "local_poll" if settings.background_enabled else "authenticated_internal_run_only",
                "sending_enabled": settings.send_enabled, "posting_reminders_enabled": settings.posting_reminders_enabled}
