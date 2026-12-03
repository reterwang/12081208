"""Transfer authorized workbench media through explicit internal descriptors."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import stat

from scrm_personal_events import personal_conversation_parts
from scrm_personal_wechat import PersonalWeChatClient, PersonalWeChatError


def send_local_personal_media(
    client: PersonalWeChatClient, *, account_wxid: str, recipient_wxid: str,
    file_path: str | Path, media_type: str, allowed_root: str | Path,
    max_bytes: int = 16 * 1024 * 1024,
) -> dict:
    """Upload one bounded image/file inside the allowed root, without retry."""
    if not isinstance(media_type, str) or media_type not in {"image", "file"}:
        raise PersonalWeChatError("个人微信本地媒体只支持图片或文件")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise PersonalWeChatError("个人微信本地媒体大小限制无效")
    try:
        root = Path(allowed_root).resolve(strict=True)
        supplied = Path(file_path)
        resolved = (supplied if supplied.is_absolute() else root / supplied).resolve(strict=True)
        if not root.is_dir() or not resolved.is_relative_to(root) or not resolved.is_file():
            raise PersonalWeChatError("个人微信本地媒体文件不在允许的目录内或不是文件")
        with resolved.open("rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode):
                raise PersonalWeChatError("个人微信本地媒体不是普通文件")
            if not 0 < metadata.st_size <= max_bytes:
                raise PersonalWeChatError("个人微信本地媒体文件为空或过大")
            if resolved.resolve(strict=True) != resolved or not os.path.samestat(metadata, resolved.stat()):
                raise PersonalWeChatError("个人微信本地媒体文件已变化，请重新选择")
            content = source.read(max_bytes + 1)
        if not content or len(content) > max_bytes:
            raise PersonalWeChatError("个人微信本地媒体文件为空或过大")
    except (OSError, RuntimeError, TypeError, ValueError):
        raise PersonalWeChatError("个人微信本地媒体读取失败，未发送") from None
    sender = client.send_image if media_type == "image" else client.send_file
    return sender(
        account_wxid=account_wxid, recipient_wxid=recipient_wxid,
        base64_data=base64.b64encode(content).decode("ascii"),
    )


def download_personal_media(
    client: PersonalWeChatClient, *, account_wxid: str, conversation_id: str, descriptor: dict,
) -> bytes:
    """Download an authorized internal descriptor, without mapping raw events.

    Callers verify database message ownership. This boundary verifies canonical
    conversation ownership and, for images, both participant identities.
    """
    parts = personal_conversation_parts(conversation_id)
    if parts is None or parts[0] != account_wxid:
        raise PersonalWeChatError("个人微信媒体会话不属于当前账号")
    if not isinstance(descriptor, dict) or not {"media_type", "data"}.issubset(descriptor) or not set(descriptor).issubset({"media_type", "data", "audio_format"}):
        raise PersonalWeChatError("个人微信媒体描述格式不受支持")
    media_type = descriptor["media_type"]
    data = descriptor["data"]
    audio_format = descriptor.get("audio_format", "")
    if not isinstance(media_type, str) or media_type not in {"image", "file", "video", "voice"} or not isinstance(data, dict):
        raise PersonalWeChatError("个人微信媒体类型或参数无效")
    if not isinstance(audio_format, str) or audio_format not in {"", "mp3", "wav"} or (audio_format and media_type != "voice"):
        raise PersonalWeChatError("个人微信媒体语音格式无效")
    if media_type == "image":
        source, target = data.get("from_user"), data.get("to_user")
        account, peer, _is_group = parts
        if not isinstance(source, str) or not isinstance(target, str) or source == target or {source, target} != {account, peer}:
            raise PersonalWeChatError("个人微信图片参与账号与会话不一致")
    return client.download_media(
        account_wxid=account_wxid, media_type=media_type, data=dict(data), audio_format=audio_format,
    )
