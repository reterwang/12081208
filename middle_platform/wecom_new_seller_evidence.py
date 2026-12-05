"""Normalize the named read-only seller history boundary without inferring history."""

from copy import deepcopy
import re

from .contracts import IntegrationUnavailable
from .posting_compliance import valid_id


OPAQUE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def source_evidence(value, *, after, now):
    if (not isinstance(value, dict) or not isinstance(value.get("id"), str)
            or not OPAQUE.fullmatch(value["id"]) or value.get("domain") not in ("synthetic", "provider")
            or not isinstance(value.get("revision"), str) or not OPAQUE.fullmatch(value["revision"])
            or type(value.get("observed_at")) is not int or not after <= value["observed_at"] <= now):
        return None
    result = {field: value[field] for field in ("id", "domain", "revision", "observed_at")}
    if value["domain"] == "synthetic":
        if not isinstance(value.get("dataset_id"), str) or not OPAQUE.fullmatch(value["dataset_id"]):
            return None
        result["dataset_id"] = value["dataset_id"]
    return result


def seller_history(reader, key, *, after, clock):
    try:
        proof = reader(deepcopy(key)) if reader is not None else None
    except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
        proof = None
    now = int(clock())
    result = {"membership": None, "coverage": {}, "event_ids": [], "first_event_id": None}
    if not isinstance(proof, dict):
        return result, ["membership_source_unavailable"]
    if proof.get("key") != key:
        return result, ["membership_identity_unverified"]
    joined = proof.get("joined_at")
    if type(joined) is not int or not 0 < joined <= now:
        return result, ["join_time_unverified"]
    epoch = proof.get("membership_epoch")
    if not isinstance(epoch, str) or not OPAQUE.fullmatch(epoch):
        return result, ["membership_epoch_unverified"]
    membership = source_evidence(proof.get("membership"), after=after, now=now)
    gaps = []
    if membership is None:
        gaps.append("membership_source_unavailable")
    if proof.get("current") is not True:
        gaps.append("membership_not_current")
    result["membership"] = {"joined_at": joined, "membership_epoch": epoch,
                            "current": proof.get("current") is True, "source": membership}
    for name, reason in (("originals", "original_history_uncovered"), ("claims", "claims_uncovered"),
                         ("orders", "shipment_history_uncovered")):
        raw = proof.get(name)
        source = source_evidence(raw, after=after, now=now)
        coverage = {**(source or {}), "complete": False, "complete_from": None, "complete_through": None}
        if isinstance(raw, dict):
            coverage.update({field: raw.get(field) if type(raw.get(field)) is int else None
                             for field in ("complete_from", "complete_through")})
            coverage["complete"] = bool(source and raw.get("complete") is True
                and coverage["complete_from"] == joined and coverage["complete_through"] is not None
                and after <= coverage["complete_through"] <= source["observed_at"])
        result["coverage"][name] = coverage
        if not coverage["complete"]:
            gaps.append(reason)
    originals = proof.get("originals")
    identifiers = originals.get("event_ids") if isinstance(originals, dict) else None
    first = originals.get("first_event_id") if isinstance(originals, dict) else None
    if (not isinstance(identifiers, list) or not 0 < len(identifiers) <= 10000
            or not all(valid_id(identifier) for identifier in identifiers)
            or len(set(identifiers)) != len(identifiers)):
        gaps.append("original_set_unverified")
    else:
        result["event_ids"] = sorted(identifiers)
    if not valid_id(first) or first not in result["event_ids"]:
        gaps.append("first_original_unverified")
    else:
        result["first_event_id"] = first
    return result, gaps


def history_revision(evidence):
    membership = evidence["membership"]
    sources = {name: {field: value for field, value in coverage.items()
                     if field not in ("observed_at", "complete_through")}
               for name, coverage in evidence["coverage"].items()}
    return {"membership": {field: value for field, value in membership.items() if field != "source"},
            "membership_source": {field: value for field, value in membership["source"].items() if field != "observed_at"},
            "coverage": sources, "event_ids": evidence["event_ids"], "first_event_id": evidence["first_event_id"]}


def valid_new_seller_decision(decision, quote):
    if (not isinstance(decision, dict) or decision.keys() != {"kind", "trigger_event_id", "merchant_id",
            "membership_epoch", "first_event_id", "day", "window", "settings_version", "reply_text_version",
            "evidence_revision"} or decision.get("kind") != "new_seller"
            or decision.get("trigger_event_id") != quote.get("event_id")
            or not valid_id(decision.get("merchant_id")) or not valid_id(decision.get("first_event_id"))
            or decision["first_event_id"] == decision["trigger_event_id"]
            or not isinstance(decision.get("membership_epoch"), str) or not OPAQUE.fullmatch(decision["membership_epoch"])
            or type(decision.get("day")) is not int or not 2 <= decision["day"] <= 14
            or type(decision.get("settings_version")) is not int or decision["settings_version"] < 0
            or not isinstance(decision.get("evidence_revision"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", decision["evidence_revision"])):
        return False
    window, version = decision.get("window"), decision.get("reply_text_version")
    return (isinstance(window, dict) and window.keys() == {"first_day", "last_day"}
        and all(type(window[field]) is int for field in window)
        and 2 <= window["first_day"] <= decision["day"] <= window["last_day"] <= 14
        and isinstance(version, dict) and version.keys() == {"group", "global"}
        and type(version["group"]) is int and version["group"] >= 0
        and (version["global"] is None or type(version["global"]) is int and version["global"] >= 0))
