# 18 同日到货一次推送：完整接力准备合同

主控核对准备，未授锁、建树或指定开工 SHA；沿用 Run `run_9a35a14b3d78`、唯一集成分支和总 PR #10。15代码须先独立验收、集成、push精确读回。读取根AGENTS、GLOSSARY、tracker、父spec、issues/18、CI决定、03/08/15最终证据，以及主控忽略 `runtime/15-18-21-local-preparation.md`；17若已验收，消费其只读投影，不取可变票树。

## 已确定的方法

复用15同条组合及08公共本群原帖证据，单独验收“同日到货”用途；首查组合授权不推出到货授权。沿用purchase_followup既有参数/启用实例，不拆开关、不新建runner/队列/库存。

只有合格新原帖首次让完整可信empty→matched才触发。保留排除此帖仍empty、加入后唯一匹配及同秒/共用短链归因；普通库存变化、历史同步、重复帖和unknown不能替代。首次持久计划前取当前最新最多三件不同商品并冻结原帖/商品/顺序，计划后不换帖、换键或补足整批。

消费03 `effective_reply_text(route, matched)` 与共享renderer，持久实际来源/适用版本/渲染正文；计划、逐件prepare及native读取后双核。有效文案改变拒绝旧动作；无关new_seller文案或期限变更不能无条件作废原empty事实。逐件核最新有效求购/人工条件/剩余量、原帖全文/原短链、08认领/订单/当前可推荐、晚到有效回复、当前成员和route/epoch。

只有静默且其余资格/能力完整有效才waiting；due为开窗/到期/午夜有效最早边界，同日开窗重核一次。跨午夜不发，符合既有条件才转人工建议；首查和新卖家不继承等待。缺组合/用途、资格失效、旧启动/恢复来源或已终止not_sent不等待、不补发，重启/再启用不重建旧计划。

保留稳定route+到货事件+买家+商品键及先持久unknown占位。部分submitted/failed/unknown、not_sent与plan_not_completed逐件保留，不重发整批。页面显示原empty事实、触发帖、各商品/原帖/买家目标、实际正文依据及有限回执/来源；submitted仅受理，不能一律写offline或送达。GET不外部查源、不写证据/动作，不延长既有期限或改求购完成量。

## 完整产品锁预准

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

按15最终代码删去无须写的项；rules/business、API/remote/bridge/runtime/app和08/13其它产品默认只读。与17/19/21共享整文件锁时整票串行，具体公开断点先申请精确扩锁。

新增 `tests/test_workbench_connectivity_same_day_arrivals.py`、`tests/test_workbench_same_day_arrivals_ui.py`；精确相邻可改 `tests/test_workbench_wecom_group_arrival_push.py`、`tests/test_workbench_connectivity_reply_text.py`、`tests/test_scrm_wecom_group_native.py`。说明限 `docs/wecom-group-arrivals.md`、必要 `docs/integrations.md`、本票 `evidence/18-same-day-arrivals.md`。

## 公开验收与交付

先红后绿：正常connected配置有效文案/窗口/启用→持久SCRM求购/outbox→标准full完整empty→同日合规卖家新帖经正常识别/08复核首次matched→既有run→15具名双端机器边界→合成provider一次同条@买家+引用卖家帖→持久逐件回执/页面。不得用service=、构造后赋值或手工transition/已完成row替代主链；零普通消息替代、平台execute和真实网络。

配对核营业即时成功、静默waiting后同日开窗成功、跨午夜仅建议、缺组合/用途立即终止且后来不补发；1/2/3件与第四件/重复商品、未处理claim/订单/下架、读中撤route/换成员/晚到回复/条件及剩余量变化、继承/覆盖与等待或逐件间改文案、部分结果/并发/中断重启。保留无关文案变化后合法新到货、02旧求购可消费恢复后新到货但等待不能跨resume、01full原生起点阳性。

只跑专项和必要arrival_push/文案/恢复/native接缝，不机械全仓。最终同产品实际Orca浏览器用 `ORCA_CONNECTIVITY_SAME_DAY_BROWSER=1` 与核实的 `ORCA_BROWSER_WORKTREE`，正常配置/等待/原帖/回执；随机回环/临时库、密码stdin，finally关自建页和服务、不focus、不碰受管端口。

只票分支commit/push，提交带 `[skip ci]`；CI不查询/触发/重跑/等待，不计通过。交完整基线/产品/交付SHA、精确远端读回、范围、首次红绿及真实测试分列。正式组合请求/消息命名空间/受理verifier、08覆盖、当前买家/机器route及arrival用途权限缺项保持真实未就绪；14quote或15首查成功不关闭这些项。25独立收件效果另验。不合main、不部署、不启真实规则、不读真库/凭据、不调真实模型/平台/通知/群。主控独立验收、串行集成、必要接缝/push读回后解锁。
