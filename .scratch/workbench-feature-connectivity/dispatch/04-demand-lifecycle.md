# 04求购生命周期与人工纠偏：整票实施

你是laptop32的Orca Terra执行Worker，只负责04整票；Sol为唯一主控/集成写入者，Run `run_9a35a14b3d78`，唯一总PR #10。不是要求仅做多机型任选，也不承接05卖货或07正式平台。此派单已准备，**仅在Sol确认指定机器可用、完整授锁及启动回执后执行**，不能从文档存在推定已启动。

## 开工SHA与完整锁

- 正式远端`https://github.com/reterwang/automated-group-operations.git`，固定完整基线`a612d989ebcd786315b69a352ff78c676e125db9`；产品祖先`41f96bdbb0dde9cec9cf5a73b24eb3c9428138e8`已验收01/02/03/23，03原P2闭环、全锁释放。a612仅增加协调资料。
- Worker写入前核对HEAD精确等于基线、检出干净、origin正确及后台Git/隔离依赖/默认Codex可用；不一致问Sol，不reset/switch旧目录。只用Orca创建的新独立工作树，不自行复制源码或访问协调机原目录。
- 必读AGENTS、GLOSSARY、tracker/triage、docs/integrations及程序spec/brief、`issues/04-demand-lifecycle.md`、`decision-ci-waiver-2026-12-04.md`、`reuse/04-purchase-options-reference.md`及`evidence/04-preparation.md`。当前自足派单覆盖历史草案/只读准备的版本和授权。
- **CI本轮经用户明确豁免，不触发/重跑/查询等待Actions，未运行不计通过。** 后续commit/merge消息适用时`[skip ci]`，不改workflow/Actions/付费/分支保护、不重写旧提交。必要独立审查、测试、同版浏览器及接缝不减少。25未授权。

产品完整写锁仅：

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

既有测试写锁：`tests/test_catalog_purchase_trade.py`、`tests/test_purchase_schema.py`、`tests/test_purchase_agent.py`、`tests/test_purchase_model_confirmation.py`、`tests/test_phone_catalog.py`、`tests/test_trade_business.py`、`tests/test_trade_demand_continuation.py`、`tests/test_trade_demand_source_fidelity.py`、`tests/test_trade_target_ownership.py`。预准新增`tests/test_purchase_model_options.py`、`tests/test_workbench_model_options_ui.py`、`tests/test_workbench_connectivity_demand_lifecycle.py`，说明文档`docs/purchase-model-options.md`及本票证据`evidence/04-demand-lifecycle.md`。

不改seller.py/GroupMessageSupplies/SCRM主入口/人工或自动运输、API/remote/bridge/runtime/admin/config、其它票或主控文档。现有detail/decide透明传递已可复用；确有断点先问Sol最小单文件扩锁，不先写，不拆前后端半票。12预备锁config/group_send/bridge/admin/SCRM主入口与本票无交集，若需扩至对方锁必须整票由Sol调度，不能抢写。

## 已审查的复用资料，不整包迁入

`reuse/04-purchase-options-reference.md`已包含原源字节SHA256、惰性分支查询/互斥替换/UI解析片段、明确排除项及尚缺的full主干。原目录其它写入者将HEAD推进095b1df且仍有未提交工作，**不能cherry-pick整个混合提交**、整文件复制或冒认旧测试为本轮通过。资料只用于适配最终SHA，非已验收实现。

不迁旧CatalogTradeRecognizer：它只有purchase→seller会吞revise/cancel/customer_service/clarify。保留通用TradeRecognizer全部意图和answer，在新求购处接目录确认；不能只在fixture注入专用Recognizer就宣布标准full接通。server标准构造当前未传目录，本票必须完成真实正常构造路径。

## 必须完成的整票行为

1. **全生命周期/归属。** 新求购、同本人补充、修改、取消、完成均走正常标准full入站，按稳定发言人/同群/唯一事项关联。多人、多事项、跨群、伪造demand id、条件冲突或无唯一关联时明确待核/澄清，不误改任何其它事项；完成与取消、已成交剩余量分别准确。
2. **条件忠实和任选。** 保留原文、原识别证据和当前有效条件；容量/颜色等任选、明确不限、版本/型号等结构条件不丢失。可接受多机型是一个求购共享总量，逐分支独立目录和查数证据，去重同一库存，任一分支失败/覆盖不足/属性未知保持unknown，不判empty。目录不改用户条件，不把未消歧候选自动选为确定机型；单值/任选修改互斥且人工可准确读回。
3. **客服和澄清保留。** 标准full通用识别主干仍处理已有客服/澄清/修改/取消/完成；专用识别只覆盖获准新购，不静默吞分支。不确定/异常有持久原因/人工结果，模型输出不能直接触发外部写入/发送；成功、安全拒绝及异常路径均测试。
4. **正常页面人工纠偏。** 正常事项详情能纠正条件、拆分、合并、结束，必须原因和当前版本；冲突保留草稿，不绕CSRF/角色。原消息和系统识别不被覆盖，与生效条件/最新人工决定分别展示；不是只新增孤立后端端点或Node假DOM。
5. **标准合并完整性。** 已确认`TradeService._merge_demands()`没有并集source_batch_ids及显式合并数量，只有演练WorkbenchTradeService覆写做了。标准full统一全部来源、数量/剩余量、版本和归属；验证来自每个原消息的读回及变更保护，不用演练路径绿测替代。拆分/结束同样保持来源与动作追踪，不丢原事项。
6. **人工优先与旧动作守卫。** 人工纠正后按新条件重查；旧模型/排队/快照/版本结果不得覆盖人工条件或继续用旧条件提交。受限重新识别不能覆盖已生成事项/发布/排队或已提交动作/人工决定；不为重识别重放旧入站。保留01/02未来起点/暂停/恢复零旧补发、03有效文案与原key、23原时序及仅入站恢复。
7. **真实完整构造的隔离联验。** 使用合成SCRM回调→原文/待同步持久交接→既有中台入站→标准full识别和事项→connected HTTP→实际Orca浏览器。无需改SCRM组件但要执行现有真实代码层。重复事件不重复事项或动作，断连恢复原时间/零自动外发，不以直接seed事项或simulation替代主验收。

## 验收矩阵与证据

按tdd写真实当前缺口红测再实施。项目隔离Python3.12.13/已有Node24.22.3，清SCRM/WeCom/Trade/Middle Platform/Autoloop/Q13/工作台及NODE_OPTIONS覆盖。使用独立数据/回环端口/合成adapter/可控时钟，禁止真实网络模型/平台/通知或群外发；不读正式库或密钥，不触碰19483/19484/18082/18079。

至少执行：

```text
python -m pytest -q -rs tests/test_workbench_connectivity_demand_lifecycle.py tests/test_purchase_model_options.py tests/test_workbench_model_options_ui.py
python -m pytest -q -rs tests/test_purchase_schema.py tests/test_purchase_agent.py tests/test_purchase_model_confirmation.py tests/test_phone_catalog.py tests/test_catalog_purchase_trade.py
python -m pytest -q -rs tests/test_trade_business.py tests/test_trade_demand_continuation.py tests/test_trade_demand_source_fidelity.py tests/test_trade_target_ownership.py tests/test_trade_media.py
python -m pytest -q -rs tests/test_scoped_inventory.py .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_local_reply_backend.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_connectivity_runtime.py tests/test_wecom_workbench_ingress.py
node --check middle_platform/web/workbench/app.js
git diff --check
```

未授写锁的相邻测试仅执行；既有不支持条件的旧预期应准确更新为支持后的成功/unknown及证据约束，不删除仍成立的未消歧/不安全反例。最终版本使用**实际Orca浏览器**在connected正常页验证原消息/识别/当前条件、纠正/拆并/结束、原因和版本冲突、重启读回及旧动作不覆写；Node假DOM/纯API不替代。先读当前browser技能，不focus、密码stdin、清ORCA_ENVIRONMENT/ORCA_PAIRING_CODE、PowerShell refs单引号。

证据本票Task/Dispatch/基线/分支/最终完整SHA、完整diff及真实命令，首次失败和修正、passed/failed/skipped/cancelled分列，重复测试不累加。适用独立SCRM浏览器跳过或缺正式目录/模型/平台证据分别记，不用替身宣布正式依赖或收件人成功。完整启动联验仍归01/24，正式操作25另授权，不以此少做04标准入口合成联验。

## 交付与停止条件

仅本票独立开发分支获准commit/push，不推main/总集成、不另开PR。缺Git作者时仅本票准用命令级`git -c user.name=Reterwang -c user.email=Reterwang@gmail.com`，不写配置/认证；消息适用时`[skip ci]`。交付前fetch最新已验收集成产品，有新产品必须合入重验，纯协调文档不无限追赶；冲突/方法/范围交Sol，Merger不代补尾工。

push后精确`ls-remote`读回ref/SHA、基线祖先、干净状态和完整证据，再按preamble worker_done。全锁到Sol独立验收/串行集成/接缝复验/push读回才释放，不能自抢下一票。问题用Orca ask后结束回合等答，不直接向用户问开始/下一批、不换机/模型。standalone脚本顶部USER_CONFIG和CLI覆盖，不增内联注释/单字母变量，不修无关工作。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
