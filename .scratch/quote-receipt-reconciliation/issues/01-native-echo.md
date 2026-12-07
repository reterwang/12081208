# 同步结果不明时关联可靠的原生引用发送回传

Status: ready-for-agent

Implementation: complete; independently verified locally; runtime deployment pending separate authorization.

允许范围：专用测试引用执行器、工作台回执核对与展示、受管源码中的本地样本适配器、离线合成测试及相应说明。

验收：原同步 unknown 保留；唯一可信回传使展示变为 local_echo_confirmed；错误路由、引用、正文、历史/重放、歧义和缺失证据不确认；重复、并发、重启及过期核对均不发消息；旧版只返回原回执的服务可继续兼容；receiver_visible 和 recipient_read 始终为 false。

交付：独立工作树的最小修复及本地 Git 提交。运行实例、真实聊天、凭据和数据库不在修改范围。

## Comments

2026-12-07：Sol 独立审查 Terra 的 SCRM 变更，修正供应商内部 `data.event_type` 与外层消息类型的区别；工作台核对、展示和本地样本运行器已接通。最终测试及限制见 `../validation.md`。原真实记录仅作只读核对，未写入本工单，也未重发或部署。
