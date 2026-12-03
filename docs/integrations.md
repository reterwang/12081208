# 接入与数据边界

## 工作台

`simulation` 在本机使用同一工作台 UI 和业务逻辑，依赖替换为内置模拟数据。`connected` 使用已有业务后端的 `/api/workbench/bridge`，联调时显式指定 `--remote-url`、`--remote-username`、`--remote-password-file`。本地管理员与操作员密码和上游凭据是不同角色，不复用。

工作台仅监听回环地址。`--data-dir`、`--port`、`--admin-password-file`、`--operator-password-file` 可分别覆盖本机默认值。`TRADE_SEND_ENABLED` 默认关闭；查货而不生成回复计划时，同时显式设置 `TRADE_REPLY_PLANNING_ENABLED=false`。

回环访问的 `connected` 工作台可通过 `--remember-login-key-file` 或 `WORKBENCH_REMEMBER_LOGIN_KEY_FILE` 指定独立私有密钥（至少 32 字节随机数据），也可在工作台数据目录中预先配置 `remember-login.key`；没有密钥时不启用。只在自己的浏览器首次登录时勾选「记住此浏览器」；记忆最多保留 30 天，不保存口令。一键登录须来自同源页面并签发新会话和 CSRF；退出或未勾选记忆的重新登录会清除当前浏览器的记忆，修改密码、角色或轮换密钥会使旧记忆失效。不得把密钥提交到 Git 或复用上游凭据。

## 企微 SCRM

首期消息通道只接企微。SCRM 使用独立来源凭据调用 `POST /api/events`，提交作用域、稳定事件 ID、接收账号、绑定、群 ID、稳定 `sender_id`、来源时间及原文。昵称只用于展示。`accepted` 或 `duplicate` 只说明事件已在后端持久交接；识别、事项、查询、发送提交和收件人可见分别核对。工作台不负责现有 SCRM 的回调转发或账号绑定。

专用验收启动器在 `.scratch/trade-group-automation/wecom_acceptance_workbench.py`。先用 `--help` 查看选项；配置后不加 `--serve` 只预检，不开始监听。持续接收只限已授权的群和启用起点之后的新文本，不指定群成员、不导入历史、不自动外发。启用求购识别需显式传入 `--purchase-model-url`、`--purchase-model-name`、`--phone-catalog-file`，并从私有文件提供 `Q13_PURCHASE_MODEL_KEY_FILE`。其他绑定和凭据文件也通过独立的私有参数提供。

仅开工作台端口时用 `--ui-only`；要复用既有验收账本还须指定 `--resume`，先核对既有库、作用域、接收账号、绑定、群、起点和样本货盘。只开页面不会接收消息；需额外获准并显式指定 `--wecom-ingress`，才在同一回环端口把 `POST /api/events` 交给同一个后端并校验独立来源凭据。库或作用域不符时停止，不另建空库，不更改 SCRM 回调或外发设置。

[企微 SCRM 源码组件](../integrations/scrm106/README.md) 与工作台同仓，仍独立运行。执行 `python -m pytest -q tests/test_wecom_workbench_ingress.py` 默认使用同仓源码；需要验证其他获准版本时，才用 `Q13_WECOM_SCRM_SOURCE_DIR` 指定其他 `scrm106` 源码目录。用例注入合成回调、拦截真实网络和发送，不需要启动企微服务。导入源码不改变在用 SCRM、回调、工作台部署或真实群验收边界。

## 企微求购回复预览

工作台根据同一求购已核实的样本查货结果，生成「有匹配」或「无匹配」文案，并标明样本不可下单。查货失败、结果过期或权限不足不是「无匹配」，不套用该模板。引用目标只取能核实的原求购消息，来源不明时不拿其他消息替代。

在「自动化策略」中，电脑端管理员或明确配置的文案账号（`reply_admin`）可编辑两套文案；运营人员和手机端界面只读。验收启动器用 `--reply-templates` 启用，并要求显式指定 `--reply-admin-id` 及独立的 `Q13_UI_REPLY_ADMIN_KEY_FILE`。服务端按账号权限和 CSRF 校验写入，文案账号不能提交其他业务或管理变更。连接模式需要上游提供相应设置路由及写权限。保存不触发查货或发送。求购详情只提供预览；企微原生引用外发未验收，不降级为普通文本、群 @ 或转发。

## 贸易群发言合规

巡检只处理指定接收账号、绑定和群内新入站的已核实商户发言。引用认领须由企微通道提供可核对的 `wecom_posting` 证据；缺少原帖、引用或身份依据时，不猜测、不提醒。判定与运营记录处置不等于执行处罚，亦不改变求购、查货和回复预览。

`TRADE_POSTING_COMPLIANCE_ENABLED`（巡检）与 `TRADE_POSTING_REMINDERS_ENABLED`（提醒）都默认关闭。仅获准开启巡检时不外发。提醒独立于 `TRADE_SEND_ENABLED`，须单独授权且通道侧也明确允许，才可最多向同一源消息所在群提交一次固定提醒；提交不等于接收端可见。默认离线测试使用合成事件和替身；跨仓验证需另有支持相关证据及回执契约的获准 SCRM 源码，不代表真实链路验收。

## 企微授权群规则与求购判定（离线）

`TradeService` 只接受部署侧注入的 `group_rule_routes`（精确 `scope/account_id/binding_id/group_id`）；默认无路由、全规则关闭，不从工作台请求或已观察群推断授权。`GET /api/workbench/wecom-group-rules` 读取这些路由的配置、启用起点和判定；管理员分别 `PUT …/settings` 保存完整参数及 `PUT …/activation` 启停一项规则，沿用会话、桥接身份及 CSRF。参数作用于当前路由；等待按原消息时间计算，启用前或起点相同的消息不回放。保存、启停、读页本身不发送、不回放。北京时间工作窗口为起点含、终点不含；`automatic_window(route, rule)` 仅用于自动提交门禁，不暂停查货、回看或人工发送。

仅在获准路由启用对应规则且适用证据、门禁均满足时，才可生成[跨日到货人工建议（06）](wecom-group-arrivals.md)；[同日到货推送（07）](wecom-group-arrivals.md#同日到货推送07离线)和[新卖家首台未成交提醒（08）](wecom-new-seller.md)还须显式注入支持相应原生动作的离线替身，不开通真实通道。仅 07 可因静默等待当日下一工作窗口；跨日转人工建议，不自动补发。首查回复和新卖家提醒分别沿用各自的静默规则。

判定以已持久接受的原生 `event_id/message_id`、发送人及发布时间为键。引用证据取自同一路由的已接受入站 `wecom_posting` 原生引用，入站时索引，毋须等待识别批次。可选只读 `group_rule_reply(event, purchase)` 须核对该回复明确提供可售且符合条件的货，回显 `event_id/target_event_id`，给出 `source` 与 `product`（明确规格、数量及 `status=available`）；无可信证据时返回空。引用携带的商品短链也只和该回复商户的已收录、重新核实的本群原帖匹配。

启用后的精确路由接管已接受的求购，但接管不证明它是原帖。原生来源不足时只保留 `unknown / purchase_source_unverified` 回看记录；不走旧平台查货或旧自动回复，也不可作为 05/06 的引用目标。起点前的消息不补判，规则外的旧查货不变。

`group_rule_catalog(route, posts)` 只读提供同一授权路由的覆盖与规格，回显 `route`、`source`、当前整秒 `observed_at`、`complete` 及按原帖事件 ID 键控的 `products`（稳定 `product_id`、所需规格及可售数量）；不从自由文本猜规格。`complete=true` 表示本次检查覆盖授权本群已收录原帖；若 03 未覆盖该路由，不可据此确认空。逐帖通过 `GroupProductPosts.recheck(event_id)` 核对当前 `recommendable` 与商品关联；`matched` 输出按原帖时间由新到旧的原帖记录（包含稳定事件/消息/商品 ID、原文、短链、理由与覆盖），同一商品不同原帖不合并；`empty` 才表示覆盖充分且确无匹配，`unknown` 不能套用无匹配文案。

05/06 在准备自动提交前调用 `service.group_rules.before_send(event_id)`，重新核对授权和同一次启用、当前身份与需求条件/最近生效求购源，并重读最新已接受的原生引用，晚到有效回复会持久保存为 `skipped`；`allowed` 还要求北京时间窗口开放。判定 `quantity` 和迟到回复 `reply_quantity` 均为当时尚需数量（目标减已完成量，没有指定数量时为 `null`）；剩余量改变则旧匹配或无匹配结果不能外发，已结束或不再需要商品的求购也不得外发。该结果仅为当时的复核，不是发送、送达或未来授权；08 可复用路由读取、启用记录与工作窗口。没有真实证据读取器、发送器或新生产调度，也不增加 SCRM 接入权限。

### 首次查货回复（离线）

同一业务运行入口在 04 判定后检查首次回复。只有部署侧显式注入 `OfflineWeComChannel`（`group_rule_outbound`，无网络实现）、全局允许提交、工作台未暂停且路由规则同次启用才可提交。判定记录同时保存 `first_reply_gate`（启用实例、工作窗口、当时门禁和对应文案）；无此记录或旧启用无实例标识不补发，判定时或逐条准备时静默也不补发。匹配取判定中最新三件不同商品，各发一个单人原生 @ 加卖家原帖引用，引用保留全部原文及其中短链；确已核实无匹配只发一条原生引用该次求购的独立文案，不 @。不生成收到通知或额外链接，不使用人工通道替代。每个动作再核对最新入站引用、需求和可售规格；无匹配也重查覆盖和原帖。

07/08 可复用 `WeComGroupOutbound.native_action` 与 `attempt`：调用方以动作种类、精确路由、业务来源和目标构造稳定 `outbound_key`，从最外层事务之外调用 `attempt`；其 `prepare` 在与入站共享的写事务中校验各自业务授权及原生来源，传入 `native_action`，然后在同一事务中提交替身。能力须精确回显四维路由并显式给出 `native_quote` 或 `native_mention_and_quote`；单人 @ 要求路由名录中唯一当前、已核实、可 @ 的本群原生 ID（与指定发送人 ID 一致），只引用可不传 @ 目标。引用的事件 ID 必须由该路由和原生消息 ID 推导；调用方仍须使用可信入站或原帖补齐并核对发送人、原文。占位在提交前独立持久化；中断或不明回执不重试。替身回执须回显完整动作语义和路由，且提供有限格式的回执 ID；只保留可核对字段。群规则回看可见 `first_reply` 的未发、失败、待核实或已提交状态与独立动作；已提交不是已送达。本契约仅用合成数据验证。

## 货盘、模型与调度

`.scratch/trade-group-automation/fixtures/on-shelf-inventory.json` 是包含缺货和下架对照的合成库存，可用于样本查数。前端与平台数据沿用同一列表及详情，按数据来源标记和筛选。权限不足、查询异常和有权但无匹配分别处理。正式身份、库存和访问权限以经授权的平台适配器为准。

`middle_platform/data/phone_catalog.json` 是用于离线回归的小型合成机型目录。连接真实来源时通过 `TRADE_PHONE_CATALOG_FILE` 指向独立的获准目录。`deploy/build_phone_catalog.py` 提供本地转换，默认输出位于 Git 忽略的 `runtime/catalog/`，保留源表和生成目录在本地。

模型及其密钥文件由运行环境显式指定；连接真实模型前须确认消息可发送至该模型。独立沙箱还要求 `TRADE_SANDBOX_MODEL_ALLOWED_URL` 与 `TRADE_MODEL_URL` 完全匹配，且仅允许 HTTPS。

默认测试不启动真实调度器。需要 Autoloop 源码集成时，设置 `AUTOLOOP_TEST_REPO` 指向同一固定版本的外部检出并运行 `python -m pytest -q tests/test_autoloop_bridge.py`；测试使用临时目录、临时凭据和回环模拟后端。
