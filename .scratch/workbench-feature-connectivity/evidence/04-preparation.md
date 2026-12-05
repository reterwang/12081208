# 04下一整票只读准备与12并行候选

日期：2026-12-04，Asia/Shanghai。此为Sol辅助只读审查的准备记录，不是正式派单、产品补丁、写锁授予或验收通过。依据03候选`232fad0c6fbc3071bdee25d5723c1f803ff738ce`及原脏只读资料；03因新增P2返工，全部锁保留，当前Task `task_e106bc71f832` / Dispatch `ctx_984395a55594`。实际04须在03最终独立验收、串行集成复验及push精确读回后，重新固定已验收产品SHA。

## 04候选完整最小范围

产品候选：

```text
middle_platform/contracts.py
middle_platform/phone_catalog.py
middle_platform/purchase.py
middle_platform/recognition.py
middle_platform/business.py
middle_platform/server.py
middle_platform/wecom_group_rules.py
middle_platform/scoped_inventory.py
middle_platform/web/workbench/app.js
.scratch/workbench-main-switch/sample_inventory.py
```

既有测试候选为`test_catalog_purchase_trade.py`、`test_purchase_schema.py`、`test_trade_business.py`；新增候选为`test_purchase_model_options.py`、`test_workbench_model_options_ui.py`、`test_workbench_connectivity_demand_lifecycle.py`及04本票证据。实际派单先核对完整验证写锁，运行既有更多测试不等于授予其写入权限。

- 标准server构造TradeRecognizer目前不传目录，只有专用`/internal/recognize/purchase`加载目录，不能仅在fixture注入识别器后宣称标准full入口接通。
- API/remote/bridge/runtime当前detail/decide已透明传条件、版本和决定，connected detail已覆写synthetic，不机械占这些产品锁。发现确切断点再交Sol最小扩围。
- 不包含seller.py、GroupMessageSupplies、SCRM主入口、07正式平台协议或运输/回执；不以多机型任选替代04完整事项生命周期。

## 原脏选择性复用，不整文件迁入

先在协调机重新核对原HEAD、具体diff与文件SHA256，再由Sol准备惰性补丁/逐方法资料及manifest作为共享文档提交；不能从原脏目录整包复制或将旧通过数计为本轮结果。

- contracts仅取过滤验证、filter_branches/query_goods_options/match_conditions及结构条件校验；分支失败、权限不足、属性未知和覆盖不足必须保持unknown。
- phone_catalog/purchase仅取有界贸易品牌规则、任选schema、各项独立目录证据、原词及共同条件；不按任意数字推苹果、不以目录属性替用户改颜色/容量。
- recognition仅取有界查表、CatalogPurchaseTradeRecognizer条件映射及明确失败证据。旧CatalogTradeRecognizer只有purchase→seller，会吞修改、取消、客服、澄清，不迁入。标准full仍保留通用TradeRecognizer的全部意图、answer及安全失败结果，把目录核验接到新求购而非替换唯一识别器。
- business仅取条件互斥替换、逐分支查询、来源证据及受限重新识别，不迁seller路由；重新识别检查已生成事项/动作/人工决定，不能仅查一个字段。
- rules仅取_conditions/_match/_lookup及未知结构条件持久化；不迁group-message人工货源分支，保留03有效文案/版本及修复后的首查门禁。
- app仅取extraConditionFields、editableFilters、任选显示/编辑、原识别证据、formConditions及受限重新识别；不迁seller展示/表单，保留03预览消费者。
- sample/scoped仅取条件证据、逐分支查询及unknown语义；不迁旧硬编码预览，保持声明、历史hold、独立数据及原帖绑定。
- 旧model-options测试去除seller导入和两个seller用例；合成SCRM连接逻辑应改成新04独立测试，不整搬旧部署脚手架。排除model-check.json/check_model.py、真实模型结果、凭据、数据库、runtime及私有绝对路径。git apply --check仅是机械可应用，不是验收。

## 必须补的标准full生命周期

新求购/补充/修改/取消/完成按当前发言者、同群及唯一事项关联，多事项/跨人/跨群不误改；任选共享一个总量、逐分支核验并去重，任一分支缺证据不判empty。普通UI纠正/拆并/结束须原因和版本，原识别与有效条件分开读回；人工决定后旧模型/队列/证据不得覆盖，保留01/02未来起点和恢复不补发。

已核实标准`TradeService._merge_demands()`尚不并集source_batch_ids、不处理显式合并数量，而演练WorkbenchTradeService另有覆写；04须统一标准business语义并验证全部来源、数量、剩余量和来源版本，不用演练runtime绿测冒充full验收。

正常合成SCRM回调→原文/待交接持久化→标准full→connected HTTP→真实Orca浏览器，重复事件零重复事项/动作；客服成功/人工/异常、澄清安全/不安全/异常和专用识别无法处理后的通用分流都要覆盖。Node假DOM不替代浏览器。

候选只读回归矩阵：

```text
tests/test_purchase_schema.py tests/test_purchase_agent.py tests/test_purchase_model_confirmation.py tests/test_phone_catalog.py tests/test_catalog_purchase_trade.py tests/test_purchase_model_options.py
tests/test_trade_business.py tests/test_trade_demand_continuation.py tests/test_trade_demand_source_fidelity.py tests/test_trade_target_ownership.py tests/test_trade_media.py tests/test_workbench_model_options_ui.py tests/test_workbench_connectivity_demand_lifecycle.py
tests/test_scoped_inventory.py .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_local_reply_backend.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_reply_text.py
```

## 04完成授锁后asus16并行frontier

- **12是可完整不交锁的优先候选**：群发消费者在admin.js，bridge目前group_sends=None，可在桥接独立接线而不必改04的app/business/contracts/server。候选产品config.py、workbench_group_send.py、workbench_bridge.py、admin.js、SCRM wecom_customer_service_demo.py及新增scrm_manual_group_send.py，另给原群发测试和两个专属测试/12证据。API/remote已有转发不机械扩锁；真实需碰04任一文件则先由Sol整票裁定，不持半票等待。
- 12已发现现存绑定发送器用`weiling_exec_command(11029, {conversation_id, content}, client_id=..., bound_only=True)`的代码接缝；这不是当前提供方权限/独立机器鉴权/正式路由就绪或真实收件人可见性的证明。不能放宽仅固定整改正文/source_event_id/提醒开关的MiddlePlatformExecutor来借道公告；应独立人工公告鉴权、开关、精确四维路由、持久占位和回执。正式依赖证据缺项继续准确留存，隔离契约实现不冒充正式成功，真实提交/收件人25另授权。
- **20不认证为与04完整不交锁**：每群巡检/提醒配置与真实模式读回仍需修app的单一mode/group_id及managed多群“未配置群”摘要；另造admin整套页面并隐藏旧入口是重复实现，不以此制造表面并发。
- **22必须等04 app锁**：bridge虽输出notification_delivery，app只渲染标题/摘要/时间/事项，不消费投递动作；有限状态、回执、追溯及适用受控重试须正常UI，不只派飞书后端或凭据检查半票。

上述均未派发、未执行、未改原脏目录，不新增业务前置。03修复最终版解锁后，Sol重新核实04全锁、12全锁/真实契约及两机实际身份Git基线再决定并行。CI本轮经用户豁免而非通过，所有新提交适用时[skip ci]，25不扩权。
