"""Personal-channel contracts, without performing discovery or external actions.

Available means the local contract can be exercised offline. It does not certify
a live account, vendor callback, workstation integration, delivery or receipt.
Directory queries expose raw vendor replies until their row schema is confirmed.
"""
from __future__ import annotations

from copy import deepcopy


class PersonalCapabilityError(RuntimeError):
    """Reject an unavailable channel operation before invoking its transport."""

    code = "personal_capability_unavailable"
    status = 409

    def __init__(self) -> None:
        super().__init__("个人微信能力尚未适配，请查看渠道能力说明")


_CAPABILITIES = {
    "send_text": {
        "status": "available",
        "reason": "文本 HTTP 提交契约可离线验证；接受指令不代表微信发送回执确认或客户已读。",
        "actions": ["send_text_msg"],
    },
    "receive_legacy_text": {
        "status": "available",
        "reason": "仅旧 2000 群聊、2004 私聊 protobuf 字段的文本归一化；现代 2000/2001 字段需完整样例。",
        "actions": [],
    },
    "self_echo": {
        "status": "available",
        "reason": "仅旧文本格式中明确的本人发言可归一化为 out；合成用例通过，独立自发事件格式待确认。",
        "actions": [],
    },
    "send_confirmation": {
        "status": "pending_schema",
        "reason": "缺少完整发送回执、事件数字映射及关联字段；不把 HTTP 接受结果当作发送确认。",
        "actions": [],
    },
    "friend_directory": {
        "status": "available",
        "reason": "已核验好友缓存中的微信昵称与备注；可手动刷新并按账号绑定显示，未映射客户生命周期。",
        "actions": ["get_frien_lists", "update_all_friend"],
    },
    "group_directory": {
        "status": "available",
        "reason": "已核验群目录中的群 ID、名称与备注，可手动同步显示；不代表群成员资料已同步。",
        "actions": ["get_chatroom_list", "get_chatroom_info"],
    },
    "group_member_directory": {
        "status": "available",
        "reason": "成员原始查询契约可离线验证；成员与群的归属及返回行 schema 待确认。",
        "actions": ["get_room_members", "get_group_member_contact"],
    },
    "directory_sync": {
        "status": "available",
        "reason": "仅好友昵称、备注和群名称的本地显示缓存；按微信账号和绑定隔离，不创建会话或群成员记录。",
        "actions": ["get_frien_lists", "update_all_friend", "get_chatroom_list"],
    },
    "send_image": {
        "status": "available",
        "reason": "图片 filepath/url/base64 发送契约可离线验证；真实客户端发送与回执仍待联调。",
        "actions": ["send_image_msg"],
    },
    "receive_image": {
        "status": "pending_schema",
        "reason": "图片下载指令已定义，仍缺回调到 to_user/from_user/MsgId 等精确字段映射及消息类型确认。",
        "actions": ["download_img"],
    },
    "receive_file": {
        "status": "pending_schema",
        "reason": "文件下载指令已定义，仍缺回调到 from_user/MsgId/path/attachid 等精确字段映射。",
        "actions": ["download_file"],
    },
    "send_file": {
        "status": "available",
        "reason": "文件 url/base64 发送契约可离线验证；本地文件需调用方编码，未确认 filepath 参数。",
        "actions": ["send_file_msg"],
    },
    "group_at": {
        "status": "pending_schema",
        "reason": "群内 @ 指令的群目标字段未明确；不能猜 roomId/wxid 或复用企微 @ 指令。",
        "actions": [],
    },
    "voice_download": {
        "status": "available",
        "reason": "仅提供精确 newMsgId/length/MsgId 参数的二进制下载契约，可选 mp3/wav；回调映射未确认。",
        "actions": ["download_voice"],
    },
    "voice_playback": {
        "status": "pending_schema",
        "reason": "下载可请求 mp3/wav，但语音回调定位与工作台播放接线尚缺验证，不能宣称端到端可播放。",
        "actions": ["download_voice"],
    },
    "voice_transcription": {
        "status": "disabled",
        "reason": "个人微信语音转写未实现；下载或播放不等于转写。",
        "actions": [],
    },
    "proactive_search": {
        "status": "pending_schema",
        "reason": "缺少个人微信搜索结果、候选有效期及账号归属的端到端契约；禁用企微 11052 搜索链路。",
        "actions": [],
    },
    "friend_request": {
        "status": "pending_schema",
        "reason": "缺少个人微信候选到申请参数及申请结果确认契约；禁用企微 11053/11088 链路。",
        "actions": [],
    },
    "friend_acceptance_mapping": {
        "status": "pending_schema",
        "reason": "缺少好友通过回调、请求关联和客户/会话映射 schema；不按企微 11095 或目录猜通过结果。",
        "actions": [],
    },
    "lifecycle_followup": {
        "status": "disabled",
        "reason": "个人微信客户生命周期、归属和通过映射尚未接通，跟进运营保持关闭。",
        "actions": [],
    },
    "smart_pick": {
        "status": "disabled",
        "reason": "个人微信挑货任务账号作用域、客户归属、发送状态与反馈契约尚未确认。",
        "actions": [],
    },
    "feishu_notifications": {
        "status": "disabled",
        "reason": "个人微信通知的账号授权、去重及卡片回复目标契约尚未确认，飞书转人工通知保持关闭。",
        "actions": [],
    },
    "private_message_notifications": {
        "status": "disabled",
        "reason": "个人微信私聊通知的授权目标、会话映射和去重契约尚未确认，保持关闭。",
        "actions": [],
    },
}


def personal_capabilities() -> dict:
    """Return independent display data; availability is not live acceptance."""
    return deepcopy(_CAPABILITIES)


def require_personal_capability(name: str) -> dict:
    """Return a local available contract or raise a safe fixed error first."""
    capability = _CAPABILITIES.get(name) if isinstance(name, str) else None
    if not capability or capability["status"] != "available":
        raise PersonalCapabilityError()
    return deepcopy(capability)
