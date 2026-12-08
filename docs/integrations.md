# 接入与数据边界

## 工作台

`simulation` 在本机使用同一工作台 UI 和业务逻辑，依赖替换为内置模拟数据。`connected` 使用已有业务后端的 `/api/workbench/bridge`，联调时显式指定 `--remote-url`、`--remote-username`、`--remote-password-file`。本地管理员与操作员密码和上游凭据是不同角色，不复用。

工作台仅监听回环地址。`--data-dir`、`--port`、`--admin-password-file`、`--operator-password-file` 可分别覆盖本机默认值。`TRADE_SEND_ENABLED` 默认关闭；查货而不生成回复计划时，同时显式设置 `TRADE_REPLY_PLANNING_ENABLED=false`。

回环访问的 `connected` 工作台可通过 `--remember-login-key-file` 或 `WORKBENCH_REMEMBER_LOGIN_KEY_FILE` 指定独立私有密钥（至少 32 字节随机数据），也可在工作台数据目录中预先配置 `remember-login.key`；没有密钥时不启用。只在自己的浏览器首次登录时勾选「记住此浏览器」；记忆最多保留 30 天，不保存口令。一键登录须来自同源页面并签发新会话和 CSRF；退出或未勾选记忆的重新登录会清除当前浏览器的记忆，修改密码、角色或轮换密钥会使旧记忆失效。不得把密钥提交到 Git 或复用上游凭据。

## 企微 SCRM

首期消息通道只接企微。SCRM 使用独立来源凭据调用 `POST /api/events`，提交作用域、稳定事件 ID、接收账号、绑定、群 ID、稳定 `sender_id`、来源时间及原文。昵称只用于展示。`accepted` 或 `duplicate` 只说明事件已在后端持久交接；识别、事项、查询、发送提交和收件人可见分别核对。工作台不负责现有 SCRM 的回调转发或账号绑定。

专用验收启动器在 `.scratch/trade-group-automation/wecom_acceptance_workbench.py`。先用 `--help` 查看选项；配置后不加 `--serve` 只预检，不开始监听。持续接收只限已授权的群和启用起点之后的新文本，不指定群成员、不导入历史、不自动外发。启用求购识别需显式传入 `--purchase-model-url`、`--purchase-model-name`、`--phone-catalog-file`，并从私有文件提供 `Q13_PURCHASE_MODEL_KEY_FILE`。其他绑定和凭据文件也通过独立的私有参数提供。

仅开工作台端口时用 `--ui-only`；要复用既有验收账本还须指定 `--resume`，先核对既有库、作用域、接收账号、绑定、群、起点和样本货盘。只开页面不会接收消息；需额外获准并显式指定 `--wecom-ingress`，才在同一回环端口把 `POST /api/events` 交给同一个后端并校验独立来源凭据。库或作用域不符时停止，不另建空库，不更改 SCRM 回调或外发设置。

[企微 SCRM 源码组件](../integrations/scrm106/README.md) 与工作台同仓，仍独立运行。受管企微实例可单独启用[贸易群收件箱](../integrations/scrm106/README.md#贸易群收件箱)：工作台继续管理规则和任务，企微 SCRM 保留正式登录、原文、人工回复及技术执行。断连恢复的入站仍可查看和判定，不触发自动外发；真实群联调另获授权并分别验证通道提交和独立收件人读回。执行 `python -m pytest -q tests/test_wecom_workbench_ingress.py` 默认使用同仓源码；需要验证其他获准版本时，才用 `Q13_WECOM_SCRM_SOURCE_DIR` 指定其他 `scrm106` 源码目录。用例注入合成回调、拦截真实网络和发送，不需要启动企微服务。

## 企微群白名单

连接模式在「账号与群 → 群白名单」配置每个已接入群：**不启用**（默认）、**测试群**、**正式群**。运营人员可只读查看，电脑端管理员核对变更后保存。组别必须匹配部署的运行模式才生效：`TRADE_WECOM_GROUP_MODE=test` 仅测试群可处理新消息并留痕，禁止常规企微外发和来源于该群的自动业务写入；仅[测试群 CSV 首查引用](#测试群-csv-首查引用)可单独授权。`production`（默认）仅正式群生效，仍须满足对应规则、暂停控制、外发开关和通道授权。未启用或模式不匹配的入站只保留去重凭据，不存原文，不进入识别、巡查或回复计划。

部署通过 `TRADE_WECOM_GROUP_ROUTES_FILE` 指定获准接入的私有 UTF-8 JSON 文件，可在容器内使用现有的 `/run/external-catalog/` 只读挂载；测试替身可注入 `group_route_reader()`。根节点为数组，每项为 `{ "route": { "scope": "…", "account_id": "…", "binding_id": "…", "group_id": "R:…" }, "name": "…" }`。四个路由坐标必须完全匹配，一份目录内原生群 ID 不得重复，名称只用于显示。目录不可用或格式无效时不启用任何群，恢复后须重新确认；服务读到目录撤下单个群时，只撤销该群的配置。更新时用完整文件替换，不要把真实群目录提交到 Git。新增群先由接入方确认其账号、绑定、群和通道可用性，再加入目录，刷新页面并单独配置；工作台不从聊天记录或可编辑档案推断授权，不修改 SCRM 回调、绑定或通道权限。

`GET /api/workbench/wecom-group-whitelist` 读取当前模式、分类与生效状态；`PUT` 须经管理员会话和 CSRF 校验，提交当前 `expected_version`、`route_revision` 和每个候选的 `route/category`（含 `off`）。目录、模式或配置与复核时不一致须重新读取。保存只修改群范围，不打开任何业务规则，不重放历史，不发送消息。关闭、切换分组或重新启用后，旧批次和旧排队动作不会被放行；已提交动作及旧判定保留历史，不等于收到或读到。旧单群验收启动器仍只处理其固定授权范围，不能用这个界面扩大接入。

## 企微求购回复预览

工作台根据同一求购已核实的样本查货结果，生成「有匹配」或「无匹配」文案，并标明样本不可下单。查货失败、结果过期或权限不足不是「无匹配」，不套用该模板。引用目标只取能核实的原求购消息，来源不明时不拿其他消息替代。

在「自动化策略」中，电脑端管理员或明确配置的文案账号（`reply_admin`）可编辑两套文案；运营人员和手机端界面只读。验收启动器用 `--reply-templates` 启用，并要求显式指定 `--reply-admin-id` 及独立的 `Q13_UI_REPLY_ADMIN_KEY_FILE`。服务端按账号权限和 CSRF 校验写入，文案账号不能提交其他业务或管理变更。连接模式需要上游提供相应设置路由及写权限。保存不触发查货或发送。求购详情只提供预览；企微原生引用外发未验收，不降级为普通文本、群 @ 或转发。

## 贸易群发言合规

巡检只处理指定作用域、接收账号、绑定和群内启用后新入站的文字消息。不补发历史。引用认领须由企微通道提供可核对的 `wecom_posting` 证据；引用本群另一商户商品原帖并单独回复 `1`、`１` 或 `一` 是认领，不是成交。缺少原帖、引用或身份依据时不猜测、不提醒。

「账号与群」通过 `GET /api/workbench/wecom-patrol-members` 列出当前模式生效的群，选择后再带 `group_id` 读取该群成员；管理员以 `PUT /api/workbench/wecom-patrol-members` 提交 `route`、`roster_revision`、`expected_version`、`employee_ids`，写入须通过工作台会话和 CSRF 校验，连接模式还须通过上游桥接授权。可明确确认空员工名单，过期名单或版本须重新读取核对。名单、角色只用于巡检，不创建商户档案，也不授权求购、查货或成交。

- `posting_roster_reader(route)` 是部署侧注入的只读名单来源，须返回同一四维 `route` 和当前已核实的 `members`，每人提供 `member_id`、本次入群身份 `membership_id`、`nickname`、`current=true`、`verified=true`。昵称只展示；重入须换 `membership_id`。客户端目录或已观察发言人不能作为名单。未启用名单适配器时保留原有已认证商户巡检路径，不将未知成员默认作商户；使用适配器时，只有当前仍是已确认入群身份、未勾选员工的成员才按巡检商户处理。新加入、重入或名单来源不可用时待核。
- `posting_product_reader(route, event_id, links)` 是部署侧注入的只读链接判据，回显同一路由、原消息 `event_id`、候选 `links`，以 `status=verified_product_link` 或 `status=no_product_link` 给出经核验结论。不明链接、无法可靠解析的引用或读源失败按待核，不根据域名猜测真实性。明确缺合规商品链接或夹带无关引流的商品帖留证、不收录为本群在架；机况字段不完整或抽取失败不单独作违规。通过巡检仍须满足原有入盘来源、卖家权限与商品核验，不自动入盘。
- `posting_outbound` 仅支持显式注入 `OfflineWeComChannel`。商品帖整改只用路由完全匹配的 `native_mention_and_quote`：渠道名单中须唯一核对当前、已验证、可 `@` 的原发帖人；引用保留同群原生消息 ID、原发帖人和原文，固定正文为「老板，这条商品帖不满足我们的要求，请重新发送。」能力或证据缺失时只登记，不改发普通消息；其他明确违规仍用通用群规提醒。

`TRADE_POSTING_COMPLIANCE_ENABLED`（巡检）与 `TRADE_POSTING_REMINDERS_ENABLED`（提醒）独立且都默认关闭。仅开启巡检不外发；提醒独立于 `TRADE_SEND_ENABLED`，须单独授权且通道侧明确允许，同一条原消息最多尝试一次，不跨群、不私发、不补发。同一路由的合批中若存在明确违规，不额外自动发送来源不明的客服答复或澄清，正常求购仍单独处理。

在「运行记录 → 群规巡检」可按群、稳定发言人 ID、北京时间日期筛选判定和次数。`GET /api/workbench/state` 的 `posting_compliance.violation_counts` 按 `group_id`、`sender_id`、原消息北京时间日期 `date` 汇总 `count`；重复事件、待核或误报不增次数，提醒状态不影响次数，原记录保留。人工记录处置不等于执行处罚。

默认离线测试使用合成事件、成员、链接证据和替身，并不提供本期真实群名单读取或整改发送适配器。真实成员读取、开启外发和接收端验收须另行授权；替身回执已提交不等于收件人可见。

### 本机真实测试群的商品帖两步整改

用户后续确认商品帖整改采用两条消息：先原生引用违规商品原帖，正文为「老板，这条商品帖不满足我们的要求，请重新发送。」；引用有提交回执后，再单独原生 @ 原作者，正文为「请查看上面的回复。」。本机 `local_patrol` 专用装配按此方式执行，不要求同一条消息同时引用和 @。

原部署文件中的 `local_patrol` 仅接受 `enabled`、`reminders_enabled` 和完整原四维 `route`；巡检打开后，确定违规原消息只进入异常登记与次数，混合批次的独立正常求购仍可处理。发送仅限 `publication_link_missing` 和 `publication_unrelated_promotion`，并核对本次启动后的新入站、当前原群授权和非员工原作者。其他群规目前只登记；不因此打开通用业务外发或切换生产模式。

该用途通过现有本机测试传输入口 `/v1/channel/wecom-test-purchase-quote` 的显式 `purpose=posting_publication_correction` 分派独立整改执行器；它使用 `wecom-posting-correction:` 动作键，独立于求购回复。SCRM 另须启用 `MIDDLE_PLATFORM_WECOM_TEST_CORRECTION_ENABLED=true`，沿用已授权原群及独立机器密钥，正常启动器从精确 `local_patrol` 配置派生该开关。执行器保留原始 `11041/server_id`、客户端、会话、时效、逐步持久化及防重检查，复用 `11068 → 11069` 发送实现。

两步分别保存回执。引用已提交但 @ 失败或结果不明时，工作台动作保持 `unknown`，并以 `remediation_status=partial` 展示部分完成，不自动重发；两步提交也不等于接收方可见。重启前的排队或不明动作不补发。页面「运行记录 → 查看群规巡检」展示专用商品整改就绪状态、引用和单独 @ 的各自结果，以及其余群规的实际缺项。

当前首次调用内，引用同步回包不明时可最多等待3秒核验发送账号的原生引用回传。核验要求本次提交起点及消息游标之后的唯一同群、同账号、同客户端 `11041` 出站，引用字段精确关联已接受原帖，完整原文和整改正文均吻合，并排除历史或恢复消息。核实后以本机回传作为引用已提交的依据，再复核原门禁发送单独 @；每步另存有限同步响应诊断。该等待不持配置锁或写事务，也不改变同步成功判据。超过等待期限、重复请求和重启均不续发旧动作；本机引用回传仍不能替代商户客户端可见。

## 企微授权群规则与求购判定（离线）

`TradeService` 的群规则仅在受信路由和当前群白名单范围内处理消息；旧离线单测可注入 `group_rule_routes`。默认全规则关闭，不从工作台请求或已观察群推断授权。`GET /api/workbench/wecom-group-rules` 读取部署目录内路由的配置、启用起点和判定；管理员分别 `PUT …/settings` 保存完整参数及 `PUT …/activation` 启停一项规则，沿用会话、桥接身份及 CSRF。参数作用于当前路由；等待按原消息时间计算，启用前或起点相同的消息不回放。保存、启停、读页本身不发送、不回放。北京时间工作窗口为起点含、终点不含；`automatic_window(route, rule)` 仅用于自动提交门禁，不暂停查货、回看或人工发送。

仅在获准路由启用对应规则且适用证据、门禁均满足时，才可生成[跨日到货人工建议（06）](wecom-group-arrivals.md)；[同日到货推送（07）](wecom-group-arrivals.md#同日到货推送07离线)和[新卖家首台未成交提醒（08）](wecom-new-seller.md)还须显式注入支持相应原生动作的离线替身，不开通真实通道。仅 07 可因静默等待当日下一工作窗口；跨日转人工建议，不自动补发。首查回复和新卖家提醒分别沿用各自的静默规则。

判定以已持久接受的原生 `event_id/message_id`、发送人及发布时间为键。引用证据取自同一路由的已接受入站 `wecom_posting` 原生引用，入站时索引，毋须等待识别批次。可选只读 `group_rule_reply(event, purchase)` 须核对该回复明确提供可售且符合条件的货，回显 `event_id/target_event_id`，给出 `source` 与 `product`（明确规格、数量及 `status=available`）；无可信证据时返回空。引用携带的商品短链也只和该回复商户的已收录、重新核实的本群原帖匹配。

启用后的精确路由接管已接受的求购，但接管不证明它是原帖。原生来源不足时只保留 `unknown / purchase_source_unverified` 回看记录；不走旧平台查货或旧自动回复，也不可作为 05/06 的引用目标。起点前的消息不补判，规则外的旧查货不变。

`group_rule_catalog(route, posts)` 只读提供同一授权路由的覆盖与规格，回显 `route`、`source`、当前整秒 `observed_at`、`complete` 及按原帖事件 ID 键控的 `products`（稳定 `product_id`、所需规格及可售数量）；不从自由文本猜规格。`complete=true` 表示本次检查覆盖授权本群已收录原帖；若 03 未覆盖该路由，不可据此确认空。逐帖通过 `GroupProductPosts.recheck(event_id)` 核对当前 `recommendable` 与商品关联；`matched` 输出按原帖时间由新到旧的原帖记录（包含稳定事件/消息/商品 ID、原文、短链、理由与覆盖），同一商品不同原帖不合并；`empty` 才表示覆盖充分且确无匹配，`unknown` 不能套用无匹配文案。

05/06 在准备自动提交前调用 `service.group_rules.before_send(event_id)`，重新核对授权和同一次启用、当前身份与需求条件/最近生效求购源，并重读最新已接受的原生引用，晚到有效回复会持久保存为 `skipped`；`allowed` 还要求北京时间窗口开放。判定 `quantity` 和迟到回复 `reply_quantity` 均为当时尚需数量（目标减已完成量，没有指定数量时为 `null`）；剩余量改变则旧匹配或无匹配结果不能外发，已结束或不再需要商品的求购也不得外发。该结果仅为当时的复核，不是发送、送达或未来授权；08 可复用路由读取、启用记录与工作窗口。没有真实证据读取器、发送器或新生产调度，也不增加 SCRM 接入权限。

### 首次查货回复（离线）

同一业务运行入口在 04 判定后检查首次回复。只有部署侧显式注入 `OfflineWeComChannel`（`group_rule_outbound`，无网络实现）、全局允许提交、工作台未暂停且路由规则同次启用才可提交。判定记录同时保存 `first_reply_gate`（启用实例、工作窗口、当时门禁和对应文案）；无此记录或旧启用无实例标识不补发，判定时或逐条准备时静默也不补发。匹配取判定中最新三件不同商品，各发一个单人原生 @ 加卖家原帖引用，引用保留全部原文及其中短链；确已核实无匹配只发一条原生引用该次求购的独立文案，不 @。不生成收到通知或额外链接，不使用人工通道替代。每个动作再核对最新入站引用、需求和可售规格；无匹配也重查覆盖和原帖。

07/08 可复用 `WeComGroupOutbound.native_action` 与 `attempt`：调用方以动作种类、精确路由、业务来源和目标构造稳定 `outbound_key`，从最外层事务之外调用 `attempt`；其 `prepare` 在与入站共享的写事务中校验各自业务授权及原生来源，传入 `native_action`，然后在同一事务中提交替身。能力须精确回显四维路由并显式给出 `native_quote` 或 `native_mention_and_quote`；单人 @ 要求路由名录中唯一当前、已核实、可 @ 的本群原生 ID（与指定发送人 ID 一致），只引用可不传 @ 目标。引用的事件 ID 必须由该路由和原生消息 ID 推导；调用方仍须使用可信入站或原帖补齐并核对发送人、原文。占位在提交前独立持久化；中断或不明回执不重试。替身回执须回显完整动作语义和路由，且提供有限格式的回执 ID；只保留可核对字段。群规则回看可见 `first_reply` 的未发、失败、待核实或已提交状态与独立动作；已提交不是已送达。本契约仅用合成数据验证。

## 货盘、模型与调度

### 商品帖结构化货源

使用 `CatalogTradeRecognizer` 的新入口沿用原有商品链接与商品帖收录门槛；商品帖收录后自动结构化进入本群货源，再在货源阶段核实库存。机型经目录核对后保存规格、商家自报报价、原文机况及原生消息来源，无需先关联外部货盘。多件明确商品分别留档，数量和参数未提供时保持未知。详情见[卖货识别与货源入库](seller-intake.md)。

该入口的群求购匹配只读本群库存已核实的结构化货源，不查询 CSV 或平台库存。新货源默认为库存待核，可在货源详情记录人工核实及明确可售数量；库存待核、缺失所需参数、认领待核或识别未完成时返回待核，不能显示无货。回复预览使用固定商家自报声明；旧识别器仍沿用下述 CSV 契约。此改动不启用任何发送配置，已有测试群引用接口只兼容这两种固定声明，身份、路由、时效及防重检查保持生效。

### 测试群 CSV 首查引用

`TRADE_GROUP_TEST_INVENTORY_FILE` 指向本机私有 UTF-8 CSV，配合 `TRADE_WECOM_GROUP_MODE=test` 和同一白名单内的 `TRADE_POSTING_GROUP_ID`、`TRADE_POSTING_ACCOUNT_ID`、`TRADE_POSTING_BINDING_ID` 使用。CSV 只核实此群工作台已经收录的商品原帖：按原短链和稳定卖家 ID 对照，排除已被合规引用认领和不可售的商品，最多保留最新三个不同商品。必填列 `short_link,merchant_id,product_id,model,quantity,status`，可选 `brand,memory,capacity,condition,color,price,location,purchase_channel,battery_health,original,warranty_days`。`battery_health` 为0至100的有限数字，`original` 仅接受 `true/false/1/0`，`warranty_days` 为非负整数；缺项留空，不能以默认值补齐求购要求。JSON 样本库存支持同名字段，其中 `original` 为布尔值。更多语义见[求购共同条件](purchase-model-options.md#共同条件)。`available` 需要正整数数量，`off_shelf`、`out_of_stock`、`pending_shipment`、`shipped` 数量填零；CSV 不产生真实订单或成交证据。缺行、读表异常、证据不足或库存未知不可当作无匹配。

默认预览，不外发。只有在独立获准的本机测试部署中才同时配置：

| 服务 | 专用配置 | 边界 |
| --- | --- | --- |
| 工作台中台 | `TRADE_WECOM_TEST_QUOTE_ENABLED=true`、`TRADE_WECOM_TEST_QUOTE_URL`、`TRADE_WECOM_TEST_QUOTE_KEY_FILE` | URL 只接受 SCRM 的 `http://127.0.0.1:<端口>` 源站；`TRADE_SEND_ENABLED`、`TRADE_POSTING_REMINDERS_ENABLED`、`TRADE_REPLY_PLANNING_ENABLED` 均为 `false`。 |
| 同机 SCRM | `MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED=true`、`MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP`、`MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE` | 群须与现有 continuous 收件组完全相等；原生入站证据开启，旧外发执行器和巡检提醒保持关闭。不改回调、绑定或接收端口。 |

两端从绝对路径读同一份独立机器密钥，不复用入站、通用执行或工作台登录密钥。授权目录先核对固定测试群，管理员再在「群白名单」选择测试群，随后在「自动化策略 → 企微授权群规则」从现在开启「求购等待与查货」。默认等待 5 分钟且可调；有已核实的真人货源回复时跳过。到期及提交时都须在北京时间工作窗口内。发送前重新核对身份、群授权及启用批次、暂停状态、求购条件、库存和已收到的引用回复。重启前的求购、收件超过 30 秒、到期超过 60 秒、已识别的断连补同步都不补发。

已核实有匹配／无匹配都只在此群原生引用这条求购一次，带固定样本声明。管理员可在「自动化策略 → 企微授权群规则」按群选择「引用回复时是否 @ 求购人」，保存为布尔参数 `purchase_reply_mention`。默认否，旧保存设置缺该字段时按否读取；选否只引用。选是使用 `native_quote_then_mention`：先通过 `11068` 引用，收到可信提交回执后，再用 `11069` 单独 @ 同一原求购的稳定 `sender_id`，正文为「请查看上面的回复。」；不从昵称或前端指定其他人。当前未核实同一条消息组合引用和 @ 的发送契约，采用分步发送，不转发或改发普通文本。

新中台请求显式携带布尔 `mention_author`：选否为 `false`，选是为 `true`。SCRM 对缺字段的新请求保留既有双段默认语义；已有记录仍按原指纹和持久结果返回，旧只引用记录不追加 @。配置、预览和最终发送目标一致，保存或重启不回放。同一原求购的动作键与请求指纹固定，变更 @ 语义后重放同一动作也被拒绝。SCRM 复核租约、绑定、实时客户端资料、时效和原始 `11041`，只用 `server_id` 作为引用 `message_id`，每一步发送前重新复核。引用不明或被拒绝时不 @；@ 失败或不明保留 `partial`，两步各自占位、保存受限回执且不自动重试。工作台「首次结果回复 / 回执」分别显示引用与 @；引用的原生回传只证明引用这一步，不能升级为 @ 成功。`submitted` 只是通道应答，不等同已送达。离线回归用合成入站、临时 CSV 和替身微灵；运行中的真实渠道及接收端仍须单独验收。

### 缺链接商品帖的群回复配置

“自动化策略 → 群回复配置”目前贯通 S03：分别设置引用和艾特的开关、固定正文，并逐项选择通用或本群生效。保存保留本群备用值，显示有效来源，以本群与通用双版本防止覆盖；预览不发送。配置账号可编辑文案，普通运营账号只读，业务启停仍沿用原授权。

新消息进入巡检时冻结有效计划；关闭两段仍登记违规和次数，损坏配置则整组不发。两开先引用后艾特，仅艾特跳过引用，关闭段明确显示配置关闭。专用整改请求仅对 `publication_link_missing` 接受独立正文与两开关，S04 仍保留旧行为。原群、原帖、作者、成员、暂停和时效核验不变，旧 unknown 不续发。变量、其他场景及人工补艾特由后续工单实现，详见[公共计划合同](../.scratch/group-reply-configuration/reply-plan-contract.md)。

`.scratch/trade-group-automation/fixtures/on-shelf-inventory.json` 是包含缺货和下架对照的合成库存，可用于样本查数。前端与平台数据沿用同一列表及详情，按数据来源标记和筛选。权限不足、查询异常和有权但无匹配分别处理。正式身份、库存和访问权限以经授权的平台适配器为准。

### 本机 JSON 样本求购演练

[本机工作台适配工具](../.scratch/workbench-main-switch/README.md) 可在原已核对的单群测试实例上，使用指纹固定的 JSON 样本库存和独立审定的测试身份；启动、查询及发送前读取当前原生群成员，入群代次改变或来源不可核实时拒绝授权。它不将模拟商品伪造成群商品原帖，也不创建真实商品链接、订单或成交。

管理员自动登录只在私有部署中显式打开，并限制回环和同源页面导航；普通工作台默认认证不变。SCRM 网页免登录只读，测试自动引用通过独立机器凭据调用专用接口。只处理本次启动后新入站，仍核对原生消息、工作窗口、白名单、同次启用、暂停和一次提交；历史、不明或失败结果不补发。所需路径、绑定、群和凭据不写入仓库，运行工具默认预检或计划，不会按仓库默认值命中某个真实实例。

`middle_platform/data/phone_catalog.json` 是用于离线回归的小型合成机型目录。连接真实来源时通过 `TRADE_PHONE_CATALOG_FILE` 指向独立的获准目录。`deploy/build_phone_catalog.py` 提供本地转换，默认输出位于 Git 忽略的 `runtime/catalog/`，保留源表和生成目录在本地。

模型及其密钥文件由运行环境显式指定；连接真实模型前须确认消息可发送至该模型。独立沙箱还要求 `TRADE_SANDBOX_MODEL_ALLOWED_URL` 与 `TRADE_MODEL_URL` 完全匹配，且仅允许 HTTPS。

默认测试不启动真实调度器。需要 Autoloop 源码集成时，设置 `AUTOLOOP_TEST_REPO` 指向同一固定版本的外部检出并运行 `python -m pytest -q tests/test_autoloop_bridge.py`；测试使用临时目录、临时凭据和回环模拟后端。
