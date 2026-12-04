# 19 新卖家未成交提醒：完整接力准备合同

主控准备，尚未授锁、建树或指定开工 SHA。沿用 Run `run_9a35a14b3d78`、唯一集成分支及总 PR #10。03/05/08/14所需代码独立验收、集成并push精确读回后开工；不增加15组合能力前置，不以正式外缺删除本票应做的历史接线。

读取根 AGENTS、GLOSSARY、tracker、父 spec、issues/19、CI决定及前置最终验收；主控忽略准备为 `runtime/17-19-local-preparation.md` 和 `runtime/channel-contract-preparation.md`。旧笔记行号不代替实际开工源码。

## 方法与必要证据

复用既有 intake_gate/capture/run、new_seller_reader、原帖/认领/订单、03有效文案和14具名 native_quote 机器边界。仅新增独立新卖家用途，引用本次触发新帖、mention=[]；不依赖15组合、不用普通消息、私聊或其它原帖兜底，不新增runner/库存/事件队列。

窗口沿用既有首帖第1日后的默认第4–14个北京时间自然日及已保存配置，不改成入群日或滚动24小时。真实 joined_at/当前入群代次用于证明完整历史区间，不能由本地最早事件推断。保留同route同卖家一次限制，重入不清除已占用名额。

本票通过标准 `trade_adapters.new_seller_reader` 接入具名的薄只读证据边界，归一可信稳定身份、当前入群代次、从join到本次核对的完整合规原帖区间/首帖、认领和订单/发货各自覆盖/来源/观测/修订。可复用07/08已有严格事实；若已有事实足够，不为抽象新增模块。SCRM缓存join_time或本地事件集合不证明完整历史，不提供人工填joined/first/complete的表单。正式提供方未知则不猜URL、opcode或来源。

首帖、未到窗口、超期、无真实join、缺原帖历史/认领/订单覆盖、当前帖不可推荐、静默及通道缺项分别读回。08已确认claim仅抑制、不是成交；已核实订单/发货另标，退款/撤销不恢复既有资格。缺完整正向历史不能吞掉已核实的负向事实；未处理但已接受的精确原生claim在提交前仍应抑制。

只有窗口内再次发布合格且当前可推荐的新帖才可尝试。保存/启用/页读取/证据恢复/静默结束/重启不补发旧帖。submitted、failed、unknown或中断占位保持原名额和原键；确定未提交可保留名额，但同帖不重新尝试，后续合法新帖按既有规则判断。

正常预览/实际正文消费03有效new_seller文案及renderer，计划与prepare读源前后比较实际来源/适用版本，同时再核当前route/epoch/启用代次、身份、当前帖/认领/订单和暂停。页面保留入群代次/区间/首帖/触发帖、分类覆盖、源观测缺项、实际正文版本和有限原始回执，不能以读取时间冒充源观测。

## 完整产品锁预准

```text
middle_platform/wecom_new_seller.py
middle_platform/wecom_new_seller_evidence.py
middle_platform/wecom_group_outbound.py
middle_platform/wecom_group_channel.py
middle_platform/config.py
middle_platform/server.py
middle_platform/runtime_readiness.py
middle_platform/web/workbench/admin.js
integrations/scrm106/scrm_wecom_group_native.py
integrations/scrm106/wecom_customer_service_demo.py
```

具名 evidence 文件仅在现有07/08事实不足以归一既有reader时新增；不建通用provider加载器。其它共享文件仅补本用途及标准装配。rules已有参数/API、business已有capture/run、08产品默认只读；具体公开断点先申请精确扩锁，不拿SCRM缓存凑complete。

新增 `tests/test_workbench_connectivity_new_seller_reminder.py`、`tests/test_workbench_new_seller_reminder_ui.py`；精确相邻可改 `tests/test_workbench_wecom_new_seller.py`、`tests/test_workbench_connectivity_reply_text.py`、`tests/test_scrm_wecom_group_native.py`。其它旧测试先只读运行必要接缝。说明限 `docs/wecom-new-seller.md`、必要 `docs/integrations.md` 和本票 `evidence/19-new-seller-reminder.md`。

## 公开验收与交付

主成功：connected配置自定义自然日窗、有效文案并启用→独立合成权威reader提供真实合成入群/完整历史→持久SCRM首帖/outbox→标准full及05/08入盘，首日不发→第4日另一合法新帖→现有run→具名双端new_seller用途→合成provider捕获精确quote且无@→持久回执及正常页面。原帖必须来自正常回调链，不能预造已完成记录或把本地事件集硬称权威历史。

配对核第3/4/14/15日及00:00、已保存窗口、继承/覆盖文案、join/rejoin/各类覆盖缺项、首帖/当前帖绑定、pending claim、shipment/退款历史、读中撤群/变条件/商品/文案、静默与重启不补发、同卖家并发两帖与不同群独立、超时/错回显/中断名额防重。保留08claim≠成交且仍抑制，不能以更名修正放行提醒。

只跑专项与必要14quote用途隔离、03有效文案及01/02恢复接缝。同最终产品实际Orca浏览器使用 `ORCA_CONNECTIVITY_NEW_SELLER_BROWSER=1` 和核实的 `ORCA_BROWSER_WORKTREE`，随机回环/临时库、密码stdin，finally关自建页与服务，不focus、不碰受管端口。

只票分支commit/push，提交带 `[skip ci]`；CI不查询/触发/重跑/等待，未执行不计通过。交完整基线/产品/交付SHA、精确远端读回、范围、首次红绿及真实passed/failed/skipped。正式权威join/完整原帖区间、独立认领/订单覆盖、14主动quote及本用途机器权限未核则真实提醒未就绪，合成成功不关闭正式项。不合main、不部署、不启真实规则、不读真库/凭据或调用真实模型/平台/群。主控独立验收、串行集成、必要接缝和push读回后解锁。
