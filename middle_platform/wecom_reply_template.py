"""Compile and render plain-text reply templates in one non-recursive pass."""
from __future__ import annotations

import re


MAX_TEXT_LENGTH = 2000
COMMON_FIELDS = ("群名称", "商户名称", "原消息内容")
VIOLATION_FIELD = "违规类型"
SYSTEM_NAMES = frozenset((*COMMON_FIELDS, VIOLATION_FIELD))
VIOLATION_SCENARIOS = frozenset({"S03", "S04", "S05", "S06", "publication_link_missing",
                                 "publication_unrelated_promotion", "uncited_claim", "independent_advertisement"})
TOKEN = re.compile(r"\{([^{}]*)\}|[{}]|[^{}]+")


def system_fields(scenario):
    return (*COMMON_FIELDS, VIOLATION_FIELD) if scenario in VIOLATION_SCENARIOS else COMMON_FIELDS


def printable(text):
    return all(character.isprintable() or character in "\r\n\t" for character in text)


def _valid_name(name):
    return (isinstance(name, str) and 1 <= len(name) <= 32 and (name[0].isalpha() or name[0] == "_")
            and all(character.isalnum() or character == "_" for character in name))


def valid_variable_name(name):
    return _valid_name(name) and name not in SYSTEM_NAMES


def render_segments(scenario, values, variables, context_reader=None, *, compatibility_fields=(),
                    empty_compatibility_fields=(), operator_text_rejected=None):
    available = (*system_fields(scenario), *compatibility_fields)
    segments = {field: list(TOKEN.finditer(values[field])) for field in ("quote_text", "mention_text")
                if values[field.replace("_text", "_enabled")]}
    requested = {match[1] for tokens in segments.values() for match in tokens
                 if match[1] in available and match[1] not in empty_compatibility_fields}
    context = context_reader(requested) if context_reader is not None and requested else {}
    texts, errors, pending, used = dict(values), [], [], {}
    for field, tokens in segments.items():
        parts, problems, waiting = [], [], []
        operator_runs = [[]]
        known_length = 0
        for match in tokens:
            literal, name = match[0], match[1]
            if not literal.startswith(("{", "}")):
                parts.append(literal)
                operator_runs[-1].append(literal)
                known_length += len(literal)
                continue
            if not _valid_name(name):
                problems.append({"reason": "invalid_placeholder", "variable": literal})
                continue
            if name not in available and name not in variables:
                problems.append({"reason": "unknown_variable", "variable": name})
                continue
            if name in empty_compatibility_fields:
                continue
            if name in available and context_reader is None:
                waiting.append({"reason": "system_field_pending_event", "variable": name})
                parts.append(literal)
                operator_runs.append([])
                continue
            item = context.get(name, {"value": None, "source": "missing"}) if name in available else variables[name]
            value = item["value"]
            if name in compatibility_fields and value == "":
                continue
            if not isinstance(value, str) or not value.strip():
                used[name] = item
                problems.append({"reason": "variable_missing", "variable": name})
            elif not printable(value):
                used[name] = {**item, "value": None}
                problems.append({"reason": "invalid_rendered_characters", "variable": name})
            else:
                used[name] = item
                parts.append(value)
                known_length += len(value)
                if name in available:
                    operator_runs.append([])
                else:
                    operator_runs[-1].append(value)
                    if operator_text_rejected and operator_text_rejected(value):
                        problems.append({"reason": "unverified_inventory_claim", "variable": name})
        if not problems and operator_text_rejected and any(operator_text_rejected("".join(run)) for run in operator_runs):
            problems.append({"reason": "unverified_inventory_claim"})
        if not problems:
            if known_length > MAX_TEXT_LENGTH:
                problems.append({"reason": "rendered_text_too_long"})
            else:
                rendered = "".join(parts)
                if not rendered.strip():
                    problems.append({"reason": "enabled_text_empty"})
                else:
                    texts[field] = rendered
        errors.extend({"field": field, **item} for item in problems)
        pending.extend({"field": field, **item} for item in waiting)
    return texts, errors, pending, used
