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
| 现有入站路由 | 用 `MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED=true`、`MIDDLE_PLATFORM_WECOM_INGRESS_MODE=continuous`、`MIDDLE_PLATFORM_SCOPE`、`MIDDLE_PLATFORM_WECOM_GROUP`、`MIDDLE_PLATFORM_WECOM_START_AT` 显式指定现有路由。单样本发送人和样本文本两项留空。首版沿用每个实例一个精确授权群的交接契约，不从群名、聊天记录或前端拓展路由。 |
| 工作台交接 | `MIDDLE_PLATFORM_URL` 指向接收 `/api/events` 的已核准后端，`MIDDLE_PLATFORM_WORKBENCH_URL` 设为「商户运营 AI 工作台」前端的源站（不含 `/ui` 路径）。入口缺配置时不可点击，不跳到后端简版。同端口使用获准的验收运行器时，两项填相同源站，沿用 `--resume --ui-only --wecom-ingress`。`MIDDLE_PLATFORM_API_KEY` 用现有私有启动环境注入；接收白名单须同一 scope、账号、绑定、群及运行模式。不要将密钥或真实群目录写进仓库。 |
| 外发 | 联调期间旧自动和通用外发门禁保持关闭：工作台 `TRADE_SEND_ENABLED`、`TRADE_POSTING_REMINDERS_ENABLED`、`TRADE_WECOM_TEST_QUOTE_ENABLED` 与 SCRM `MIDDLE_PLATFORM_EXECUTOR_ENABLED`、`MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED`、`MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED` 都不为联调开启。只有声明了人工外发授权且 `send_mode` 为 `live`、设备租约有效、绑定企微在线时，才用 A 人工回复。 |

顶栏「工作台在线」只表示同范围、同凭据的入站路径已观测可用，不代表某条消息已交接；企微状态独立验证实际绑定客户端。只有排队且仍符合路由和入站时间起点的文本才会在恢复时补交接，保留原时间与事件标识，不回扫历史；补同步只供查看和判定。查看 backlog 中的「待核对」，不要为清空它而回放历史或重发人工回复。

正式页面将文字、待发图片及未确认回执保留在同一浏览器配置、同一 SCRM 地址的本地存储中，按登录人员、实例和完整群路由隔离。刷新或重新登录后打开原群可读回；清除站点数据或更换浏览器不会迁移草稿。工作台状态不限制已获准的人工回复。页面会显示实际提交目标和分项结果：已提交不代表送达，未尝试的内容留在草稿，不明结果先在原群核对；刷新、断连和恢复都不会自行重发。浏览器无法安全保存提交状态时，页面不发起请求。

恢复分界以工作台最近一次连续在线观测为准。排队时间或原消息时间不晚于该分界、或此前已尝试交接的入站按 `recovery` 同步；晚到回调不会以新接收时间冒充实时事件。没有被探测或交接请求观测到的短暂中断，不能仅凭页面状态判定。

### 本机只读入口

单机受管企微试点可由启动器仅对指定实例同时设置 `SCRM_TRADE_INBOX_ENABLED=1` 和 `SCRM_TRADE_INBOX_LOCAL_READ_ONLY=1`。管理器仍打开原回环端口的裸 URL，不传账号或令牌。该模式只显示既有授权群的聊天和已缓存图像，不执行网页已读写入、发送、技术设置或历史图片补抓；其他会话仍留在原库。原生回调的设备授权不变，新回调仍按原绑定处理。回环和同源校验不是 Windows 用户身份认证；此模式仅用于获准的单机，不向局域网开放或经反向代理对外暴露。

本机只读试点沿用原工作台的认证入站及事件回执，不走新版探测，不声称具有补同步保障。必须核对同一回调、绑定、数据库、已授权群、入站起点、工作台及来源凭据；默认禁止外发与提醒，拒绝把标有恢复语义的待发记录交给旧工作台。试点模式不迁移已有数据库。用相同启动环境加 `--check-local-trade-inbox` 可先校验，不启动监听；切换前另做一致备份并保留旧启动入口。只关环境开关不等于安全回退。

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

在仓库根目录安装工作台的开发依赖后，运行 `python -m pytest -q tests/test_wecom_workbench_ingress.py`。测试使用临时数据、合成回调和进程内工作台，阻断网络连接和真实发送，不需要启动企微 SCRM。

同样在仓库根目录运行 `python -m pytest -q tests/test_scrm_trade_inbox.py tests/test_scrm_local_test_quote.py`，验证正式收件箱登录与回复，以及本机只读入口、同源与授权群范围、媒体、原工作台交接和独立机器引用门禁。测试使用临时数据库和企微替身，不代表真实群送达。

在 Orca 工作树中显式设置 `SCRM_ORCA_BROWSER_TEST=1` 后运行 `python -m pytest -q tests/test_workbench_connectivity_scrm_recovery.py`，可在临时回环实例验证正式登录页面、同群原文/图片、草稿、人工分项回执及断连恢复。该用例不启动受管实例、不发送真实群；真实图片提交、原生媒体及独立收件人读回须另行验收。

单独跑组件回归时，从本目录运行 `python -m pytest -q`。先清除当前进程的真实接入配置，使用独立的临时 `SCRM_BASE_DIR`、`SCRM_DB_PATH`、`SCRM_ENV_FILE`，并在断网环境运行，不加载在用实例配置。
## 人工群公告机器入口

`/v1/channel/wecom-manual-group-notice` 是独立的回环机器入口。`POST` 只接受一个 `group_notice` 普通文字动作，不接受任何成员、引用、私聊、命令号、客户端或 URL 字段；`GET` 读取授权状态或同一请求编号的既有原始结果，不提交新动作。本机只读收件箱继续拒绝该路径，即使启用了本机样本报价例外。

默认关闭。正式部署须另获授权并显式配置 `MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_ENABLED=true`、`MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_KEY_FILE`（绝对私有文件，32–256 个 ASCII 可见非空白字符）、`MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_GROUP`（精确 `R:…` 群）、`MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_OPERATORS`（逗号分隔、精确匹配中台认证命名空间下的操作员 ID，如 `<bridge-account>/<workbench-user>`）。独立机器凭据不同于入站、自动整改及样本报价凭据。需正常受管 WeCom 四维路由、实时绑定账号、有效的设备租约和 SCRM `send_mode=live`；无需启用自动回复或整改专用执行器。

普通群文字复用 `11029` 的 `conversation_id` 与 `content`，使用当前绑定客户端，不调用 `11082` 修改群属性。仓内未验证 `11029` 回包可证明接受或失败，默认不提供可用能力。测试只在代码注入合成回执判定器，其契约标记不是生产配置。真实成功必须另核实提供方权限、响应契约、真实机器身份/路由和独立收件方；HTTP 200、空结果或本地请求编号均不是提供方接受证明。

## 自动普通群跟进机器入口

`/v1/channel/wecom-automatic-group-followup` 是独立回环机器入口，默认关闭。部署另获授权后才设置 `MIDDLE_PLATFORM_AUTOMATIC_GROUP_FOLLOWUP_ENABLED=true`、精确授权群 `MIDDLE_PLATFORM_AUTOMATIC_GROUP_FOLLOWUP_GROUP` 和绝对私有密钥文件 `MIDDLE_PLATFORM_AUTOMATIC_GROUP_FOLLOWUP_KEY_FILE`。密钥为32–256个可见ASCII字符，与入站、旧通用执行、人工公告、人工定向、原生引用及样本入口双向隔离；自动用途关闭时仍拒绝同路径和有效同值。自动用途凭据缺失、不可读或无效仅使该用途不可用，不阻断独立正常入站。本机只读收件箱拒绝该入口；浏览器来源头、Cookie及非回环请求也被拒绝。

POST精确绑定四维路由、`kind=automatic_group_followup`、原 `action_key`、业务 `merchant_id`、完整正文及每个需求的 `demand_id/condition_version/sources`。每个source只含稳定 `event_id` 和完整已接受payload的规范SHA-256；算法为 `SHA256(b'automatic_group_followup/source-v1\x00' + json.dumps(payload,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8'))`。任何 `delivery_mode` 字段均拒绝，不把恢复交接洗成正常来源。每动作1–100个不同需求、每需求1–100个不同来源，正文最多2000字符，请求实际UTF-8 JSON最多32768字节；超限整动作拒绝，不裁剪或拆分。来源本地解析最多1MiB、32层，保留完整原文及未知字段参与摘要。

SCRM独立核对accepted/duplicate outbox、原始11041、当前绑定客户端、同一原生消息/发送人/时间及完整文本内容。末次外部在线/身份核对后，纯数据库复核所有来源及相关发送人的待交接事件，避免旧条件尾发。当前只接受 `media=[]` 的文字来源；图片返回 `automatic_followup_image_source_unverified`，等待图片来源接缝完成独立验收。只构造原群 `11029 {conversation_id,content}`，使用 `bound_only=True` 和当前绑定客户端。

GET仅带四维路由及kind时读取当前能力，再带原action_key时只读原回执；历史查询无需恢复当前来源、目标或verifier。POST相同键先比较完整原动作，变化返回409。`automatic_group_followups` 表在command前持久unknown占位，异常、中断及重启均不重复提交。`AUTOMATIC_GROUP_FOLLOWUP_RECEIPT_VERIFIER=None` 是独立默认空槽，缺正式受理合同就不提供可用能力；HTTP200或通用code=0不会成为受理证据。仅具名verifier明确核实后标submitted或failed，回执只存有限白名单标量字段，`receiver_visible` 始终为false。

隔离专项为 `python -m pytest -q tests/test_scrm_automatic_group_followup.py tests/test_scrm_manual_group_send.py`。合成验证不开放正式用途权限，不替代真实11029受理合同或独立收件人效果。

## 人工单商户原生 @ 机器入口

`/v1/channel/wecom-manual-group-targeted` 是另一个独立回环机器入口。`POST` 仅接受中台已核实的 `targeted_group_message`，绑定完整 route、认证操作员、请求编号、稳定商户、唯一原生成员/入群代次、目标版本、有限来源 proof 和正文。只在最后独立复核成功后调用 `11069`，参数为 `conversation_id`、原 `content` 和单个成员的 `at_list`；使用当前绑定客户端，禁止引用、私聊、拆条和普通文字兜底。`GET` 读取能力或原请求的持久回执，保持只读。旧公告机器路径仍拒绝任何定向字段。

默认关闭。部署另获授权后配置 `MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_ENABLED=true`、`MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_KEY_FILE`、`MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_GROUP` 和 `MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_OPERATORS`，沿用公告的精确路由和认证操作员命名空间，使用路径及内容都独立的私有机器凭据。公告、入站、通用执行及样本引用权限不能授予此入口；本机只读收件箱继续拒绝。当前受管路由、实时绑定、独立会话起点、客户端账号、设备租约及 `send_mode=live` 均须通过核对；正常本机企微连接/断连回调只维护已显式启用的定向会话，不依赖公告开关。

`MANUAL_TARGETED_READER=None` 与 `MANUAL_TARGETED_RECEIPT_VERIFIER=None` 为两个默认空槽，不复用公告的 `11029` 判定器。具名只读 reader 按[中台目标合同](../../docs/integrations.md#人工单商户原生-)返回同一完整 route、当前完整版本化技术名册和独立可 @ 许可。SCRM 只重核技术来源/版本、完整名单与许可 digest、原成员及入群代次；不调用贸易 backend，不重新计算含业务商户映射的整个目标版本。来源观测不得缺失或从本方读取时间补齐；缺名单完整性、可 @ 许可或提供方合同就不提供可用能力。

请求先持久保存原动作与 unknown 占位，再做最后技术/身份复核。相同请求编号关键字段变化返回409；中断或重启后只读原结果，不重选当前成员。即使当前 reader 或 verifier 已撤销，原请求 GET 和同键原动作仍只读既有回执。结果保存有限脱敏原始数据，只有独立的 `11069` verifier 核实受理才标 `submitted`，HTTP 200 或通用 code 不算受理，`receiver_visible` 始终为 false。正式当前名册/许可、`11069` 回包合同与独立收件人效果仍待核实；隔离合成测试不能说明已正式启用。

## 首查原生引用与有匹配组合机器入口

`/v1/channel/wecom-group-native` 为独立回环机器入口，默认关闭，本机只读收件箱拒绝访问。`first_lookup_empty` 要求 `native_quote`、空 mentions、精确四维路由、持久求购原文、实际判定版本和原动作预期 `contract={source,domain,version}`；`first_lookup_matched` 则另行授权同条 `native_mention_and_quote`，单人 @ 持久求购的买家并引用对应卖家完整原帖。各用途分别校验，不授权到货或巡检。鉴权 `GET` 只读取指定用途能力或原动作键的持久回执。入口拒绝浏览器来源头、Cookie、非回环请求和不明认证头。

另获授权后，部署侧使用 `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_ENABLED=true`、`MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_GROUP` 及绝对私有文件 `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_KEY_FILE`。群须与现有 continuous 路由完全相等；独立机器密钥为 32–256 个 ASCII 可见非空白字符，不能复用入站、通用执行、样本、人工公告或操作员凭据。当前绑定、在线客户端、设备租约、`send_mode=live`、会话起点以及本 SCRM 持久原始 `11041` 和中台已接受原文都须通过核对；未完成交接的晚到原生引用会阻止提交。

`WECOM_NATIVE_QUOTE_SENDER`、`WECOM_NATIVE_QUOTE_VERIFIER` 和 `WECOM_NATIVE_QUOTE_CONTRACT` 默认均为 `None`。具名工厂显式读取三个当前值，不把首次创建对象时的旧快照当作仍获授权。占位前和第二次来源/会话核对后、实际调用 sender 前，当前 sender/verifier 必须可用且完整合同严格等于原预期；变化或撤销时零提供方调用。真实提供方主动引用命令、源消息命名空间、请求及受理证据尚缺，缺任一项时能力和提交返回 `native_quote_provider_contract_unverified`；没有可直接开启的真实发送实现。仓内样本命令与回调材料不能替代正式合同，不猜 opcode，也不使用 HTTP 200 或通用成功码判定受理。明确合成 provider 的合同标 `synthetic`，真实可见性仍为未核实。

有匹配用途还须显式开启 `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_MATCHED_ENABLED=true`，对应中台 `TRADE_WECOM_MATCHED_NATIVE_ENABLED=true`。组合专用 `WECOM_NATIVE_MATCHED_SENDER`、`WECOM_NATIVE_MATCHED_VERIFIER`、`WECOM_NATIVE_MATCHED_CONTRACT`、`WECOM_NATIVE_MATCHED_TARGET_READER` 均默认 `None`，不复用 quote 或人工单独 @ 的槽。沿同一四字段 wire 和 action 六字段，matched decision 严格增加目标六字段及五字段稳定 proof；运输合同不混入目标 proof。target reader 使用 `{route,roster,mentions}` 技术证据，双读当前完整成员和可 @ 权限，绑定实际入群代次及中台预期 proof。两份原始 `11041` 和 accepted outbox 分别证明卖家原帖与求购买家，目标 member 必须等于持久求购 sender；晚到回复交接检查包含求购原帖，不能只检查卖家引用。中台仍负责批准业务身份、完整映射查重、白名单代次和当前条件；SCRM 不把客户端自报商户当成独立业务认证。组合原动作 GET 不重新读取当前目标，不要求恢复当前 reader/provider，结果不明或重启不换目标重提。正式组合 provider 契约尚缺时继续准确未就绪，不猜组合 opcode。

SCRM 保存一次完整动作和 unknown 占位；相同动作键变更路由、原文、正文、版本、用途或合同任一字段返回冲突，断连、异常、失败及重启都不重发。占位后发现合同变化记录 `not_sent/native_quote_contract_changed`。GET 原回执按原保存合同读回，无需重建动作、恢复旧绑定或重新装配当前提供方。回执只保留有限字段并拒绝机器密钥进入回执编号；`submitted` 仅表示由明确 verifier 核实提供方受理，不证明原群收件人可见。工作台配置、版本回看与端到端合成验收见[已核实无匹配的具名机器引用](../../docs/integrations.md#已核实无匹配的具名机器引用)。

隔离专项为 `python -m pytest -q tests/test_scrm_wecom_group_native.py tests/test_workbench_connectivity_first_lookup.py tests/test_workbench_first_lookup_ui.py`。实际 Orca 浏览器验收需显式设置 `ORCA_CONNECTIVITY_FIRST_LOOKUP_BROWSER=1` 和获准的 `ORCA_BROWSER_WORKTREE`；临时数据库、合成 provider、随机回环服务和新浏览器页在用例结束时关闭，不使用受管实例或真实群。默认浏览器用例跳过，普通断言不代替实际浏览器或真实链路验收。

### 商品帖整改独立用途

同一原生机器入口另行授权 `purpose=posting_publication_correction`，只接受一条 `native_mention_and_quote`：引用同群已持久接受的完整商品原帖，仅 @ 该帖唯一当前且可 @ 的原作者，正文逐字为「老板，这条商品帖不满足我们的要求，请重新发送。」。原作者无需业务商户映射或交易权限，违规原帖无需符合商品推荐条件；本用途不读取求购回复交接等待，也不拆条、转私聊或改普通文字发送。首查、有匹配与到货的原用途合同及商户目标要求保持独立。

默认关闭。除原生入口的独立凭据、精确群路由和设备租约外，部署须另获授权并配置 `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_CORRECTION_ENABLED=true`。`WECOM_NATIVE_CORRECTION_SENDER`、`WECOM_NATIVE_CORRECTION_VERIFIER`、`WECOM_NATIVE_CORRECTION_CONTRACT`、`WECOM_NATIVE_CORRECTION_TARGET_READER` 四个槽默认均为 `None`，由现有工厂显式注入，不复用其它用途的提供方。缺少同条原生组合协议、原消息命名空间、有限受理 verifier、当前技术名单及可 @ 许可或整改用途权限时，本用途保持未就绪。

整改 decision 精确包含 `kind/source_event_id/violation_reason/record_version/authorization/target`。kind 为上述用途，source_event_id 等于 quote.event_id，violation_reason 只取 `publication_link_missing` 或 `publication_unrelated_promotion`，record_version 为正整数。authorization 精确包含 `route_epoch/patrol_activation_id/reminder_activation_id/roster_version/membership_id/process_activation`；版本须为正整数，其余为非空合法标识，来自中台原记录和冻结授权。target 只含 `member_id/membership_id/target_epoch/target_revision/target_proof`，前三项分别等于原作者、授权入群身份和授权群代次；proof 只含 `roster_source/mentions_source/roster_digest/mentions_digest`，不接收业务 merchant 或 identity_source。原生能力、技术名单、提供方及在线探测读取后，提交前再次核对当前用途、机器身份和持久原文；SCRM 的校验不把中台授权快照当成提供方效果证明。

沿现有 `wecom_native_quotes` 表和动作键持久保存完整动作及 unknown 占位；相同键的字段变化返回冲突，中断、失败或不明后只读原回执，不更换目标或补发。有限回执保留实际 contract，`submitted` 仅表示具名 verifier 核实受理，`receiver_visible=false`；合成测试不证明正式部署或独立收件人可见。可运行 `python -m pytest -q tests/test_scrm_wecom_group_native.py` 验证独立用途、精确原帖/作者、技术代次与权限、最后撤权及回执防重。
