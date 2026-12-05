# 18 同日到货一次推送：完整接力准备合同

主控已于2026-12-05 12:38完整授锁。15最终产品a67及说明15a1已独立验收，串行集成 `e1727eb270e24d64064ae2595229702b8f97260b` 后6项接缝、Node/diff、push精确读回通过。18从该精确已验收基线开工，独立树/分支 `connectivity-local-18`，复用owner `/root/implement_17`；建树HEAD/clean须现场核实后才写产品，不追后续协调文档tip。沿用 Run `run_9a35a14b3d78`、唯一集成分支和总 PR #10，无新远程Task/Dispatch。读取协调树本合同及根AGENTS、GLOSSARY、tracker、父spec、issues/18、CI决定、03/08/15最终证据，以及主控忽略 `runtime/15-18-21-local-preparation.md`、`runtime/18-after-15-preflight.md`。17已验收，只消费固定基线中的只读投影，不取可变票树。

## 已确定的方法

复用15同条组合及08公共本群原帖证据，单独验收“同日到货”用途；首查组合授权不推出到货授权。沿用purchase_followup既有参数/启用实例，不拆开关、不新建runner/队列/库存。

只有合格新原帖首次让完整可信empty→matched才触发。保留排除此帖仍empty、加入后唯一匹配及同秒/共用短链归因；普通库存变化、历史同步、重复帖和unknown不能替代。首次持久计划前取当前最新最多三件不同商品并冻结原帖/商品/顺序，计划后不换帖、换键或补足整批。

消费03 `effective_reply_text(route, matched)` 与共享renderer，持久实际来源/适用版本/渲染正文；计划、逐件prepare及native读取后双核。有效文案改变拒绝旧动作；无关new_seller文案或期限变更不能无条件作废原empty事实。逐件核最新有效求购/人工条件/剩余量、原帖全文/原短链、08认领/订单/当前可推荐、晚到有效回复、当前成员和route/epoch。

只有静默且其余资格/能力完整有效才waiting；due为开窗/到期/午夜有效最早边界，同日开窗重核一次。跨午夜不发，符合既有条件才转人工建议；首查和新卖家不继承等待。缺组合/用途、资格失效、旧启动/恢复来源或已终止not_sent不等待、不补发，重启/再启用不重建旧计划。

保留稳定route+到货事件+买家+商品键及先持久unknown占位。部分submitted/failed/unknown、not_sent与plan_not_completed逐件保留，不重发整批。页面显示原empty事实、触发帖、各商品/原帖/买家目标、实际正文依据及有限回执/来源；submitted仅受理，不能一律写offline或送达。GET不外部查源、不写证据/动作，不延长既有期限或改求购完成量。

## Sol 冻结：独立用途、动作与三来源

机器用途和decision.kind均精确为 `same_day_arrival`，operation为 `native_mention_and_quote`。不借首查matched用途。中台增加严格布尔 `Settings.wecom_arrival_native_enabled`、环境量 `TRADE_WECOM_ARRIVAL_NATIVE_ENABLED`，默认False且依赖既有native总开关；SCRM独立 `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_ARRIVAL_ENABLED=true`。SCRM四槽 `WECOM_NATIVE_ARRIVAL_SENDER`、`WECOM_NATIVE_ARRIVAL_VERIFIER`、`WECOM_NATIVE_ARRIVAL_CONTRACT`、`WECOM_NATIVE_ARRIVAL_TARGET_READER` 均默认None，构造期显式传入本用途；缺项不得回落matched/empty/new_seller。中台沿既有显式native_target_reader及同backend/clock装配，不增另一工厂或runner。

顶层仍精确 `{purpose, action, decision, contract}`，action仍原六字段；仅本用途的decision精确六字段 `kind, purchase_event_id, arrival_event_id, condition_version, reply_text_version, target`。condition_version严格正整数、拒bool；两个来源event_id分别校验且与action.quote中的选中卖家帖保持不同角色。reply_text_version沿03的 `{group, global}` 严格形状，target沿15六字段及五字段proof，单一mention精确等于该买家member_id。transition_id、原可信empty版本、followup activation/期限与当前完整正文依据保留在中台已有持久plan/identity，不增加机器端无从独立验证的自报字段；不把整体settings_version塞入arrival wire或绑入原empty事实。

使用本票自身purchase_followup/_live/_automatic门禁，不调用绑定首查的replies._gate/_native_decision。沿 `effective_reply_text(route, 'matched')` 和共享renderer形成完整来源/适用版本/实际正文，持久后复核真实适用版本；保留无关new_seller/其它分支保存后原empty仍可供合法新到货消费的阳性。03的group_version实际来自整群settings row，本票不改该版本合同，也不要求已冻结action跨无关保存继续有效；原empty事实与本次新计划的文案版本分别核对。首次计划在attempt前冻结完整action、逐件原帖/商品/顺序和合同，outbound沿原精确动作比较，不补位或换键。

中台在原outbound范围最小核三种来源：买家purchase、首次归因arrival trigger、各选中quote；trigger A与quote B合法可不同。arrival不设置或改写旧identity.trigger：保留其在其它用途的trigger=quote断言，以持久purchase_event_id、arrival_event_id及transition.match分别绑定P/A；本票_prepare按冻结transition.match逐字段核A原帖，outbound再独立核A的accepted/current来源。逐件最终lookup后分别捕获trigger与选中商品的 `trade.group_replies._local_product_projection(route, event_id)`，完成完整target及本票gate/epoch后最后纯本地比较，不再加交替外部lookup/target，也不改replies/08/13。原帖及accepted claim变化拒绝原动作，未知引用保守不发但不标成交。

SCRM以本用途reader核技术完整名单/可@，target.member_id绑定同route持久purchase原sender；purchase、arrival trigger和选中quote各自沿raw/messages/outbox/当前session核对，原帖可以复用相同源，禁止跨角色替代。可核实purchase早于arrival，purchase/arrival/now同一北京时间自然日；选中quote可不同arrival，不额外强求quote同日。业务首次empty→matched仍仅由中台已持久事实决定。末technical/identity/probe/provider之后紧邻sender以纯DB再核三来源及pending回复，不重开reader尾窗。14/15/19原用途形状和已持久同键优先读回/重启GET-only保持。

waiting只在其它资格及本arrival用途/组合/成员完整就绪时进入；缺本用途立即not_sent，后来补许可不重建旧计划。capture维持不外部调用，计划和静默分支使用正常具名能力检查；readiness按purchase_followup启用routes独立观测本用途，不能消费首查contract冒作arrival就绪。页面显示真实transport/contract及逐件有限回执，submitted只表示受理。

开窗消费既有waiting时保留原完整targets/action/顺序/键，当前P、触发A、文案、route/运行代次和其它整批资格仍须有效；不重新选货或生成另一批动作。开窗时仅某个非A的Q失效，由原attempt逐件_prepare记not_sent，继续复核其余冻结项；A失效则归因资格整体终止，不能绕开。尚在静默时按既有资格失效终止规则处理，不以调用attempt提前外发或占位等待。验收须有冻结[Q,A]后仅Q被认领、开窗Q拒发而A一次提交的公开配对。

## 完整产品锁

```text
middle_platform/wecom_group_arrival_push.py
middle_platform/wecom_group_arrivals.py
middle_platform/wecom_group_outbound.py
middle_platform/wecom_group_channel.py
middle_platform/config.py
middle_platform/server.py
middle_platform/runtime_readiness.py
middle_platform/web/workbench/admin.js
integrations/scrm106/scrm_wecom_group_native.py
integrations/scrm106/wecom_customer_service_demo.py
```

上述10产品及下列具名测试/说明完整锁仅授本owner，按15最终代码删去无须写的项；rules/business、replies、API/remote/bridge/runtime/app和08/13其它产品默认只读。06/16/20按完整共享锁等待，不拆半票并行；具体公开断点先申请精确扩锁。

新增 `tests/test_workbench_connectivity_same_day_arrivals.py`、`tests/test_workbench_same_day_arrivals_ui.py`；精确相邻可改 `tests/test_workbench_wecom_group_arrival_push.py`、`tests/test_workbench_connectivity_reply_text.py`、`tests/test_scrm_wecom_group_native.py`。说明限 `docs/wecom-group-arrivals.md`、必要 `docs/integrations.md`、本票 `evidence/18-same-day-arrivals.md`。

## 公开验收与交付

先红后绿：正常connected配置有效文案/窗口/启用→持久SCRM求购/outbox→标准full完整empty→同日合规卖家新帖经正常识别/08复核首次matched→既有run→15具名双端机器边界→合成provider一次同条@买家+引用卖家帖→持久逐件回执/页面。不得用service=、构造后赋值或手工transition/已完成row替代主链；零普通消息替代、平台execute和真实网络。

配对核营业即时成功、静默waiting后同日开窗成功、跨午夜仅建议、缺组合/用途立即终止且后来不补发；1/2/3件与第四件/重复商品、未处理claim/订单/下架、读中撤route/换成员/晚到回复/条件及剩余量变化、继承/覆盖与等待或逐件间改文案、部分结果/并发/中断重启。保留无关文案变化后合法新到货、02旧求购可消费恢复后新到货但等待不能跨resume、01full原生起点阳性。

只跑专项和必要arrival_push/文案/恢复/native接缝，不机械全仓。最终同产品实际Orca浏览器用 `ORCA_CONNECTIVITY_SAME_DAY_BROWSER=1` 与核实的 `ORCA_BROWSER_WORKTREE`，正常配置/等待/原帖/回执；随机回环/临时库、密码stdin，finally关自建页和服务、不focus、不碰受管端口。

只票分支commit/push，提交带 `[skip ci]`；CI不查询/触发/重跑/等待，不计通过。交完整基线/产品/交付SHA、精确远端读回、范围、首次红绿及真实测试分列。正式组合请求/消息命名空间/受理verifier、08覆盖、当前买家/机器route及arrival用途权限缺项保持真实未就绪；14quote或15首查成功不关闭这些项。25独立收件效果另验。不合main、不部署、不启真实规则、不读真库/凭据、不调真实模型/平台/通知/群。主控独立验收、串行集成、必要接缝/push读回后解锁。
