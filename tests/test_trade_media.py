"""Synthetic images exercise scoped visual input without network or credentials."""
import base64
import hashlib
import io
import json
from pathlib import Path
import stat
from types import SimpleNamespace

from PIL import Image
import pytest

from middle_platform.contracts import IntegrationUnavailable
from middle_platform.media import ScopedImageResolver
from middle_platform.recognition import ControlledRecognizer, TOOLS


class ModelEndpoint:
    def __init__(self, responses=None):
        self.responses = iter(responses if responses is not None else [self.response()])
        self.requests = []

    @staticmethod
    def response(*, finish_reason="tool_calls", function="finish", arguments=None):
        return {"choices": [{"finish_reason": finish_reason, "message": {"role": "assistant", "content": None,
            "tool_calls": [{"id": "synthetic-call", "type": "function", "function": {
                "name": function, "arguments": json.dumps(arguments if arguments is not None else {
                    "intents": [{"intent": "buy", "filters": {"model": "iPhone 14", "capacity": "256G", "price_max": 2500}, "quantity": 5}],
                }),
            }}]}}]}

    def request(self, method, path, body):
        assert method == "POST" and path == "/chat/completions"
        self.requests.append(json.loads(json.dumps(body)))
        return next(self.responses)


def image_bytes(image_format="PNG", size=(32, 24)):
    output = io.BytesIO()
    with Image.new("RGB", size, color=(20, 60, 200)) as image:
        image.save(output, format=image_format)
    return output.getvalue()


def staged_image(root, *, raw=None, image_format="PNG", scope="synthetic", mime_type=None):
    raw = image_bytes(image_format) if raw is None else raw
    mime_type = mime_type or ("image/png" if image_format == "PNG" else "image/jpeg")
    digest = hashlib.sha256(raw).hexdigest()
    directory = root / scope
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (digest + (".png" if mime_type == "image/png" else ".jpg"))
    path.write_bytes(raw)
    return {"type": "image", "reference": "sha256:" + digest, "mime_type": mime_type}, path, raw


def message(descriptor, identity="source-image-1"):
    return {"message_id": identity, "text": "synthetic image evidence", "media": [descriptor]}


@pytest.mark.parametrize("image_format,mime_type", [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_visual_request_preserves_exact_image_bytes_mime_and_source(tmp_path, image_format, mime_type):
    descriptor, _path, raw = staged_image(tmp_path, image_format=image_format)
    messages = [message(descriptor)]
    context = {"merchant_id": "synthetic-merchant"}
    endpoint = ModelEndpoint()
    recognizer = ControlledRecognizer(endpoint, "text-model", media_resolver=ScopedImageResolver(tmp_path, "synthetic"), vision_model="vision-model")
    result = recognizer.recognize(messages, context)
    request = endpoint.requests[0]
    assert result["intents"][0]["quantity"] == 5
    assert request["model"] == "vision-model"
    assert request["tools"] == TOOLS and request["tool_choice"] == "required"
    assert request["stream"] is False and request["max_tokens"] == 8192
    assert "thinking" not in request and "temperature" not in request
    parts = request["messages"][1]["content"]
    assert json.loads(parts[0]["text"]) == {"messages": messages, "context": context}
    assert json.loads(parts[1]["text"]) == {"source_message_id": "source-image-1", "image_reference": descriptor["reference"]}
    prefix, encoded = parts[2]["image_url"]["url"].split(",", 1)
    assert prefix == "data:" + mime_type + ";base64"
    assert base64.b64decode(encoded, validate=True) == raw
    assert encoded not in parts[0]["text"]
    assert recognizer.last_response_metadata == [{"model": "vision-model", "call_index": 1, "finish_reason": "tool_calls"}]


def test_mixed_batch_binds_each_image_to_its_source_and_default_model(tmp_path):
    first, _path, first_raw = staged_image(tmp_path)
    second, _path, second_raw = staged_image(tmp_path, image_format="JPEG")
    endpoint = ModelEndpoint()
    messages = [{"message_id": "text", "text": "the next two images are synthetic"}, message(first, "first"), message(second, "second")]
    ControlledRecognizer(endpoint, "shared-model", media_resolver=ScopedImageResolver(tmp_path, "synthetic")).recognize(messages, {})
    request = endpoint.requests[0]
    assert request["model"] == "shared-model"
    parts = request["messages"][1]["content"]
    assert [json.loads(parts[index]["text"])["source_message_id"] for index in (1, 3)] == ["first", "second"]
    assert [base64.b64decode(parts[index]["image_url"]["url"].split(",", 1)[1]) for index in (2, 4)] == [first_raw, second_raw]


def test_text_only_preserves_string_protocol_and_never_resolves_urls_or_paths():
    class ForbiddenResolver:
        def resolve(self, messages):
            raise AssertionError("message text must never trigger image resolution")

    messages = [{"text": "https://example.invalid/image.png C:\\private\\image.jpg", "media": []}]
    endpoint = ModelEndpoint()
    ControlledRecognizer(endpoint, "text-model", vision_model="vision-model", media_resolver=ForbiddenResolver()).recognize(messages, {})
    assert endpoint.requests[0]["model"] == "text-model"
    assert json.loads(endpoint.requests[0]["messages"][1]["content"]) == {"messages": messages, "context": {}}


@pytest.mark.parametrize("media", [[{"type": "image", "reference": "unresolved"}], {"reference": "not-a-list"}, "invalid"])
def test_unconfigured_or_invalid_media_fails_before_model_request(media):
    endpoint = ModelEndpoint()
    with pytest.raises(IntegrationUnavailable):
        ControlledRecognizer(endpoint, "text-model").recognize([{"text": "", "media": media}], {})
    assert endpoint.requests == []


@pytest.mark.parametrize("parts", [[], [{"type": "text", "text": "not visual evidence"}]])
def test_empty_or_text_only_resolver_cannot_silently_drop_images(tmp_path, parts):
    class EmptyResolver:
        def resolve(self, messages):
            return parts

    descriptor, _path, _raw = staged_image(tmp_path)
    endpoint = ModelEndpoint()
    with pytest.raises(IntegrationUnavailable, match="every image"):
        ControlledRecognizer(endpoint, "model", media_resolver=EmptyResolver()).recognize([message(descriptor)], {})
    assert endpoint.requests == []


@pytest.mark.parametrize("changes", [
    {"reference": "../../outside.png"}, {"reference": "https://example.invalid/image.png"},
    {"reference": "file:///C:/private/image.png"}, {"reference": "sha256:" + "g" * 64},
    {"type": "file"}, {"mime_type": "image/gif"}, {"mime_type": []}, {"url": "https://example.invalid/image.png"},
    {"path": "C:\\private\\image.png"}, {"data": "base64-image"},
])
def test_untrusted_or_extended_descriptors_are_rejected_before_file_read(tmp_path, monkeypatch, changes):
    descriptor = {"type": "image", "reference": "sha256:" + "a" * 64, "mime_type": "image/png", **changes}
    resolver = ScopedImageResolver(tmp_path, "synthetic")
    monkeypatch.setattr(resolver, "_read", lambda candidate: pytest.fail("unsupported descriptors must not read files"))
    with pytest.raises(IntegrationUnavailable):
        resolver.resolve([message(descriptor)])


@pytest.mark.parametrize("identity", [None, "", 123, "x" * 1001])
def test_images_require_bounded_source_message_identity(tmp_path, identity):
    descriptor, _path, _raw = staged_image(tmp_path)
    with pytest.raises(IntegrationUnavailable, match="source message"):
        ScopedImageResolver(tmp_path, "synthetic").resolve([message(descriptor, identity)])


def test_missing_file_and_different_scope_cannot_supply_visual_evidence(tmp_path):
    descriptor, _path, _raw = staged_image(tmp_path, scope="other-scope")
    with pytest.raises(IntegrationUnavailable, match="unavailable"):
        ScopedImageResolver(tmp_path, "synthetic").resolve([message(descriptor)])


@pytest.mark.parametrize("scope", ["..", "../other", "a/b", "a\\b", "C:other", "a.", "NUL", "CON.txt"])
def test_scope_cannot_escape_or_alias_a_windows_directory(tmp_path, scope):
    with pytest.raises(ValueError, match="scope"):
        ScopedImageResolver(tmp_path, scope)


def test_symlink_image_and_scope_are_rejected(tmp_path):
    descriptor, original, _raw = staged_image(tmp_path, scope="outside")
    scoped = tmp_path / "synthetic"
    scoped.mkdir()
    linked_image = scoped / original.name
    try:
        linked_image.symlink_to(original)
    except OSError as exc:
        pytest.skip("symlink creation is unavailable: " + type(exc).__name__)
    with pytest.raises(IntegrationUnavailable, match="links or reparse"):
        ScopedImageResolver(tmp_path, "synthetic").resolve([message(descriptor)])
    linked_scope = tmp_path / "linked-scope"
    linked_scope.symlink_to(original.parent, target_is_directory=True)
    with pytest.raises(IntegrationUnavailable, match="links or reparse"):
        ScopedImageResolver(tmp_path, "linked-scope").resolve([message(descriptor)])


@pytest.mark.parametrize("component", ["root", "scope", "file"])
@pytest.mark.parametrize("mode,attributes", [(stat.S_IFREG, 0x400), (stat.S_IFLNK, 0)])
def test_symlink_and_windows_reparse_attributes_are_rejected_in_every_component(tmp_path, monkeypatch, component, mode, attributes):
    descriptor, original, _raw = staged_image(tmp_path)
    linked = {"root": tmp_path, "scope": original.parent, "file": original}[component]
    real_lstat = Path.lstat

    def lstat(path):
        information = real_lstat(path)
        if path == linked:
            return SimpleNamespace(st_mode=mode, st_file_attributes=attributes)
        return information

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(IntegrationUnavailable, match="links or reparse"):
        ScopedImageResolver(tmp_path, "synthetic").resolve([message(descriptor)])


def test_replaced_image_fails_sha256_check(tmp_path):
    descriptor, path, _raw = staged_image(tmp_path)
    path.write_bytes(image_bytes(size=(24, 32)))
    with pytest.raises(IntegrationUnavailable, match="SHA-256"):
        ScopedImageResolver(tmp_path, "synthetic").resolve([message(descriptor)])


def test_image_changed_after_preflight_is_rejected_before_model_request(tmp_path, monkeypatch):
    descriptor, path, _raw = staged_image(tmp_path)
    replacement = path.with_name("replacement.png")
    replacement.write_bytes(image_bytes(size=(8, 8)))
    resolver = ScopedImageResolver(tmp_path, "synthetic")
    checked_stat = resolver._checked_stat
    checked = []

    def replace_after_preflight(candidate):
        information = checked_stat(candidate)
        if not checked:
            checked.append(True)
            replacement.replace(path)
        return information

    monkeypatch.setattr(resolver, "_checked_stat", replace_after_preflight)
    endpoint = ModelEndpoint()
    with pytest.raises(IntegrationUnavailable, match="changed"):
        ControlledRecognizer(endpoint, "model", media_resolver=resolver).recognize([message(descriptor)], {})
    assert endpoint.requests == []


@pytest.mark.parametrize("raw,mime_type", [(b"", "image/png"), (b"not an image", "image/png"), (image_bytes("JPEG"), "image/png"),
                                         (image_bytes()[:-12], "image/png"), (image_bytes("JPEG")[:-12], "image/jpeg")])
def test_invalid_truncated_and_mislabeled_images_fail_closed(tmp_path, raw, mime_type):
    descriptor, _path, _raw = staged_image(tmp_path, raw=raw, mime_type=mime_type)
    endpoint = ModelEndpoint()
    with pytest.raises(IntegrationUnavailable):
        ControlledRecognizer(endpoint, "model", media_resolver=ScopedImageResolver(tmp_path, "synthetic")).recognize([message(descriptor)], {})
    assert endpoint.requests == []


def test_one_invalid_image_blocks_the_whole_mixed_batch(tmp_path):
    good, _path, _raw = staged_image(tmp_path)
    bad, _path, _raw = staged_image(tmp_path, raw=b"synthetic broken image")
    endpoint = ModelEndpoint()
    with pytest.raises(IntegrationUnavailable, match="decoded"):
        ControlledRecognizer(endpoint, "model", media_resolver=ScopedImageResolver(tmp_path, "synthetic")).recognize(
            [message(good, "good"), message(bad, "bad")], {})
    assert endpoint.requests == []


def test_animated_png_is_rejected_without_unbounded_frame_decoding(tmp_path):
    output = io.BytesIO()
    with Image.new("RGB", (8, 8), "red") as first, Image.new("RGB", (8, 8), "blue") as second:
        first.save(output, format="PNG", save_all=True, append_images=[second])
    descriptor, _path, _raw = staged_image(tmp_path, raw=output.getvalue())
    with pytest.raises(IntegrationUnavailable, match="static"):
        ScopedImageResolver(tmp_path, "synthetic").resolve([message(descriptor)])


def test_image_bytes_pixels_and_batch_count_are_bounded(tmp_path):
    descriptor, _path, raw = staged_image(tmp_path)
    for limits, error in (({"max_bytes": len(raw) - 1}, "byte size"), ({"max_pixels": 32 * 24 - 1}, "pixel count"), ({"max_images": 1}, "count")):
        messages = [message(descriptor)] if "max_images" not in limits else [message(descriptor, "first"), message(descriptor, "second")]
        with pytest.raises(IntegrationUnavailable, match=error):
            ScopedImageResolver(tmp_path, "synthetic", **limits).resolve(messages)
    assert len(ScopedImageResolver(tmp_path, "synthetic", max_bytes=len(raw), max_pixels=32 * 24).resolve([message(descriptor)])) == 2


@pytest.mark.parametrize("finish_reason", ["length", "content_filter", "error", None, "function_call"])
def test_incomplete_or_filtered_model_response_cannot_execute_any_tool(finish_reason):
    endpoint = ModelEndpoint([ModelEndpoint.response(finish_reason=finish_reason, function="query_goods", arguments={"filters": {}})])
    recognizer = ControlledRecognizer(endpoint, "offline-model")
    with pytest.raises(IntegrationUnavailable, match="incomplete or filtered"):
        recognizer.recognize([], {}, {"query_goods": lambda filters: pytest.fail("incomplete responses cannot execute tools")})
    assert recognizer.last_response_metadata[0]["finish_reason"] == finish_reason


def test_legacy_test_response_without_finish_reason_remains_compatible():
    response = ModelEndpoint.response()
    del response["choices"][0]["finish_reason"]
    assert ControlledRecognizer(ModelEndpoint([response]), "offline-model").recognize([], {})["intents"][0]["intent"] == "buy"


@pytest.mark.parametrize("finish_reason", [{"synthetic_private_field": "must not be retained"}, "private-response-" * 1000, []])
def test_unsupported_finish_reason_cannot_retain_provider_response_material(finish_reason):
    recognizer = ControlledRecognizer(ModelEndpoint([ModelEndpoint.response(finish_reason=finish_reason)]), "offline-model")
    with pytest.raises(IntegrationUnavailable, match="incomplete or filtered"):
        recognizer.recognize([], {})
    assert recognizer.last_response_metadata == [{"model": "offline-model", "call_index": 1, "finish_reason": "invalid"}]


@pytest.mark.parametrize("max_tokens", [127, 16385, True, 8192.0, "8192", None])
def test_invalid_token_budget_is_rejected_before_model_request(max_tokens):
    endpoint = ModelEndpoint()
    with pytest.raises(ValueError, match="token budget"):
        ControlledRecognizer(endpoint, "offline-model", max_tokens=max_tokens)
    assert endpoint.requests == []


@pytest.mark.parametrize("max_tokens", [128, 16384])
def test_configured_token_budget_and_sanitized_usage_are_visible(max_tokens):
    response = ModelEndpoint.response()
    response["usage"] = {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125,
                         "input_details": {"synthetic_private_field": "must not be retained"}, "provider_extra": "discarded"}
    endpoint = ModelEndpoint([response])
    recognizer = ControlledRecognizer(endpoint, "offline-model", max_tokens=max_tokens)
    recognizer.recognize([], {})
    assert endpoint.requests[0]["max_tokens"] == max_tokens
    assert recognizer.last_response_metadata[0]["usage"] == {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125}


def test_invalid_usage_values_are_discarded_instead_of_copied():
    response = ModelEndpoint.response()
    response["usage"] = {"prompt_tokens": True, "completion_tokens": -1, "total_tokens": "125", "raw_response": "discarded"}
    recognizer = ControlledRecognizer(ModelEndpoint([response]), "offline-model")
    recognizer.recognize([], {})
    assert "usage" not in recognizer.last_response_metadata[0]


def test_visual_tool_rounds_retain_model_budget_and_whitelist(tmp_path):
    descriptor, _path, _raw = staged_image(tmp_path)
    responses = [ModelEndpoint.response(function="delete_goods", arguments={"product_ids": ["forged"]}), ModelEndpoint.response()]
    endpoint = ModelEndpoint(responses)
    recognizer = ControlledRecognizer(endpoint, "text-model", max_calls=2, vision_model="vision-model", media_resolver=ScopedImageResolver(tmp_path, "synthetic"))
    recognizer.recognize([message(descriptor)], {}, {"delete_goods": lambda **arguments: pytest.fail("model cannot write")})
    assert len(endpoint.requests) == 2
    assert all(request["model"] == "vision-model" for request in endpoint.requests)
    assert "rejected" in endpoint.requests[1]["messages"][-1]["content"]
    endpoint = ModelEndpoint([ModelEndpoint.response(function="list_demands", arguments={})])
    with pytest.raises(IntegrationUnavailable, match="budget"):
        ControlledRecognizer(endpoint, "model", max_calls=1, media_resolver=ScopedImageResolver(tmp_path, "synthetic")).recognize([message(descriptor)], {})
