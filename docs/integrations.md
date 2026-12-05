# 接入与数据边界

## 工作台

`simulation` 在本机使用同一工作台 UI 和业务逻辑，依赖替换为内置模拟数据。`connected` 使用已有业务后端的 `/api/workbench/bridge`，联调时显式指定 `--remote-url`、`--remote-username`、`--remote-password-file`。本地管理员与操作员密码和上游凭据是不同角色，不复用。

工作台仅监听回环地址。`--data-dir`、`--port`、`--admin-password-file`、`--operator-password-file` 可分别覆盖本机默认值。`TRADE_SEND_ENABLED` 默认关闭；查货而不生成回复计划时，同时显式设置 `TRADE_REPLY_PLANNING_ENABLED=false`。

回环访问的 `connected` 工作台可通过 `--remember-login-key-file` 或 `WORKBENCH_REMEMBER_LOGIN_KEY_FILE` 指定独立私有密钥（至少 32 字节随机数据），也可在工作台数据目录中预先配置 `remember-login.key`；没有密钥时不启用。只在自己的浏览器首次登录时勾选「记住此浏览器」；记忆最多保留 30 天，不保存口令。一键登录须来自同源页面并签发新会话和 CSRF；退出或未勾选记忆的重新登录会清除当前浏览器的记忆，修改密码、角色或轮换密钥会使旧记忆失效。不得把密钥提交到 Git 或复用上游凭据。

买家自助会话、当前成员复核与实际链接入口见[买家本人认证与实际生成链接](buyer-access.md)。

## 企微 SCRM

首期消息通道只接企微。SCRM 使用独立来源凭据调用 `POST /api/events`，提交作用域、稳定事件 ID、接收账号、绑定、群 ID、稳定 `sender_id`、来源时间及原文。昵称只用于展示。`accepted` 或 `duplicate` 只说明事件已在后端持久交接；识别、事项、查询、发送提交和收件人可见分别核对。工作台不负责现有 SCRM 的回调转发或账号绑定。

该 HTTP 入口按真实 Bearer 凭据区分事件来源。`TRADE_API_KEY_FILE` 仅接受 `wechat.message` 与既有交接探针；`catalog.changed`、`membership.changed` 分别需要私有 `TRADE_CATALOG_KEY_FILE`、`TRADE_MEMBERSHIP_KEY_FILE`。两种来源密钥默认未配，各需 32–256 位可见 ASCII，且与彼此及部署中的服务、操作员、模型、平台和通知凭据互异。未知凭据返回401，已认证但类型不符返回403；页面会话和载荷自报 `source/synthetic` 不授予事件发布权限。只有服务端已显式开启的隔离 sandbox 保留普通来源密钥回投合成变化事件的兼容，`full` 或合成来源标签本身不放权。事件去重、合法货盘刷新及成员变化处理仍沿用原业务合同；这些静态接线不证明真实变化源或成员同步已经验收。

专用验收启动器在 `.scratch/trade-group-automation/wecom_acceptance_workbench.py`。先用 `--help` 查看选项；配置后不加 `--serve` 只预检，不开始监听。持续接收只限已授权的群和启用起点之后的新文本，不指定群成员、不导入历史、不自动外发。启用求购识别需显式传入 `--purchase-model-url`、`--purchase-model-name`、`--phone-catalog-file`，并从私有文件提供 `Q13_PURCHASE_MODEL_KEY_FILE`。其他绑定和凭据文件也通过独立的私有参数提供。

仅开工作台端口时用 `--ui-only`；要复用既有验收账本还须指定 `--resume`，先核对既有库、作用域、接收账号、绑定、群、起点和样本货盘。只开页面不会接收消息；需额外获准并显式指定 `--wecom-ingress`，才在同一回环端口把 `POST /api/events` 交给同一个后端并校验独立来源凭据。库或作用域不符时停止，不另建空库，不更改 SCRM 回调或外发设置。

[企微 SCRM 源码组件](../integrations/scrm106/README.md) 与工作台同仓，仍独立运行。受管企微实例可单独启用[贸易群收件箱](../integrations/scrm106/README.md#贸易群收件箱)：工作台继续管理规则和任务，企微 SCRM 保留正式登录、原文、人工回复及技术执行。断连恢复的入站仍可查看和判定，不触发自动外发；真实群联调另获授权并分别验证通道提交和独立收件人读回。执行 `python -m pytest -q tests/test_wecom_workbench_ingress.py` 默认使用同仓源码；需要验证其他获准版本时，才用 `Q13_WECOM_SCRM_SOURCE_DIR` 指定其他 `scrm106` 源码目录。用例注入合成回调、拦截真实网络和发送，不需要启动企微服务。

## 会员状态同步与同动作核对

`membership.changed` 的独立机器来源只提供变化提示，不授予商户权限，也不以事件自报的状态或来源直接同步。标准 `full` 运行先通过平台身份解析器核对稳定商户，再读取具名 `membership_evidence`：完整目标 `scope/account_id/binding_id/group_id/sender_id/merchant_id`、明确 `joined/left`、`current=true`、`permission_checked=true`、`sync_allowed=true`、来源以及 `source_change.id/revision`。来源域仅接受 `synthetic/provider`，须有真实源观测时间；合成来源还须标注独立数据集。事件显式携带 `source_change` 时须与权威读回一致，没有携带则仍由权威来源确定。

仅在同一来源与完整目标内比较非负整数修订；不把不透明来源版本换算为数字，不以我方读取时间代替源观测时间，也不发明有效期。源观测不能早于原事件或已有证据，来源切换、身份换绑、旧修订与同修订冲突均待核。同一权威变化换事件包装仍复用第一批次的 `membership:<batch_id>` 动作键；占位与去重记录先持久化，再提交外部操作。排队后、实际提交前及人工重试前重读当前状态、权限、最新已知权威变更和路由启用代次；已重入、撤权、读失败或已知更新修订均不能提交旧状态。恢复不补发，重启不能作为重试许可。

同步只调用既有 `sync_membership`，保持 `remove_group_display_only=true`；不会把退群当报售，也不修改商品库存或商户权限。execute 超时、中断、未知或已提交后只核对原动作。语义适配器的 inspect 携带真实 `payload.operation`、原动作键、原 payload 和本次尝试；execute、自动核对与人工核对共用有限状态及严格关联校验。回执须对应完整目标、状态、源变更、动作键和尝试，给出安全回执编号与已核权限；`confirmed` 还须明确 `effect_verified=true`。受理不表示效果已核实，错误关联、坏结构、无权和读源失败保持未知。

「运行记录 → 动作与回执 → 会员状态同步」可查看原权威判断与提交前快照、稳定目标、源观测及不透明版本、每次安全 execute/inspect 回执和判定历史。页面读取与刷新只读，不触发来源读取、核对或重放。管理员和运营人员沿用既有核对入口，提交当前 `expected_version` 与必填原因，经会话、CSRF 和桥接校验；409 后只刷新，保留原因草稿，重新核对后须再点击。文案账号无可执行入口。

有限白名单原回执先追加至不可变审计，再更新当前动作；不保存任意提供方原文、凭据或嵌套载荷。只有同动作只读核对明确 `definitely_not_executed=true`，且提供方明确 `same_key_retry_allowed=true`、关联和当前尝试核实后，才开放原动作键的人工续办；仍须重新核对版本、原因、身份、权限与当前状态。消息的未发送证明不能授权平台同步，执行阶段回包也不能替代核对证明。

这些字段和 `/v1/trade/*` 属于本方归一化适配合同。正式提供方身份、当前成员来源及修订、读写与 inspect、目标/动作回执关联、幂等保留及允许同键重试仍需具名材料核实。默认来源凭据和正式适配器未配置时不执行；隔离合成与实际浏览器通过不代表真实同步已启用或已验收。

## 企微群白名单

### 人工群公告

运营人员在 connected 工作台的「账号与群 → 人工群消息」读取获准群与回执。正式通道只发送普通群文字，不带 @、引用或私聊目标，无需求购、商户或历史原帖。工作台只展示当前生效的正式群路由；工作台与 SCRM 独立启用、鉴权和复核，自动化关闭或处于静默窗口不影响获准人工公告。

中台默认关闭。另获部署授权后，使用 `TRADE_MANUAL_GROUP_NOTICE_ENABLED`、`TRADE_MANUAL_GROUP_NOTICE_URL`（仅 `http://127.0.0.1:<port>` 原点）及 `TRADE_MANUAL_GROUP_NOTICE_KEY_FILE`（绝对私有文件），并配置 SCRM [独立人工公告入口](../integrations/scrm106/README.md#人工群公告机器入口)。独立机器凭据不用于自动提醒、样本报价或浏览器登录。不要为人工公告开启自动发件开关。

中台和 SCRM 都在调用前保留请求与目标。回执区分未提交、通道明确拒绝、已提交但未核实收件人可见、以及待核实。刷新只读取原请求的回执；不得把中断或待核实请求换键补发。提供方 `11029` 回包、真实权限与独立收件人读回尚未核实，正式发送仍关闭；隔离测试的合成回执不代表上线能力。

### 人工单商户原生 @

同一个「人工群消息」页面按当前通道分别显示群公告和「原生 @ 一名商户」的可用性。定向消息无需求购或原帖；运营人员选择获准群、稳定商户登记 ID 和正文，页面展示入群代次、业务身份、当前完整名册、原生 @ 许可的来源及版本。重名以稳定商户 ID 区分，昵称不参与寻址。页面读取与填写不发送，客户端不能提交技术成员、`at_list`、引用或权限声明。

定向功能两端默认关闭，授权独立于公告。另获部署授权后，中台配置 `TRADE_MANUAL_GROUP_TARGETED_ENABLED`、`TRADE_MANUAL_GROUP_TARGETED_URL` 和 `TRADE_MANUAL_GROUP_TARGETED_KEY_FILE`，地址和私有文件要求与公告相同，凭据文件路径及内容均须与其它机器通道分开；SCRM 配置见[人工单商户原生 @ 机器入口](../integrations/scrm106/README.md#人工单商户原生--机器入口)。启用公告不会授予定向权限，定向缺项也不影响已独立获准的公告。自动外发关闭或处于静默窗口时，人工动作仍须通过当前正式群范围和人工授权。

标准 `middle_platform.server.create_app(..., manual_target_reader=None)` 显式装配当前技术证据来源，经现有桥接交给人工消息组合器；不在 `trade_adapters` 中增加该参数，也不从聊天档案或巡检员工名单推导权限。只读 reader 按完整四维 route 返回 `{route, roster, mentions}`：`roster` 包含 `source/current/complete/members`，当前完整成员各含 `member_id/membership_id/nickname/current/verified`；`mentions` 包含独立的 `source/current/permission_checked/members`，各项含同次名单的 `member_id/membership_id/mentionable`。当前、完整、已核实、已查权限均须严格为 true，缺目标许可不能视为可 @。名单有限、成员唯一；来源为有限 `id/domain/version/observed_at`，domain 仅 `provider/synthetic`，合成来源另含 `dataset_id`，源观测时间必须真实、有限且非未来。

业务映射由同一个已装配 backend 对完整名册逐成员解析，每轮一次 `resolve_member`，再在人工消息边界局部归一。每项须回显 `scope/group_id/wechat_id`、严格布尔 `approved` 和当前版本化 `identity_source`。已知未批准商户仍参与完整名单的重复检查；只有明确 `approved=false`、空商户 ID 且 `identity_status=unmapped` 及完整可信上下文才视为已知未映射，其他缺项或异常保持未知。先核所有已知商户唯一性，再筛选业务批准及独立可 @ 许可。技术尾读后再次核对同一 backend 的完整稳定映射投影，防止读源期间撤销批准或改换映射。

服务器签发不透明 `target_revision`，绑定完整 route、群授权代次、完整成员和入群代次、全部已知映射、唯一选择及稳定来源版本；源观测时间单独留证，正常观测时间前进不会使同一目标失效。提交前重核，目标、映射、许可或授权代次变化时拒绝旧预览；在任何占位前明确拒绝的动作可刷新后重新选择。占位后的中断或不明回执只读原请求，不换成员或动作键补发。SCRM 独立核对当前技术名单、原成员/代次和可 @ 许可，最终仅调用 `11069 {conversation_id, content, at_list:[唯一成员]}`，不改普通文字或私聊兜底。

当前正式完整名册、唯一业务映射、可 @ 权限以及 `11069` 接受/拒绝回包合同尚未核实，reader 与定向 verifier 的默认槽均为空。隔离验证使用具名合成来源和独立判定器；`submitted` 只表示该判定器核实提交，持久回执始终 `receiver_visible=false`，真实收件人效果须另行验收。可运行三份 `test_workbench_connectivity_manual_targeted.py`、`test_scrm_manual_targeted_send.py`、`test_workbench_manual_targeted_ui.py` 专项；实际 Orca 浏览器另须显式设置 `ORCA_CONNECTIVITY_TARGETED_BROWSER=1` 及获准的 `ORCA_BROWSER_WORKTREE`，使用临时库和随机回环服务，结束时关闭自建页与服务。

连接模式在「账号与群 → 群白名单」配置每个已接入群：**不启用**（默认）、**测试群**、**正式群**。运营人员可只读查看，电脑端管理员核对变更后保存。组别必须匹配部署的运行模式才生效：`TRADE_WECOM_GROUP_MODE=test` 仅测试群可处理新消息并留痕，禁止常规企微外发和来源于该群的自动业务写入；仅[测试群 CSV 首查引用](#测试群-csv-首查引用)可单独授权。`production`（默认）仅正式群生效，仍须满足对应规则、暂停控制、外发开关和通道授权。未启用或模式不匹配的入站只保留去重凭据，不存原文，不进入识别、巡查或回复计划。

部署通过 `TRADE_WECOM_GROUP_ROUTES_FILE` 指定获准接入的私有 UTF-8 JSON 文件，可在容器内使用现有的 `/run/external-catalog/` 只读挂载；测试替身可注入 `group_route_reader()`。根节点为数组，每项为 `{ "route": { "scope": "…", "account_id": "…", "binding_id": "…", "group_id": "R:…" }, "name": "…" }`。四个路由坐标必须完全匹配，一份目录内原生群 ID 不得重复，名称只用于显示。目录不可用或格式无效时不启用任何群，恢复后须重新确认；服务读到目录撤下单个群时，只撤销该群的配置。更新时用完整文件替换，不要把真实群目录提交到 Git。新增群先由接入方确认其账号、绑定、群和通道可用性，再加入目录，刷新页面并单独配置；工作台不从聊天记录或可编辑档案推断授权，不修改 SCRM 回调、绑定或通道权限。

`GET /api/workbench/wecom-group-whitelist` 读取当前模式、分类与生效状态；`PUT` 须经管理员会话和 CSRF 校验，提交当前 `expected_version`、`route_revision` 和每个候选的 `route/category`（含 `off`）。目录、模式或配置与复核时不一致须重新读取。保存只修改群范围，不打开任何业务规则，不重放历史，不发送消息。关闭、切换分组或重新启用后，旧批次和旧排队动作不会被放行；已提交动作及旧判定保留历史，不等于收到或读到。旧单群验收启动器仍只处理其固定授权范围，不能用这个界面扩大接入。

## 普通跟进与无回应自动暂停

普通跟进复用标准 full 业务入口的聚合、查货、北京时间窗口、每事项日额度、无回应计数和消息派发。当前路由的求购由首查规则接管时，不另走普通跟进。达到无回应上限后，事项真实保存为 `paused / pause_reason=no_response`；工作台显示当前次数、上限、北京时间当日占用额度、策略版本与窗口，并可直接使用现有「恢复事项」。恢复清计数、清本次暂停原因并推进本事项自动化起点，日额度和上级暂停继续生效；旧动作不因恢复重发，后续自动动作仍须新的合法来源。

标准 `middle_platform.server.create_app(settings, trade_adapters=...)` 在原服务构造后为其 messenger 装配具名普通跟进运输。仅完整 managed 群路由、`conversation_id=group_id` 且 `followup is True` 的原有文字动作使用该运输；其它发送和核对继续由原依赖处理。不使用人工群公告、定向 @、原生首查或到货用途，不伪造人工操作人。双方默认关闭，部署及正式链路验收另行授权：

| 位置 | 独立配置 |
| --- | --- |
| 中台 | `TRADE_AUTOMATIC_GROUP_FOLLOWUP_ENABLED`、`TRADE_AUTOMATIC_GROUP_FOLLOWUP_URL`、`TRADE_AUTOMATIC_GROUP_FOLLOWUP_KEY_FILE` |
| SCRM | `MIDDLE_PLATFORM_AUTOMATIC_GROUP_FOLLOWUP_ENABLED`、`MIDDLE_PLATFORM_AUTOMATIC_GROUP_FOLLOWUP_GROUP`、`MIDDLE_PLATFORM_AUTOMATIC_GROUP_FOLLOWUP_KEY_FILE` |

中台地址仅允许明确端口的 `http://127.0.0.1:<port>`，key 文件须绝对路径。`/v1/channel/wecom-automatic-group-followup` 仅接受本机机器请求、独立 key、精确四维路由和 `kind=automatic_group_followup`；与既有入站、旧 executor、人工公告、人工定向、原生和样本用途的凭据双向拒绝同路径或有效同值复用，即使自动用途关闭也不能复用。自动用途缺失、不可读或无效的独立凭据仅阻塞本用途，不阻断独立正常入站。SCRM 独立 session 核对当前绑定、在线 client 和获准群，使用独立 `automatic_group_followups` 表。正式 `AUTOMATIC_GROUP_FOLLOWUP_RECEIPT_VERIFIER` 默认 `None`，缺少时明确不提交，不把 HTTP 200、`code=0` 或本地动作键当作提供方受理证明。

POST 精确包含 `scope/account_id/binding_id/group_id/kind/action_key/merchant_id/text/entries`。每 entry 为 `demand_id/condition_version/sources`，版本须严格正整数；每 source 为 `event_id/sha256`。来源覆盖聚合中每一事项当前实际来源批次的全部事件，保留原动作键及完整 payload。摘要为完整已持久 payload 的 UTF-8 `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)`，前置 `automatic_group_followup/source-v1` 和一个 NUL 字节后计算 SHA-256。两端先拒 `delivery_mode`，不删字段或改写原文以求摘要一致。单来源完整规范字节限 1 MiB、容器深度限 32；本票只支持 `content.media=[]` 的文字，图片明确 `automatic_followup_image_source_unverified`，等待独立图片来源验收。

每动作 1–100 entries、每 entry 1–100 sources，正文最多 2000 字符，实际 POST UTF-8 JSON 最多 32768 字节。任一超限整动作明确阻塞，不截断、拆分或换键。中台检查当前原动作、条件、剩余量、来源、路由代次、窗口、pending 和上级控制；首次本地快照贯穿原有能力及来源读取，末次外部读取后在与入站共用的事务内比较纯本地快照并提交。白名单尾核只比较当前四维路由的分类及代次，控制只包含全局、当前账号及当前群；他群暂停或白名单撤销不会阻塞本群合法跟进。已接受但尚待处理的当前路由输入和无法限定路由的货盘变化会阻断旧正文，当前路由原帖、认领及订单证据变化也须重新处理；无关他群普通输入不冻结本群。SCRM 用 accepted/duplicate outbox、原 messages/raw 和当前 client 独立核来源，在最后身份 probe 后重做本地尾核，待处理输入不能被原来源证明掩盖。

两端先持久保存原动作与 `unknown` 占位再调用一次 `11029`。中断、`unknown` 或 `submitted` 后只以原键 GET 核对，不重新 POST；GET 能力仅路由与 kind，GET 原回执另带 action_key，历史读取不要求当前来源或 verifier 已恢复，仍须独立认证。回执须严格回显完整动作语义，保留有限白名单字段，始终 `receiver_visible=false`。`submitted` 只表示已核实受理，正式通道权限、正式受理合同及独立收件效果仍未验收。只有原动作成功 settle 且有明确未执行证据时，沿原 reservation 释放一次额度；矛盾的 `unknown/submitted + definitely_not_sent` 不释放。

正常事项和动作详情显示独立普通跟进用途、原动作键、同动作关联及有限受理回执；基础设置分别显示独立开关、配置缺项、适配器装配和未验收状态。读取、刷新、策略保存及恢复本身不探测或外发。专项为 `tests/test_workbench_connectivity_followup.py`、`tests/test_scrm_automatic_group_followup.py` 和 `tests/test_workbench_followup_ui.py`；设置 `CONNECTIVITY_FOLLOWUP_BROWSER=1` 使用 `tests/workbench_browser.py` 在临时库、随机回环服务和 headless Chrome 中验收真实页面，finally 回收自建浏览器与服务，不使用 Orca 或受管实例。

## 企微求购回复预览

工作台根据同一求购已核实的样本查货结果，生成「有匹配」或「无匹配」文案，并标明样本不可下单。查货失败、结果过期或权限不足不是「无匹配」，不套用该模板。引用目标只取能核实的原求购消息，来源不明时不拿其他消息替代。

在「自动化策略」中，电脑端管理员或明确配置的文案账号（`reply_admin`）可编辑两套文案；运营人员和手机端界面只读。验收启动器用 `--reply-templates` 启用，并要求显式指定 `--reply-admin-id` 及独立的 `Q13_UI_REPLY_ADMIN_KEY_FILE`。服务端按账号权限和 CSRF 校验写入，文案账号不能提交其他业务或管理变更。连接模式需要上游提供相应设置路由及写权限。保存不触发查货或发送。求购详情只提供预览；企微原生引用外发未验收，不降级为普通文本、群 @ 或转发。

## 贸易群发言合规

巡检只处理指定作用域、接收账号、绑定和群内启用后新入站的文字消息。不补发历史。引用认领须由企微通道提供可核对的 `wecom_posting` 证据；引用本群另一商户商品原帖并单独回复 `1`、`１` 或 `一` 是认领，不是成交。缺少原帖、引用或身份依据时不猜测、不提醒。

「账号与群」通过 `GET /api/workbench/wecom-patrol-members` 列出当前模式生效的群，选择后再带 `group_id` 读取该群成员；管理员以 `PUT /api/workbench/wecom-patrol-members` 提交 `route`、`roster_revision`、`expected_version`、`employee_ids`，写入须通过工作台会话和 CSRF 校验，连接模式还须通过上游桥接授权。可明确确认空员工名单，过期名单或版本须重新读取核对。名单、角色只用于巡检，不创建商户档案，也不授权求购、查货或成交。

- `posting_roster_reader(route)` 是部署侧注入的只读名单来源，须返回同一四维 `route` 和当前已核实的 `members`，每人提供 `member_id`、本次入群身份 `membership_id`、`nickname`、`current=true`、`verified=true`。昵称只展示；重入须换 `membership_id`。客户端目录或已观察发言人不能作为名单。未启用名单适配器时保留原有已认证商户巡检路径，不将未知成员默认作商户；使用适配器时，只有当前仍是已确认入群身份、未勾选员工的成员才按巡检商户处理。新加入、重入或名单来源不可用时待核。
- `posting_product_reader(route, event_id, links)` 是部署侧注入的只读链接判据，回显同一路由、原消息 `event_id`、候选 `links`，以 `status=verified_product_link` 或 `status=no_product_link` 给出经核验结论。不明链接、无法可靠解析的引用或读源失败按待核，不根据域名猜测真实性。明确缺合规商品链接或夹带无关引流的商品帖留证、不收录为本群在架；机况字段不完整或抽取失败不单独作违规。通过巡检仍须满足原有入盘来源、卖家权限与商品核验，不自动入盘。
- `posting_outbound` 在受管模式使用标准工厂构造的同一具名 `ScrmWeComGroupChannel`，不允许另注入通道替换。原有非受管离线演练保留显式 `OfflineWeComChannel`。商品帖整改只用路由完全匹配的 `native_mention_and_quote`：渠道名单中须唯一核对当前、已验证、可 `@` 的原发帖人；引用保留同群原生消息 ID、原发帖人和原文，固定正文为「老板，这条商品帖不满足我们的要求，请重新发送。」能力或证据缺失时只登记，不改发普通消息。

`TRADE_POSTING_COMPLIANCE_ENABLED`（巡检）与 `TRADE_POSTING_REMINDERS_ENABLED`（提醒）独立且都默认关闭。受管模式下二者是部署上限；白名单、读取或确认员工均不启用巡检。管理员在「账号与群 → 逐群巡检与整改提醒」通过 `GET/PUT /api/workbench/wecom-patrol-controls` 明确操作完整四维路由。写入仅接受 `route`、`expected_version`、`route_epoch`（当前授权代次 ID）、`target=patrol|reminders` 和布尔 `enabled`，启用代次、时间和操作者由服务端保存。同值保存不换代；关闭巡检同时关闭提醒，再次开启不恢复提醒。关停不读取名册或发送能力，来源临时故障也可关停。

受管巡检消息必须晚于当前进程及本群启用点；队列冻结路由、白名单代次、巡检代次、名册版本和本次入群身份。分类后重读外部证据，最终短事务核对本地代次及版本；分类期间关停、重确认或撤群后不再迟到记录违规、待办或提醒。撤群再启用后旧员工确认失效，相同员工集合重新确认也增加版本；新增或重新入群只令相应成员待核。

受管商品帖整改使用独立 `posting_publication_correction` 用途；还要求中台 `TRADE_WECOM_CORRECTION_NATIVE_ENABLED=true`、SCRM `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_CORRECTION_ENABLED=true` 以及独立的 `WECOM_NATIVE_CORRECTION_SENDER/VERIFIER/CONTRACT/TARGET_READER`。这些开关默认关闭，四槽默认 `None`。独立 native 配置或 reader 缺失时启用仍返回 `503`，保留 `patrol_native_correction_21_missing`；具名机器用途/提供方合同缺失也拒绝启用，已保存状态保持不变。合成具名合同可验证正常链路，readiness 仍列正式 `posting_publication_correction_contract` 缺项，不能据此宣称正式通道已就绪。普通发送开关、人工公告及其它原生用途不能代填该许可，整改也不要求开启 `TRADE_SEND_ENABLED`。

只对 `publication_link_missing`、`publication_unrelated_promotion` 两个确定商品违规排整改。原作者不需要业务 merchant 映射，也不要求违规商品先满足在架推荐条件；巡检身份不授予交易权限。技术 reader 只沿当前完整 roster 与 mentions 双读，目标精确五字段为 `member_id,membership_id,target_epoch,target_revision,target_proof`，proof 只有 `roster_source,mentions_source,roster_digest,mentions_digest`。普通 matched/arrival 仍要求原业务商户目标，不能省略 merchant。

提醒资格在原消息入站时冻结，只有当时巡检与独立提醒均有效且消息晚于两者起点才具备资格。后开提醒、保存、读取或重启不为旧检查追加资格；关闭再开令原代次失效。服务端 decision 精确六字段为 `kind,source_event_id,violation_reason,record_version,authorization,target`；authorization 精确保存原 `route_epoch,patrol_activation_id,reminder_activation_id,roster_version,membership_id,process_activation`。技术 target 必须等于 quote 原作者，membership 与 epoch 必须等于原授权快照。SCRM 独立复核精确持久原文、当前绑定/client、作者及可 @ 身份、独立用途与提供方合同，不读取求购引用等待条件。

中台在 `attempt` 之外完成原生能力、技术目标、巡检身份和最后可信目录外读，再以完整固定动作进入短事务；事务内只核本地来源、巡检/提醒代次、原记录未处置及版本、outer lease、暂停与进程身份。capability/technical/最后目录预检期间，正常 connected 关停、重确认、撤群及巡检误报可以先完成；释放预检后末核拒发。仅受管非 synthetic 的巡检 issue `mark_false_positive` 沿短事务原双版本 CAS，其他事项与决定保持原调度锁；POST 已进入原子提交事务后仍按原串行顺序判定。

保留 `posting-check:<event_id>` 和 `posting-reminder:<event_id>` 两个业务键，inner 原生键从固定用途、完整 route 和原业务键派生，不加入时间、代次或 client。先消费旧业务键 inner 占位；已有 submitted/failed/unknown/not_sent 不能因新哈希绕过。回调重复、并发运行或重启不重提，未知只按原动作 GET 核对。页面保留固定预览、原帖/作者、实际固定正文、四维 route、outer/inner 键、组合操作与有限回执/实际来源；submitted 不称送达。正常合批保留独立合法求购，明确违规不额外自动发送来源不明的客服答复或澄清。专项 `tests/test_workbench_connectivity_native_correction.py`、`tests/test_workbench_native_correction_ui.py`；实际本机 Chrome 用 `CONNECTIVITY_CORRECTION_BROWSER=1` 和 `tests/workbench_browser.py` 的 headless 助手，只用随机回环和临时库。

标准本机启动支持 `middle_platform.run_business.USER_CONFIG.wecom_members_config_file` 和覆盖它的 `--wecom-members-config-file`。未填写时不读取名册来源，也不猜账号、端口或文件。配置文件须为绝对路径，内容为显式有限 JSON 数组，每项有完整 `route`、`endpoint`（数字回环 HTTP 的 `/ExecCommand`）、正数 `client_id`、绝对 `registry_db` 和 `runtime_state_file`；路由须匹配当前 scope，重复路由拒绝。可选 `cache_seconds` 为0至10秒、`timeout` 大于0且不超过30秒，其余分页限制见产品模块顶部 `USER_CONFIG`。启动只校验配置，实际读取时以只读 SQLite 和运行身份验证绑定，核对11035前后账号及11040完整分页、唯一成员和原生入群时间；失败清除旧缓存。通过标准 `create_app(settings, trade_adapters={"posting_roster_reader": reader})` 装配，不导入 scratch。具名读取器的存在不等于真实访问获准；商品链接正式判据仍须独立注入并核实。

在「运行记录 → 群规巡检」可按群、稳定发言人 ID、北京时间日期筛选判定和次数。`GET /api/workbench/state` 的 `posting_compliance.violation_counts` 按 `group_id`、`sender_id`、原消息北京时间日期 `date` 汇总 `count`；重复事件、待核或误报不增次数，提醒状态不影响次数，原记录保留。人工记录处置不等于执行处罚。

默认离线测试使用合成事件、成员、链接证据和替身；具名整改通道仍缺正式提供方合同与真实成员读取实现。真实成员读取、开启外发和接收端验收须另行授权；替身回执已提交不等于收件人可见。

## 企微授权群规则与求购判定（离线）

### 本群商品原帖的显式证据复核

connected 工作台「业务中心 → 本群商品原帖」允许管理员或运营人员在电脑端点击「复核当前原帖」。`POST /api/workbench/group-product-posts/<event_id>/recheck` 仅接受当前读回的 `expected_revision`，经过工作台会话、同源、CSRF 和上游桥接；完整作用域、账号、绑定、群、卖家与原短链均取已收录原帖。版本包含原帖、证据读取/认领投影及当前白名单启用代次；过期或撤权返回409且不读取证据。读源返回后还核对原帖关联与启用代次，读取途中撤群不能产生当前可推荐结果。simulation 提示使用 connected 接入模式，文案账号不提供可执行入口。

展开、刷新和读取状态均只读；显式复核仅调用部署侧注入的 `group_product_reader(key)`，不启动识别批次、业务规则、平台执行或外发，也不新建原帖。读取器须回显完整原帖 key、来源、真实源观测时间、唯一商品关联以及从原帖起的订单历史和认领覆盖。`orders_complete=true` 还须明确给出 `orders` 数组；省略订单列表、覆盖不足、旧观测、无权、超时或关联不符均不能解释为无成交或可推荐。页面分别显示我方读取时间、源观测时间、两类覆盖及安全原因，不用查询时间代替源观测时间。

准确引用另一商户原帖并独立回复 `1/１/一` 持久记录为 `first_sale.state=claimed`，页面显示「已认领」；只有严格关联的发货事实才为 `confirmed`，两者都排除推荐并抑制新卖家提醒。正常规则与显式按钮共用 `GroupProductPosts.recheck()`，复核会检查当前完整路由下已接受但尚待处理的原生认领；身份或引用缺口不能被读取器的完整声明抹去，批次处理后证据不足也继续未知。已核实认领、待发货或发货历史不因后续读源失败、空列表或退款而消失。卖货提取待核或一帖多件仍可读取严格负向证据，但保持商品关联待核，不能因此提升为可推荐。

默认未安装正式订单历史读取器；可信原帖与商品关联、全量订单/发货/退款及认领覆盖仍需独立核实正式提供方合同。临时合成回调、替身读取和实际浏览器通过只证明本方接线与保护，不能代替真实数据源、真实群或送达验收。

`TradeService` 的群规则仅在受信路由和当前群白名单范围内处理消息；旧离线单测可注入 `group_rule_routes`。默认全规则关闭，不从工作台请求或已观察群推断授权。`GET /api/workbench/wecom-group-rules` 读取部署目录内路由的配置、启用起点和判定；管理员分别 `PUT …/settings` 保存完整参数及 `PUT …/activation` 启停一项规则，沿用会话、桥接身份及 CSRF。参数作用于当前路由；等待按原消息时间计算，启用前或起点相同的消息不回放。保存、启停、读页本身不发送、不回放。北京时间工作窗口为起点含、终点不含；`automatic_window(route, rule)` 仅用于自动提交门禁，不暂停查货、回看或人工发送。

首查每次实际运行消费当前已保存的等待参数；保存本身不更改此前已消费的依据。正常规则页和判定的 `lookup_wait` 读回实际分钟数、`settings_version`、原消息时间与到期时间；默认五分钟只用于尚未保存参数的路由。可信原生引用正文若为受控的「引用：原求购全文＋换行＋回复正文」，须和同一路由、原生消息 ID 及持久原文严格相符，才可取独立正文交给原有可售匹配核验；普通文本中的引用字样不构成引用证据。

仅在获准路由启用对应规则且适用证据、门禁均满足时，才可生成[跨日到货人工建议（06）](wecom-group-arrivals.md)；[同日到货推送（07）](wecom-group-arrivals.md#同日到货原生推送)已接通独立 `same_day_arrival` 同条原生 @ 与引用用途，默认双端关闭。[新卖家首台未成交提醒](wecom-new-seller.md)已接通独立 `new_seller` 机器用途，默认双端关闭，且须有权威入群、完整原帖、认领及订单 / 发货覆盖。仅 07 可因静默等待当日下一工作窗口；跨日转人工建议，不自动补发。首查回复和新卖家提醒分别沿用各自的静默规则。

判定以已持久接受的原生 `event_id/message_id`、发送人及发布时间为键。引用证据取自同一路由的已接受入站 `wecom_posting` 原生引用，入站时索引，毋须等待识别批次。可选只读 `group_rule_reply(event, purchase)` 须核对该回复明确提供可售且符合条件的货，回显 `event_id/target_event_id`，给出 `source` 与 `product`（明确规格、数量及 `status=available`）；无可信证据时返回空。引用携带的商品短链也只和该回复商户的已收录、重新核实的本群原帖匹配。

启用后的精确路由接管已接受的求购，但接管不证明它是原帖。原生来源不足时只保留 `unknown / purchase_source_unverified` 回看记录；不走旧平台查货或旧自动回复，也不可作为 05/06 的引用目标。起点前的消息不补判，规则外的旧查货不变。

`group_rule_catalog(route, posts)` 只读提供同一授权路由的覆盖与规格，回显 `route`、`source`、当前整秒 `observed_at`、`complete` 及按原帖事件 ID 键控的 `products`（稳定 `product_id`、所需规格及可售数量）；不从自由文本猜规格。`complete=true` 表示本次检查覆盖授权本群已收录原帖；若 03 未覆盖该路由，不可据此确认空。逐帖通过 `GroupProductPosts.recheck(event_id)` 核对当前 `recommendable` 与商品关联；`matched` 输出按原帖时间由新到旧的原帖记录（包含稳定事件/消息/商品 ID、原文、短链、理由与覆盖），同一商品不同原帖不合并；`empty` 才表示覆盖充分且确无匹配，`unknown` 不能套用无匹配文案。

05/06 在准备自动提交前调用 `service.group_rules.before_send(event_id)`，重新核对授权和同一次启用、当前身份与需求条件/最近生效求购源，并重读最新已接受的原生引用，晚到有效回复会持久保存为 `skipped`；`allowed` 还要求北京时间窗口开放。判定 `quantity` 和迟到回复 `reply_quantity` 均为当时尚需数量（目标减已完成量，没有指定数量时为 `null`）；剩余量改变则旧匹配或无匹配结果不能外发，已结束或不再需要商品的求购也不得外发。该结果仅为当时的复核，不是发送、送达或未来授权；08 可复用路由读取、启用记录与工作窗口。没有真实证据读取器、发送器或新生产调度，也不增加 SCRM 接入权限。

### 首次查货回复

同一业务运行入口在 04 判定后检查首次回复。全局允许提交、工作台未暂停且路由规则同次启用，并且已装配相应用途的通道时才可提交。判定记录同时保存 `first_reply_gate`（启用实例、工作窗口、当时门禁和对应文案）；无此记录或旧启用无实例标识不补发，判定时或逐条准备时静默也不补发。离线 `OfflineWeComChannel`（`group_rule_outbound`，无网络实现）保留原有演练能力。具名 `ScrmWeComGroupChannel` 的 `first_lookup_empty` 用途接通已核实无匹配的首次回复：原生引用该次求购，采用当前有效无匹配文案及版本，mention 列表为空。独立 `first_lookup_matched` 用途支持同条单人原生 @ 买家与卖家完整原帖引用；首次持久计划前重读本群当前可信匹配，按发布时间和原事件 ID 倒序、商品去重，最多冻结三件。判定后计划前的新帖参与选择，计划后不换帖或补齐整批。各用途独立许可，不生成收到通知或额外链接，不使用人工通道替代。每个动作在能力、目标与来源读取前后复核当前求购、条件、剩余量、晚到回复、文案和原商品可推荐证据；无匹配也重查覆盖和原帖。

07/08 可复用 `WeComGroupOutbound.native_action` 与 `attempt`：调用方以动作种类、精确路由、业务来源和目标构造稳定 `outbound_key`，从最外层事务之外调用 `attempt`；其 `prepare` 在与入站共享的写事务中校验各自业务授权及原生来源，传入 `native_action`，然后在同一事务中提交替身。能力须精确回显四维路由并显式给出 `native_quote` 或 `native_mention_and_quote`；单人 @ 要求路由名录中唯一当前、已核实、可 @ 的本群原生 ID（与指定发送人 ID 一致），只引用可不传 @ 目标。引用的事件 ID 必须由该路由和原生消息 ID 推导；调用方仍须使用可信入站或原帖补齐并核对发送人、原文。占位在提交前独立持久化；中断或不明回执不重试。替身回执须回显完整动作语义和路由，且提供有限格式的回执 ID；只保留可核对字段。群规则回看可见 `first_reply` 的未发、失败、待核实或已提交状态与独立动作；已提交不是已送达。本契约仅用合成数据验证。

### 已核实无匹配的具名机器引用

标准 `create_app(settings, trade_adapters=...)` 工厂在显式配置后装配上述具名通道，不要求预构造 service，不接受同时注入另一个 `group_rule_outbound` 或 `posting_outbound`。默认关闭，配置、保存和读取页面均不会发送；巡检控制页可只读核实整改能力。部署侧配置如下，启用与受管实例更新须另行授权：

有匹配组合另外要求中台 `TRADE_WECOM_MATCHED_NATIVE_ENABLED=true`、SCRM `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_MATCHED_ENABLED=true`。标准工厂显式接收 `native_target_reader`，构造时传给通道，并与 `TradeService` 使用同一实际 backend 和 clock；不借人工群发送的操作员授权。reader 沿人工定向的本方 `{route, roster, mentions}` 只读技术证据合同，完整名单逐成员通过同一 backend 做两轮严格业务映射，已知但未批准的重复映射也阻断。两次技术读取、排序后的两轮映射须稳定；只更新观测时间或名单顺序不改变目标。买家本人必须仍有批准业务映射和唯一当前可 @ 成员，卖家原帖作者可与买家不同。最后查货读取后仍核对完整目标，并在最后目标 / 业务读取后只读比较本地原帖、不可变来源、08稳定商品证据及相关已接受潜在认领，避免以新的外部重查循环互相遮掉变化。时间前进或仅刷新证据观测时间不视为商品变化；新到准确引用 `1` 或引用无法排除原帖的认领文字保守拒发，不自行写成成交。已核实无引用与已核实其它商品原帖引用不作为当前商品原帖认领；现有 SCRM 对裸 `1` 得到的 `unavailable` 不等于已核实无引用。

组合沿原四字段 wire 与六字段 action，只在 matched decision 加 `target={merchant_id,member_id,membership_id,target_epoch,target_revision,target_proof}`，proof 含 `roster_source,mentions_source,identity_source,roster_digest,mentions_digest`。运输 `contract` 独立保存。SCRM 的 `WECOM_NATIVE_MATCHED_SENDER/VERIFIER/CONTRACT/TARGET_READER` 默认均为 `None`；单独 quote、人工单独 @ 或其他用途成功不能提供组合许可。SCRM 独立复核当前技术成员、入群代次和可 @ 权限，并把目标绑定同路由已持久接受的求购原生 sender，同时核卖家原帖全文和求购晚到引用交接。SCRM 技术 reader 不替代中台业务身份与白名单代次核对。

正常规则页按冻结次序读回求购、商品/卖家原帖、买家/原生成员、实际正文及版本、用途、来源和有限回执。未建动作的冻结项显示 `plan_not_completed`；逐件 submitted/failed/unknown 分别保留。重启或不明只对原动作 GET，不重新读目标后 POST，也不补发整批。正式组合请求、消息命名空间、提供方受理 verifier、当前成员来源和独立收件可见性仍须另行核实；合成合同不会变成正式已就绪。隔离专项为 `tests/test_workbench_connectivity_matched_native_reply.py` 与 `tests/test_workbench_matched_native_reply_ui.py`；实际 Orca 浏览器用显式 `ORCA_CONNECTIVITY_MATCHED_REPLY_BROWSER=1` 和已核实的 `ORCA_BROWSER_WORKTREE`，使用临时库、随机回环和 finally 清理。

| 端 | 配置 | 约束 |
| --- | --- | --- |
| 工作台中台 | `TRADE_WECOM_GROUP_NATIVE_ENABLED=true`、`TRADE_WECOM_GROUP_NATIVE_URL`、`TRADE_WECOM_GROUP_NATIVE_KEY_FILE` | 仅 `http://127.0.0.1:<端口>` 源站和绝对私有密钥文件；保留 `full` 对 sandbox、CSV 与样本通道的禁用。全局外发及路由规则仍独立控制。 |
| 同机 SCRM | `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_ENABLED=true`、`MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_GROUP`、`MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_KEY_FILE` | 精确同一 continuous 四维路由、有效设备租约、当前绑定/客户端及 `send_mode=live`；本机只读模式拒绝此入口。 |

两端使用同一份独立的 32–256 个 ASCII 可见非空白字符机器密钥，与入站、通用执行、样本、人工公告和操作员密钥分离。`/v1/channel/wecom-group-native` 拒绝浏览器请求；鉴权 `GET` 读取精确路由/用途/操作能力，或用原 `action_key` 读取持久回执。首查 `POST` 接受 `purpose=first_lookup_empty`、`decision.kind=empty`、`operation=native_quote`、空 mentions、精确求购事件/原生消息/发送人/全文以及实际条件、等待参数和文案版本。请求还必须携带原动作的完整 `contract={source,domain,version}`，不能以 POST 时的新合同替换已授权合同。SCRM 再核对持久原始 `11041`、已接受入站、当前会话起点与尚待交接的晚到引用，不用请求正文替代原文依据。此用途不授权新卖家、到货、巡检或同条 @ 加引用。

新卖家在同一运输边界上使用独立 `purpose=decision.kind=new_seller`，额外要求中台 `TRADE_WECOM_NEW_SELLER_NATIVE_ENABLED=true` 和 SCRM `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED=true`，两项默认关闭。严格 decision 绑定当前触发帖、稳定卖家、真实入群代次、首帖、实际自然日、已保存窗口、参数 / 文案版本及有限证据修订；SCRM 另核对首帖与触发帖同一原生发送人和真实自然日。标准 `trade_adapters.new_seller_reader` 接入独立入群、原帖、认领及订单来源，缺项不推断为无成交，已核实认领只抑制而不称成交。完整只读合同、同群卖家名额和不补发规则见[新卖家提醒](wecom-new-seller.md)。两用途的 GET 能力和缓存分别核对，原键回执 GET 不因用途或提供方撤销而重建动作。

同日到货另用 `purpose=decision.kind=same_day_arrival`，要求中台 `TRADE_WECOM_ARRIVAL_NATIVE_ENABLED=true` 和 SCRM `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_ARRIVAL_ENABLED=true`。SCRM 独立四槽 `WECOM_NATIVE_ARRIVAL_SENDER/VERIFIER/CONTRACT/TARGET_READER` 默认均为 `None`；首查组合和其它用途不能代填。decision 精确六字段为 `{kind,purchase_event_id,arrival_event_id,condition_version,reply_text_version,target}`，不自报首查 settings_version；其它完整业务依据保存在中台计划及逐件 identity 中。SCRM 分别复核原求购、首次归因新帖及所选引用帖，买家目标绑定持久求购原 sender，且求购早于归因新帖、两者及当前时间同一北京时间日期；引用帖可以不同于归因帖。最终纯数据库检查紧邻 sender，核三来源及 pending 引用。业务沿用 `purchase_followup`，静默仅在其余资格完整时等待，计划冻结后不换帖、换键或补发。完整配置、文案版本、逐件回看和重启规则见[同日到货原生推送](wecom-group-arrivals.md#同日到货原生推送)。readiness 的 `same_day_arrival_contract` 和 `arrival_target_reader` 独立观测，合成合同仍显示正式合同缺项。

SCRM 的 `WECOM_NATIVE_QUOTE_SENDER`、`WECOM_NATIVE_QUOTE_VERIFIER` 和 `WECOM_NATIVE_QUOTE_CONTRACT` 默认均缺失；仓内尚未核实真实主动引用命令、源消息命名空间和受理合同，能力及提交因此安全拒绝。具名工厂显式读取三个当前值，在占位前以及第二次来源/会话核对后、调用 sender 之前，要求当前 sender/verifier 可用且合同三字段均等于原预期；撤销或变化时零提供方调用。禁止猜测命令号或把 HTTP 200、通用 `code=0` 当作受理。明确注入的合成 provider 只验证本方链路；回看显示 `synthetic` 来源及版本，正式合同缺项和 `live=not_verified` 继续保留。

中台在事务外独立保存完整预期动作的 unknown 占位，随后与入站共用写事务准备和复核；准备的原文、正文、版本或用途改变即不提交。SCRM 同样先持久占位，未知结果不再 POST；占位后的合同变化持久记录 `not_sent/native_quote_contract_changed`，原键改变合同同样冲突。中台遇到硬中断、丢回执、重启或绑定/文案/合同变化，只用原键与原动作 GET 核对既有结果，不重建或补发；原回执保留保存时的合同，即使当前提供方已撤销也可按原动作核回。页面可展开原引用、实际正文与版本、有限脱敏回执及通道合同；`submitted` 显示「已提交 · 未核实送达」，独立收件人可见性始终不由本方回执代证。

## 同版隔离交付与真实验收

工作台、中台、SCRM与实际适配器分别记录固定源码和资源身份；`deploy/prepare.py` 的中台构建清单不包含SCRM组件，Compose模板也不代表完整connected/SCRM同版部署。各能力的正常入口、实际配置消费、独立用途、合成回执与正式缺项见[24能力矩阵](../.scratch/workbench-feature-connectivity/evidence/24-capability-matrix.md)。图片业务06保留阻塞，不能以SCRM人工图片显示替代。

数据保留演练使用同一非空业务、管理和SCRM三个数据库副本，沿旧版→最终版→旧版→最终版运行；停写者后分别做SQLite一致快照，回退继续用升级后的原路径，不恢复旧快照、删除新记录或改用空库。原事件/动作/request、attempt、unknown、来源/合同和配置分别核对，不能只以启动成功代替数据保留。

[25真实验收模板](../.scratch/workbench-feature-connectivity/evidence/25-live-acceptance-template.md) 按普通文字、单@、引用、同条组合及平台写分别记录新来源→判定→动作→通道有限回执→独立收件人或权威效果读回。模板及合成submitted均不授权部署、启用真实规则、读取正式凭据/数据或真实外发；当前运行实例与本次源码交付分别判断。

## 货盘、模型与调度

### 平台查询与原链接核验回执

标准 `full` 查货、真实 `TradeRecognizer` 的只读查货工具、卖家关联及买家结果重查使用本方归一化查询合同。普通买家查询保持 `all_authorized`：实际 `group_id`、`seller_id` 为空，查看者来自受信业务上下文；`preferred_group_id` 只决定优先排序与本群小计。卖家关联、报售复核和原链接解析仍显式限制卖家与群。模型只能提交查询条件或原文已有链接，不能指定查看者、群或卖家。打开已有结果时按实际查看者重新鉴权，并保留该结果原条件。

适配器须明确返回 `products` 数组、`permission_checked=true`、`complete=true`，以及 `query_evidence` 中与本次实际参数完全一致的 `query`、可信 `source` 和完整 `coverage`。来源包含稳定 ID、`sample` / `synthetic` / `provider` 域，以及真实源版本或源观测时间；样本与合成域还须有库存数据集 ID。完整分页、全部机型分支及显式条件事实均须核实。合法完整空数组才是 `empty`；缺列表、权限、来源、覆盖、条件事实、未完成分页、分支失败或范围冲突都保留 `unknown`，不能套用无匹配文案。普通查询的数量不可靠仍可保留已知匹配，但不显示精确台数。

`query_receipt` 记录本方实际条件、主体、范围、查询时间和已核实来源。页面显示实际来源域，不依缺省标志把合成库存称为平台库存；源观测时间缺失时保留 `null`，我方查询时间不代替源观测时间，也不据此虚构有效期。当前详情与运行链路可查看回执；不可变审计按条件或关联版本及安全回执构造稳定身份，后续修正、完整空集、价格冲突和重启不会覆盖已经保存的不同查询事实。

原商品或合集只调用原链接解析器，核对原样链接、完整且唯一的原集合商品 ID、实际查看者、卖家、群、权限、在售状态、来源版本和 `reference_collection` 覆盖。缺项或解析未知时保留原消息待核，不降级为相似商品搜索。合法演练的 `example.local` 显示引用由既有适配器同步映射原链接证据；不会放宽其他来源的原链接绑定。

`identity_mapping.basis=adapter_approved_mapping` 仅说明本次适配器批准了受信发送人与商户的映射，不证明正式身份认证。身份审定数据集与商品库存数据集分别属于各自来源，不能据库存数据集 ID 判定身份集相等。语义客户端的 `/v1/trade/*` 是本仓库约定，正式提供方、原生跳转地址及买家身份登录仍须按独立接入任务核实；合成回执不代表真实平台或真实群已验收，也不会开启外发或部署。

### 测试群 CSV 首查引用

`TRADE_GROUP_TEST_INVENTORY_FILE` 指向本机私有 UTF-8 CSV，配合 `TRADE_WECOM_GROUP_MODE=test` 和同一白名单内的 `TRADE_POSTING_GROUP_ID`、`TRADE_POSTING_ACCOUNT_ID`、`TRADE_POSTING_BINDING_ID` 使用。CSV 只核实此群工作台已经收录的商品原帖：按原短链和稳定卖家 ID 对照，排除已被合规引用认领和不可售的商品，最多保留最新三个不同商品。必填列 `short_link,merchant_id,product_id,model,quantity,status`，可选 `brand,memory,capacity,condition,color,price`。`available` 需要正整数数量，`off_shelf`、`out_of_stock`、`pending_shipment`、`shipped` 数量填零；CSV 不产生真实订单或成交证据。缺行、读表异常、证据不足或库存未知不可当作无匹配。

默认预览，不外发。只有在独立获准的本机测试部署中才同时配置：

| 服务 | 专用配置 | 边界 |
| --- | --- | --- |
| 工作台中台 | `TRADE_WECOM_TEST_QUOTE_ENABLED=true`、`TRADE_WECOM_TEST_QUOTE_URL`、`TRADE_WECOM_TEST_QUOTE_KEY_FILE` | URL 只接受 SCRM 的 `http://127.0.0.1:<端口>` 源站；`TRADE_SEND_ENABLED`、`TRADE_POSTING_REMINDERS_ENABLED`、`TRADE_REPLY_PLANNING_ENABLED` 均为 `false`。 |
| 同机 SCRM | `MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED=true`、`MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP`、`MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE` | 群须与现有 continuous 收件组完全相等；原生入站证据开启，旧外发执行器和巡检提醒保持关闭。不改回调、绑定或接收端口。 |

两端从绝对路径读同一份独立机器密钥，不复用入站、通用执行或工作台登录密钥。授权目录先核对固定测试群，管理员再在「群白名单」选择测试群，随后在「自动化策略 → 企微授权群规则」从现在开启「求购等待与查货」。默认等待 5 分钟且可调；有已核实的真人货源回复时跳过。到期及提交时都须在北京时间工作窗口内。发送前重新核对身份、群授权及启用批次、暂停状态、求购条件、库存和已收到的引用回复。重启前的求购、收件超过 30 秒、到期超过 60 秒、已识别的断连补同步都不补发。

已核实有匹配／无匹配都只在此群原生引用这条求购一次，带固定样本声明，不 @、不转发，不发普通文本兜底。SCRM 复核租约、绑定、实时客户端资料、时效和原始 `11041`，只用 `server_id` 作为 `11068` 的引用 `message_id`。工作台「首次结果回复 / 回执」保留预览与真实提交记录；两端先占位再提交，不重试超时或不明回执。`submitted` 只是通道应答，不等同已送达。离线回归用合成入站、临时 CSV 和替身微灵；运行中的真实渠道及接收端仍须单独验收。

`.scratch/trade-group-automation/fixtures/on-shelf-inventory.json` 是包含缺货和下架对照的合成库存，可用于样本查数。前端与平台数据沿用同一列表及详情，按数据来源标记和筛选。权限不足、查询异常和有权但无匹配分别处理。正式身份、库存和访问权限以经授权的平台适配器为准。

### 本机 JSON 样本求购演练

[本机工作台适配工具](../.scratch/workbench-main-switch/README.md) 可在原已核对的单群测试实例上，使用指纹固定的 JSON 样本库存和独立审定的测试身份；启动、查询及发送前读取当前原生群成员，入群代次改变或来源不可核实时拒绝授权。它不将模拟商品伪造成群商品原帖，也不创建真实商品链接、订单或成交。

管理员自动登录只在私有部署中显式打开，并限制回环和同源页面导航；普通工作台默认认证不变。SCRM 网页免登录只读，测试自动引用通过独立机器凭据调用专用接口。只处理本次启动后新入站，仍核对原生消息、工作窗口、白名单、同次启用、暂停和一次提交；历史、不明或失败结果不补发。所需路径、绑定、群和凭据不写入仓库，运行工具默认预检或计划，不会按仓库默认值命中某个真实实例。

`middle_platform/data/phone_catalog.json` 是用于离线回归的小型合成机型目录。连接真实来源时通过 `TRADE_PHONE_CATALOG_FILE` 指向独立的获准目录。`deploy/build_phone_catalog.py` 提供本地转换，默认输出位于 Git 忽略的 `runtime/catalog/`，保留源表和生成目录在本地。

模型及其密钥文件由运行环境显式指定；连接真实模型前须确认消息可发送至该模型。独立沙箱还要求 `TRADE_SANDBOX_MODEL_ALLOWED_URL` 与 `TRADE_MODEL_URL` 完全匹配，且仅允许 HTTPS。

默认测试不启动真实调度器。需要 Autoloop 源码集成时，设置 `AUTOLOOP_TEST_REPO` 指向同一固定版本的外部检出并运行 `python -m pytest -q tests/test_autoloop_bridge.py`；测试使用临时目录、临时凭据和回环模拟后端。
