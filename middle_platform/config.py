"""Deployment settings; private values stay in mounted secret files."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


USER_CONFIG = {
    "scope": "pilot",
    "data_dir": "./runtime/trade",
    "batch_seconds": 30,
    "aggregate_seconds": 1800,
    "followup_daily_limit": 2,
    "followup_start_hour": 9,
    "followup_end_hour": 21,
    "unanswered_limit": 2,
    "send_enabled": False,
    "reply_planning_enabled": True,
    "publication_links_required": False,
    "model_max_calls": 6,
    "model_max_tokens": 8192,
    "media_max_images": 4,
    "media_max_bytes": 3 * 1024 * 1024,
    "media_max_pixels": 16000000,
    "request_timeout_seconds": 20,
    "sandbox_model_max_requests": 600,
}


def read_secret(filename: str) -> str:
    """Read a configured secret without including its value in errors."""
    if not filename:
        return ""
    try:
        return Path(filename).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValueError("configured secret file is unavailable") from exc


@dataclass(frozen=True)
class Settings:
    scope: str = USER_CONFIG["scope"]
    data_dir: str = USER_CONFIG["data_dir"]
    batch_seconds: float = USER_CONFIG["batch_seconds"]
    aggregate_seconds: float = USER_CONFIG["aggregate_seconds"]
    followup_daily_limit: int = USER_CONFIG["followup_daily_limit"]
    followup_start_hour: int = USER_CONFIG["followup_start_hour"]
    followup_end_hour: int = USER_CONFIG["followup_end_hour"]
    unanswered_limit: int = USER_CONFIG["unanswered_limit"]
    send_enabled: bool = USER_CONFIG["send_enabled"]
    reply_planning_enabled: bool = USER_CONFIG["reply_planning_enabled"]
    publication_links_required: bool = USER_CONFIG["publication_links_required"]
    posting_compliance_enabled: bool = False
    posting_reminders_enabled: bool = False
    posting_group_id: str = ""
    posting_account_id: str = ""
    posting_binding_id: str = ""
    wecom_group_mode: str = ""
    wecom_group_routes_file: str = ""
    group_test_inventory_file: str = ""
    wecom_test_quote_enabled: bool = False
    wecom_test_quote_url: str = ""
    wecom_test_quote_key_file: str = ""
    wecom_group_native_enabled: bool = False
    wecom_group_native_url: str = ""
    wecom_group_native_key_file: str = ""
    wecom_new_seller_native_enabled: bool = False
    wecom_matched_native_enabled: bool = False
    wecom_arrival_native_enabled: bool = False
    wecom_correction_native_enabled: bool = False
    manual_group_notice_enabled: bool = False
    manual_group_notice_url: str = ""
    manual_group_notice_key_file: str = ""
    manual_group_targeted_enabled: bool = False
    manual_group_targeted_url: str = ""
    manual_group_targeted_key_file: str = ""
    automatic_group_followup_enabled: bool = False
    automatic_group_followup_url: str = ""
    automatic_group_followup_key_file: str = ""
    api_key_file: str = ""
    catalog_key_file: str = ""
    membership_key_file: str = ""
    internal_key_file: str = ""
    operator_key_file: str = ""
    operator_id: str = "pilot-operator"
    platform_url: str = ""
    platform_key_file: str = ""
    messenger_url: str = ""
    messenger_key_file: str = ""
    customer_service_url: str = ""
    customer_service_key_file: str = ""
    model_url: str = ""
    model_key_file: str = ""
    model_name: str = ""
    phone_catalog_file: str = ""
    vision_model_name: str = ""
    media_dir: str = ""
    media_max_images: int = USER_CONFIG["media_max_images"]
    media_max_bytes: int = USER_CONFIG["media_max_bytes"]
    media_max_pixels: int = USER_CONFIG["media_max_pixels"]
    feishu_enabled: bool = False
    feishu_app_id: str = ""
    feishu_secret_file: str = ""
    feishu_chat_id: str = ""
    workbench_url: str = ""
    model_max_calls: int = USER_CONFIG["model_max_calls"]
    model_max_tokens: int = USER_CONFIG["model_max_tokens"]
    request_timeout_seconds: int = USER_CONFIG["request_timeout_seconds"]
    autoloop_url: str = ""
    autoloop_source_key_file: str = ""
    autoloop_owner_key_file: str = ""
    background_enabled: bool = True
    runtime_mode: str = "legacy"
    runtime_version: str = ""
    runtime_source: str = "deployment_unverified"
    runtime_poll_seconds: float = 1.0
    sandbox_enabled: bool = False
    sandbox_model_allowed_url: str = ""
    sandbox_model_max_requests: int = USER_CONFIG["sandbox_model_max_requests"]
    sandbox_font_file: str = ""
    sandbox_source_url: str = ""

    def __post_init__(self):
        if (self.runtime_mode not in {"legacy", "full"} or self.runtime_source not in {"deployment_unverified", "synthetic"}
                or not re.fullmatch(r"[A-Za-z0-9_.+-]{0,100}", self.runtime_version)
                or not 0 < self.runtime_poll_seconds <= 60):
            raise ValueError("invalid business runtime configuration")
        if self.runtime_mode == "full" and (self.sandbox_enabled or self.group_test_inventory_file or self.wecom_test_quote_enabled):
            raise ValueError("sample runtimes cannot be started in full business mode")
        if type(self.publication_links_required) is not bool:
            raise ValueError("publication_links_required must be a boolean")
        if type(self.reply_planning_enabled) is not bool:
            raise ValueError("reply_planning_enabled must be a boolean")
        if type(self.posting_compliance_enabled) is not bool or type(self.posting_reminders_enabled) is not bool:
            raise ValueError("posting switches must be booleans")
        if self.posting_reminders_enabled and not self.posting_compliance_enabled:
            raise ValueError("posting reminders require posting compliance")
        if self.wecom_group_mode not in ("", "test", "production") or not isinstance(self.wecom_group_routes_file, str):
            raise ValueError("invalid WeCom group whitelist configuration")
        if (self.group_test_inventory_file or self.posting_compliance_enabled and not self.wecom_group_mode) and (
                self.sandbox_enabled or any(not isinstance(value, str) or not 0 < len(value) <= 512 or any(
                    not character.isprintable() or character.isspace() for character in value)
                    for value in (self.posting_group_id, self.posting_account_id, self.posting_binding_id))
                or not self.posting_group_id.startswith("R:") or len(self.posting_group_id) <= 2):
            label = "CSV test inventory" if self.group_test_inventory_file else "posting compliance"
            raise ValueError(label + " requires exact WeCom group, account and binding")
        if self.posting_compliance_enabled and self.sandbox_enabled:
            raise ValueError("posting compliance cannot run in the synthetic sandbox")
        if self.group_test_inventory_file and (self.send_enabled or self.posting_reminders_enabled
                                              or self.wecom_group_mode == "production"):
            raise ValueError("CSV test inventory is preview-only by default; ordinary sends, reminders and production mode must be off")
        if type(self.wecom_test_quote_enabled) is not bool:
            raise ValueError("invalid WeCom test purchase quote switch")
        if type(self.manual_group_notice_enabled) is not bool:
            raise ValueError("invalid manual WeCom group notice switch")
        if type(self.manual_group_targeted_enabled) is not bool:
            raise ValueError("invalid manual WeCom targeted group switch")
        if type(self.automatic_group_followup_enabled) is not bool:
            raise ValueError("automatic WeCom group followup switch must be a boolean")
        if self.automatic_group_followup_enabled:
            origin = (re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/?", self.automatic_group_followup_url)
                      if isinstance(self.automatic_group_followup_url, str) else None)
            if (self.sandbox_enabled or not origin or not 1 <= int(origin[1]) <= 65535
                    or not isinstance(self.automatic_group_followup_key_file, str)
                    or not Path(self.automatic_group_followup_key_file).is_absolute()):
                raise ValueError("automatic WeCom group followups require a loopback origin and independent private key file")
        if type(self.wecom_group_native_enabled) is not bool:
            raise ValueError("invalid WeCom native group quote switch")
        if type(self.wecom_new_seller_native_enabled) is not bool:
            raise ValueError("invalid WeCom new seller quote switch")
        if self.wecom_new_seller_native_enabled and not self.wecom_group_native_enabled:
            raise ValueError("WeCom new seller quotes require the native group transport")
        if type(self.wecom_matched_native_enabled) is not bool:
            raise ValueError("invalid WeCom matched native switch")
        if self.wecom_matched_native_enabled and not self.wecom_group_native_enabled:
            raise ValueError("WeCom matched replies require the native group transport")
        if type(self.wecom_arrival_native_enabled) is not bool:
            raise ValueError("invalid WeCom arrival native switch")
        if self.wecom_arrival_native_enabled and not self.wecom_group_native_enabled:
            raise ValueError("WeCom arrivals require the native group transport")
        if type(self.wecom_correction_native_enabled) is not bool:
            raise ValueError("invalid WeCom correction native switch")
        if self.wecom_correction_native_enabled and not self.wecom_group_native_enabled:
            raise ValueError("WeCom corrections require the native group transport")
        if self.wecom_group_native_enabled:
            origin = (re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/?", self.wecom_group_native_url)
                      if isinstance(self.wecom_group_native_url, str) else None)
            if (self.sandbox_enabled or not origin or not 1 <= int(origin[1]) <= 65535
                    or not isinstance(self.wecom_group_native_key_file, str)
                    or not Path(self.wecom_group_native_key_file).is_absolute()):
                raise ValueError("WeCom native group quotes require a loopback origin and independent private key file")
        if self.wecom_test_quote_enabled:
            origin = (re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/?", self.wecom_test_quote_url)
                      if isinstance(self.wecom_test_quote_url, str) else None)
            if (self.wecom_group_mode != "test" or not self.group_test_inventory_file or self.reply_planning_enabled
                    or not origin or not 1 <= int(origin[1]) <= 65535
                    or not isinstance(self.wecom_test_quote_key_file, str) or not Path(self.wecom_test_quote_key_file).is_absolute()):
                raise ValueError("WeCom test purchase quoting requires test mode, CSV, a loopback origin and a private key file")
        if not self.scope or len(self.scope) > 100 or any(ord(char) < 32 for char in self.scope):
            raise ValueError("invalid deployment scope")
        if not 0 <= self.batch_seconds <= 3600 or not 0 <= self.aggregate_seconds <= 86400:
            raise ValueError("invalid aggregation window")
        if not 0 <= self.followup_start_hour < self.followup_end_hour <= 24:
            raise ValueError("invalid notification hours")
        if min(self.followup_daily_limit, self.unanswered_limit, self.model_max_calls) < 1:
            raise ValueError("limits must be positive")
        if not 1 <= self.request_timeout_seconds <= 120 or self.model_max_calls > 12:
            raise ValueError("invalid request budget")
        if not 128 <= self.model_max_tokens <= 16384:
            raise ValueError("invalid model output budget")
        if not 1 <= self.media_max_images <= 8 or not 1 <= self.media_max_bytes <= 10 * 1024 * 1024:
            raise ValueError("invalid media budget")
        if not 1 <= self.media_max_pixels <= 40000000:
            raise ValueError("invalid image pixel budget")
        if not 1 <= self.sandbox_model_max_requests <= 5000:
            raise ValueError("invalid sandbox model request budget")
        if self.sandbox_enabled and (self.wecom_group_mode or not self.scope.startswith("e2e") or self.feishu_enabled or self.platform_url
                                     or self.messenger_url or self.customer_service_url):
            raise ValueError("sandbox requires an e2e scope and isolated synthetic integrations")

    @classmethod
    def from_env(cls, environment=None) -> "Settings":
        """Explicit deployment environment overrides editable defaults."""
        environment = os.environ if environment is None else environment
        values = {}
        integer_fields = {"followup_daily_limit", "followup_start_hour", "followup_end_hour", "unanswered_limit",
                          "model_max_calls", "model_max_tokens", "request_timeout_seconds", "media_max_images", "media_max_bytes", "media_max_pixels", "sandbox_model_max_requests"}
        for field in cls.__dataclass_fields__:
            variable = {"autoloop_url": "AUTOLOOP_URL", "autoloop_source_key_file": "AUTOLOOP_SOURCE_KEY_FILE",
                        "autoloop_owner_key_file": "AUTOLOOP_OWNER_KEY_FILE"}.get(field, "TRADE_" + field.upper())
            if variable not in environment:
                continue
            value = environment[variable]
            if field in {"send_enabled", "reply_planning_enabled", "background_enabled", "feishu_enabled", "sandbox_enabled",
                         "publication_links_required", "posting_compliance_enabled", "posting_reminders_enabled",
                         "wecom_test_quote_enabled", "manual_group_notice_enabled", "manual_group_targeted_enabled", "wecom_group_native_enabled",
                         "automatic_group_followup_enabled",
                         "wecom_new_seller_native_enabled", "wecom_matched_native_enabled", "wecom_arrival_native_enabled",
                         "wecom_correction_native_enabled"}:
                if value.lower() not in {"true", "false", "1", "0"}:
                    raise ValueError("invalid boolean configuration: " + variable)
                value = value.lower() in {"true", "1"}
            elif field in integer_fields:
                value = int(value)
            elif field in {"batch_seconds", "aggregate_seconds", "runtime_poll_seconds"}:
                value = float(value)
            values[field] = value
        if not values.get("wecom_group_mode") and not values.get("sandbox_enabled"):
            values["wecom_group_mode"] = "production"
        return cls(**values)

    def readiness(self) -> dict:
        """Report presence only; configured endpoints still require integration acceptance."""
        return {
            "scope": self.scope,
            "platform_configured": bool(self.platform_url and self.platform_key_file),
            "recognizer_configured": bool(self.model_url and self.model_name and self.model_key_file),
            "text_model": self.model_name or None,
            "vision_model": self.vision_model_name or None,
            "image_input_configured": bool(self.media_dir and self.model_url and self.model_key_file and
                                           (self.vision_model_name or self.model_name)),
            "feishu_configured": bool(self.feishu_app_id and self.feishu_secret_file and self.feishu_chat_id and self.workbench_url),
            "feishu_enabled": self.feishu_enabled,
            "messenger_configured": bool(self.messenger_url and self.messenger_key_file),
            "automatic_group_followup_configured": bool(self.automatic_group_followup_enabled
                and self.automatic_group_followup_url and self.automatic_group_followup_key_file),
            "cloud_customer_service_configured": bool(self.customer_service_url and self.customer_service_key_file),
            "orchestrator_configured": bool(self.autoloop_url and self.autoloop_source_key_file),
            "sending_enabled": self.send_enabled,
            "reply_planning_enabled": self.reply_planning_enabled,
            "publication_links_required": self.publication_links_required,
            "batch_seconds": self.batch_seconds,
            "aggregate_seconds": self.aggregate_seconds,
        }
