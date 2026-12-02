# 接入与数据边界

## 工作台

`simulation` 在本机使用同一工作台 UI 和业务逻辑，依赖替换为内置模拟数据。`connected` 使用已有业务后端的 `/api/workbench/bridge`，联调时显式指定 `--remote-url`、`--remote-username`、`--remote-password-file`。本地管理员与操作员密码和上游凭据是不同角色，不复用。

工作台仅监听回环地址。`--data-dir`、`--port`、`--admin-password-file`、`--operator-password-file` 可分别覆盖本机默认值。`TRADE_SEND_ENABLED` 默认关闭；查货而不生成回复计划时，同时显式设置 `TRADE_REPLY_PLANNING_ENABLED=false`。

回环访问的 `connected` 工作台可通过 `--remember-login-key-file` 或 `WORKBENCH_REMEMBER_LOGIN_KEY_FILE` 指定独立私有密钥（至少 32 字节随机数据），也可在工作台数据目录中预先配置 `remember-login.key`；没有密钥时不启用。只在自己的浏览器首次登录时勾选「记住此浏览器」；记忆最多保留 30 天，不保存口令。一键登录须来自同源页面并签发新会话和 CSRF；退出或未勾选记忆的重新登录会清除当前浏览器的记忆，修改密码、角色或轮换密钥会使旧记忆失效。不得把密钥提交到 Git 或复用上游凭据。

## 企微 SCRM

首期消息通道只接企微。SCRM 使用独立来源凭据调用 `POST /api/events`，提交作用域、稳定事件 ID、接收账号、绑定、群 ID、稳定 `sender_id`、来源时间及原文。昵称只用于展示。`accepted` 或 `duplicate` 只说明事件已在后端持久交接；识别、事项、查询、发送提交和收件人可见分别核对。工作台不负责现有 SCRM 的回调转发或账号绑定。

专用验收启动器在 `.scratch/trade-group-automation/wecom_acceptance_workbench.py`。先用 `--help` 查看选项；配置后不加 `--serve` 只预检，不开始监听。持续接收只限已授权的群和启用起点之后的新文本，不指定群成员、不导入历史、不自动外发。启用求购识别需显式传入 `--purchase-model-url`、`--purchase-model-name`、`--phone-catalog-file`，并从私有文件提供 `Q13_PURCHASE_MODEL_KEY_FILE`。其他绑定和凭据文件也通过独立的私有参数提供。

仅开工作台端口时用 `--ui-only`；要复用既有验收账本还须指定 `--resume`，先核对既有库、作用域、接收账号、绑定、群、起点和样本货盘。只开页面不会接收消息；需额外获准并显式指定 `--wecom-ingress`，才在同一回环端口把 `POST /api/events` 交给同一个后端并校验独立来源凭据。库或作用域不符时停止，不另建空库，不更改 SCRM 回调或外发设置。

外部企微实现不在本仓库。需要跨仓离线回归时，将 `Q13_WECOM_SCRM_SOURCE_DIR` 指向获准检出的 `scrm106` 源码目录，然后运行 `python -m pytest -q tests/test_wecom_workbench_ingress.py`。用例注入合成回调、拦截真实网络和发送，不需要启动企微服务。真实发送及收件人验收不属于默认测试。

## 企微求购回复预览

工作台根据同一求购已核实的样本查货结果，生成「有匹配」或「无匹配」文案，并标明样本不可下单。查货失败、结果过期或权限不足不是「无匹配」，不套用该模板。引用目标只取能核实的原求购消息，来源不明时不拿其他消息替代。

在「自动化策略」中，电脑端管理员或明确配置的文案账号（`reply_admin`）可编辑两套文案；运营人员和手机端界面只读。验收启动器用 `--reply-templates` 启用，并要求显式指定 `--reply-admin-id` 及独立的 `Q13_UI_REPLY_ADMIN_KEY_FILE`。服务端按账号权限和 CSRF 校验写入，文案账号不能提交其他业务或管理变更。连接模式需要上游提供相应设置路由及写权限。保存不触发查货或发送。求购详情只提供预览；企微原生引用外发未验收，不降级为普通文本、群 @ 或转发。

## 贸易群发言合规

巡检只处理指定接收账号、绑定和群内新入站的已核实商户发言。引用认领须由企微通道提供可核对的 `wecom_posting` 证据；缺少原帖、引用或身份依据时，不猜测、不提醒。判定与运营记录处置不等于执行处罚，亦不改变求购、查货和回复预览。

`TRADE_POSTING_COMPLIANCE_ENABLED`（巡检）与 `TRADE_POSTING_REMINDERS_ENABLED`（提醒）都默认关闭。仅获准开启巡检时不外发。提醒独立于 `TRADE_SEND_ENABLED`，须单独授权且通道侧也明确允许，才可最多向同一源消息所在群提交一次固定提醒；提交不等于接收端可见。默认离线测试使用合成事件和替身；跨仓验证需另有支持相关证据及回执契约的获准 SCRM 源码，不代表真实链路验收。

## 货盘、模型与调度

`.scratch/trade-group-automation/fixtures/on-shelf-inventory.json` 是包含缺货和下架对照的合成库存，可用于样本查数。前端与平台数据沿用同一列表及详情，按数据来源标记和筛选。权限不足、查询异常和有权但无匹配分别处理。正式身份、库存和访问权限以经授权的平台适配器为准。

`middle_platform/data/phone_catalog.json` 是用于离线回归的小型合成机型目录。连接真实来源时通过 `TRADE_PHONE_CATALOG_FILE` 指向独立的获准目录。`deploy/build_phone_catalog.py` 提供本地转换，默认输出位于 Git 忽略的 `runtime/catalog/`，保留源表和生成目录在本地。

模型及其密钥文件由运行环境显式指定；连接真实模型前须确认消息可发送至该模型。独立沙箱还要求 `TRADE_SANDBOX_MODEL_ALLOWED_URL` 与 `TRADE_MODEL_URL` 完全匹配，且仅允许 HTTPS。

默认测试不启动真实调度器。需要 Autoloop 源码集成时，设置 `AUTOLOOP_TEST_REPO` 指向同一固定版本的外部检出并运行 `python -m pytest -q tests/test_autoloop_bridge.py`；测试使用临时目录、临时凭据和回环模拟后端。
