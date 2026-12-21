# 允许多群独立跟踪原帖及成交播报

Status: ready-for-human

同一订单在两个有原帖的群各引用一次，未发帖的群不播报。按群独立计时、限频、记账，关闭后不回放旧帖。

## Comments

- 本地实现：移除只取首个激活群的配置、商品帖入口和轮询逻辑。按群保持激活批次、锁和去重键；旧激活仅在原白名单外发和原激活同时有效时迁移。
- 离线验证：`tests/test_sale_configuration.py`、`tests/test_sale_configuration_ui.py`、`tests/test_sale_announcements.py` 覆盖双入口共享启停及版本、跨群相同订单的不同原帖和计时、无帖群、停用重启与未明确回执。
- 验收使用合成订单和消息通道。待获准联调时逐群核查实际开关、原帖、提交和收件端回执。
