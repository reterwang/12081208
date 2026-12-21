# 企微 SCRM 源码组件

本目录从上游「企微全自动化运营-scrm系统新」的 `main` 提交 `9aaca94ce897d3f46e3b988f9576bb9f1c3ba3db` 下的 `scrm106/` 按清单导入。源码运行版本由 `scrm_source_release.json` 记录（`1.0.106`）。该文件里的历史构建来源不是本次导入提交。

## 导入范围

- 初次导入保留企微主程序、工作台接入适配、账号管理、启动器、依赖模块、数据库结构、依赖声明和选定的离线回归。后续新增按实例启用的贸易群收件箱，见下节。
- 不导入旧工作台、上游 Git 历史、可选服务、部署配置、安装包、运行数据或凭据文件。同仓不改变两端独立运行、发布和回滚的边界；本目录不是可直接替换在用客户端的安装包。
- 共享快照仅在 `wecom_customer_service_demo.py`、`scrm_client_auth.py` 和 `scrm_high_intent_adapters.py` 清理了环境专用默认值：历史群名单与资源标识不随源码导入，内网地址用不可用的 `.invalid` 占位。本机回环默认值、鉴权及显式群名单的校验逻辑不变。快照不提供生产配置；恢复真实接入、尤其是源码锁定的默认值，须另行核对与授权。

## 贸易群收件箱

在单独维护的企微实例启用 A 版收件箱后，业务人员从原 SCRM 登录入口进入 `/dashboard`，按群查看本地历史、图片和可核对引用，并向当前获准群人工回复。技术设置与商户运营工作台有独立入口；规则、文案、任务时点和分配仍归工作台。独立客服和个微实例默认不启用，也不改变其原流程。

**启用前**：先核对部署授权、Git 提交、现有实例及数据备份。工作台后端先更新到支持认证交接探测和补同步标记的版本。SCRM 运行目录须包含本目录的 Python 模块、数据库结构和 `trade_inbox_assets/`；不要把仓库源码当成现用客户端的安装更新包，也不要直接运行或替换在用实例。依赖沿用 `requirements.txt`。

| 配置 | 约束 |
| --- | --- |
| 实例模式 | 在已核对的实例 `customer_service_config.json` 设 `trade_inbox_enabled: true`，保持 `messaging_channel` 为 `wecom`。`SCRM_TRADE_INBOX_ENABLED=1` 只用于单个隔离进程的启动覆盖，不设置为账号管理器的全局变量。 |
| 登录与设备 | 启用现有正式登录及设备租约，复用该实例原配的账号管理器绑定、`SCRM_BINDING_ID`、`SCRM_WELING_USER_ID`、`SCRM_CLIENT_STATE_FILE` 与原回调。不要手填或复用另一绑定的 Client ID。保留原数据目录和数据库；缺少可核对的绑定时不显示其他群。 |
| 现有入站路由 | 用 `MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED=true`、`MIDDLE_PLATFORM_WECOM_INGRESS_MODE=continuous`、`MIDDLE_PLATFORM_SCOPE`、`MIDDLE_PLATFORM_WECOM_GROUP`、`MIDDLE_PLATFORM_WECOM_START_AT` 显式指定现有路由。单样本发送人和样本文本两项留空。保留原群；要从工作台管理多群收件，另须满足下述原生接入条件。 |
| 工作台交接 | `MIDDLE_PLATFORM_URL` 指向接收 `/api/events` 的已核准后端，`MIDDLE_PLATFORM_WORKBENCH_URL` 设为「商户运营 AI 工作台」前端的源站（不含 `/ui` 路径）。入口缺配置时不可点击，不跳到后端简版。同端口使用获准的验收运行器时，两项填相同源站，沿用 `--resume --ui-only --wecom-ingress`。`MIDDLE_PLATFORM_API_KEY` 用现有私有启动环境注入；接收白名单须同一 scope、账号、绑定、群及运行模式。不要将密钥或真实群目录写进仓库。 |
| 外发 | 联调期间旧自动和通用外发门禁保持关闭：工作台 `TRADE_SEND_ENABLED`、`TRADE_POSTING_REMINDERS_ENABLED`、`TRADE_WECOM_TEST_QUOTE_ENABLED` 与 SCRM `MIDDLE_PLATFORM_EXECUTOR_ENABLED`、`MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED`、`MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED` 都不为联调开启。只有声明了人工外发授权且 `send_mode` 为 `live`、设备租约有效、绑定企微在线时，才用 A 人工回复。 |

顶栏「工作台在线」只表示同范围、同凭据的入站路径已观测可用，不代表某条消息已交接；企微状态独立验证实际绑定客户端。只有排队且仍符合路由和入站时间起点的文本才会在恢复时补交接，保留原时间与事件标识，不回扫历史；补同步只供查看和判定。查看 backlog 中的「待核对」，不要为清空它而回放历史或重发人工回复。

### 工作台管理多群收件

仅在获准的受管部署中一次性启用[原生群接入](../../docs/integrations.md#受管原生群接入)：工作台后端显式设置 `native_group_onboarding: true`，SCRM 在上述 `continuous` 配置上显式设置 `MIDDLE_PLATFORM_WECOM_NATIVE_ONBOARDING=true`。两端须支持 `scrm.onboarding.v1`，来源凭据、作用域、账号、绑定和原生目录均须可核实。`local_main_inbox.py` 会过滤父进程的 `MIDDLE_PLATFORM_*`，使用该启动器时须核对目标实例 `customer_service_config.json` 中的布尔值 `"MIDDLE_PLATFORM_WECOM_NATIVE_ONBOARDING": true`，不能只设父进程变量。单样本、未启用或旧版实例不会自动切换。

此后只在工作台选择群。不要把新群追加到 `MIDDLE_PLATFORM_WECOM_GROUP` 或客服、挑货的 `group_whitelist`；原群的人工收件、样本和发送授权不随之扩大。每条合格的本机 `11041` 新文本先由 SCRM 携来源凭据向 `/api/events` 提交路由、发件人和时间预检，不含原文。只有回显一致、返回有效接管批次且身份为 `non_employee` 或 `review` 时才排队交接，待核不等于获批。未选群、预检失败或断连时不回退到旧自动处理；已排队的重试和重启恢复标为补同步，不补发历史。

### 本机只读入口

单机受管企微试点可由启动器仅对指定实例同时设置 `SCRM_TRADE_INBOX_ENABLED=1` 和 `SCRM_TRADE_INBOX_LOCAL_READ_ONLY=1`。管理器仍打开原回环端口的裸 URL，不传账号或令牌。该模式只显示既有授权群的聊天和已缓存图像，不执行网页已读写入、发送、技术设置或历史图片补抓；其他会话仍留在原库。原生回调的设备授权不变，新回调仍按原绑定处理。回环和同源校验不是 Windows 用户身份认证；此模式仅用于获准的单机，不向局域网开放或经反向代理对外暴露。

未启用原生群接入时，本机只读试点沿用原工作台的认证入站及事件回执，不走新版探测，不声称具有补同步保障。必须核对同一回调、绑定、数据库、已授权群、入站起点、工作台及来源凭据；默认禁止外发与提醒，拒绝把标有恢复语义的待发记录交给旧工作台。试点模式不迁移已有数据库。用相同启动环境加 `--check-local-trade-inbox` 可先校验，不启动监听；切换前另做一致备份并保留旧启动入口。只关环境开关不等于安全回退。

单独获准测试求购引用回复时，才在上述原实例额外启用 `SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE=1`，并配置 `MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED=true`、同一个授权群和独立的 `MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE`。网页仍只读；唯一机器接口为 `POST /v1/channel/wecom-test-purchase-quote`，拒绝浏览器请求和不明确的认证头。发送前重核绑定、当前客户端资料、原生入站及一次提交记录，其他执行器与提醒仍关闭。原生 `11035` 同步资料回包若未回显 `type`，须有严格整数或字符串 `200` 的成功码；显式类型、客户端、账号及错误状态仍核对。超时、不明和已失败记录不自动重试。完整本机适配与合成验证见[本机工作台工具](../../.scratch/workbench-main-switch/README.md)。

### 真实群验收与回退

1. 先通过离线联验。整理同版 SCRM 和工作台提交、现有实例、数据目录、回调读回和一条精确群路由；获准后才按既有流程更新。确认试验人员、时段和允许的图文，保持自动外发关闭。
2. 请一位群成员发约定的新文本和图片。在原企微客户端、回调记录和 A 页面核对群、发件人、原时间和图文，按同一原生消息或入站事件标识到工作台读回文本。图片只验 SCRM，不声称已同步到工作台。
3. 操作员通过 A 向原群手工回复预先核准的文本和图片，脱敏记录提交结果、目标群和对应标识。请另一位群成员从真实企微客户端核对原群实际可见且仅收到一次；提交记录、本地回显不替代独立读回。
4. 发现版本、绑定、群或数据不符，工作台未读回、出现自动动作、通道提交不明或另一位成员未确认时停止，不重发、不切群、不重绑、不回放。断连、重启和反例在合成环境验证，不故意打断在用服务。记录仅完成的阶段，真实链路未走通不签收为可用。
5. 回退由维护人员另行批准：先停止受管实例的接收和外发，核对实际进程与监听端口，不以界面提示代替读回；保留原数据及待同步记录，不动共享回调。先核对待同步项，再决定何时回退工作台后端，不让不识别补同步标记的旧版消费这些记录。**关闭收件箱开关不等于安全回退**：旧运行模式会重新启动旧调度器。在原快照可保持旧任务停跑、已独立核对登录、库及回调之前，保持受管实例停止，不清队列或补发消息。

## 群消息引用证据

普通文本回调没有 `quote` 字段，且 `reply_conversation_id` 仅回显当前授权群时，不把该字段当成引用。实际引用仍须核对同群已接收的原消息；有引用提示但无法核实，或单独回复「1」（含「１」「一」）却没有引用证据，仍标为证据不足。

## 离线验证

`POST /v1/channel/wecom-test-purchase-quote` 是单独启用、仅同机机器凭据可用的测试群入口，不使用通用 `/v1/channel/send`。配置与验收范围见[测试群 CSV 首查引用](../../docs/integrations.md#测试群-csv-首查引用)。在验证当前微灵构建支持原生引用并获准联调前保持关闭；请求回执不证明收件人可见。

该入口调用 `scrm_wecom_quote_mention.py` 的组合能力：`11068` 引用回复获可信提交应答后，再以 `11069` 单独 @ 原消息作者。每一步重新核对既有授权与来源，分别持久记录状态；引用未确认则不 @，第二步未完成保留 `partial`，不重发或自动补发历史消息。工作台分别展示两步结果；此处的能力不扩展人工收件箱、其他发送器或群范围。

求购回复可由工作台管理员按群配置是否 @ 原求购人。新请求显式发送布尔字段 `mention_author`：`false` 只引用，`true` 先原生引用 `11068`、可信提交后再原生单人 @ `11069`，正文固定「请查看上面的回复。」。缺字段的新请求沿用既有双段默认；已有记录按原指纹与持久结果返回，不补发旧艾特。只采用已核对入站的稳定原作者 ID，每步独立占位与重核，不支持前端任意人员或群发。组合回执回显 `operation=native_quote_then_mention`、`mention_member_ids` 和 `steps.quote/mention`，各步仅保存受限同步诊断；部分完成不自动补发。`inspect` 即使核实了引用回传，也不推断 @ 成功，不触发补 @，并保留原 `submission` 与分步结果。部署组件时需包含 `scrm_wecom_quote_mention.py` 和同版工作台，不能只替换入口文件。旧只引用记录与回传核对继续兼容。

S03 商品帖缺链接整改在同一专用入口接收成组的 `quote_enabled`、`mention_enabled`、`mention_text`，引用正文沿用 `text`。两开、仅引用、仅艾特、全关均有明确逐段结果；关闭段为 `not_sent/configured_disabled`。这组字段只允许缺链接场景，原路由、原帖、原作者、当前客户端、独立密钥和时效核验保持生效。S04 保留固定双段，变量和人工补艾特尚未接入。工作台与协议完整接缝见[公共计划合同](../../.scratch/group-reply-configuration/reply-plan-contract.md)。

在仓库根目录安装工作台的开发依赖后，运行 `python -m pytest -q tests/test_wecom_workbench_ingress.py`。测试使用临时数据、合成回调和进程内工作台，阻断网络连接和真实发送，不需要启动企微 SCRM。

同样在仓库根目录运行 `python -m pytest -q tests/test_scrm_trade_inbox.py tests/test_scrm_local_test_quote.py`，验证正式收件箱登录与回复，以及本机只读入口、同源与授权群范围、媒体、原工作台交接和独立机器引用门禁。测试使用临时数据库和企微替身，不代表真实群送达。

单独跑组件回归时，从本目录运行 `python -m pytest -q`。先清除当前进程的真实接入配置，使用独立的临时 `SCRM_BASE_DIR`、`SCRM_DB_PATH`、`SCRM_ENV_FILE`，并在断网环境运行，不加载在用实例配置。
