# 07 平台查询与证据：完整本机接力派单

主控已在05独立验收、串行集成、3个必要接缝通过及push精确读回后授本票完整写锁。沿用Run `run_9a35a14b3d78`和唯一总PR #10，不伪造远程Task/Dispatch。

实际基线：`ad9c94359404de897cf554239e127ef509420cdc`，其中已验收产品集成为`baf2e603de649a4ab74e261c1d9b1234ddfb8aa6`，随后仅05说明文档更正。独立票树`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-07`、分支`codex/connectivity-local-07`已由Sol创建并核对HEAD与干净状态，执行者`/root/running_adapter_audit`。主控树后续纯协调文档不要求反复合入；产品集成变化才按影响验证。执行前再次核对完整SHA。

## 必读与已作决定

读取根AGENTS、GLOSSARY、docs/agents/issue-tracker.md、docs/integrations.md、父spec、issues/07-platform-queries.md和CI决定。只读准备位于主控树真正忽略的`runtime/07-local-preparation.md`，执行机使用主控给定的绝对路径；它不是已交付功能或当前行号承诺。

- 原`test_trade_business.py`中所有有权群库存与镜像去重是有效旧契约；保留跨授权群查询及“其他可查看货源”，不能机械给所有调用加group过滤并删旧断言。
- `test_trade_group_priority.py`的真实`TradeRecognizer`工具同样保留所有有权群查询，当前群仅作可信排序/群小计。回执区分实际`all_authorized`查询范围和`preferred_group_id`；模型不能覆盖viewer、group或seller，不把07范围保护解释成一律本群过滤。
- managed本群原帖由精确路由已收录原帖及其独立证据判定，平台库存的group字段不能替代本群原帖货盘。模型工具继承可信发言人和查询范围，不能让模型自填身份、群或卖家扩权。
- `SemanticTradeBackend`是我方协议，不是正式提供方的已发布接口。未找到实际提供方身份、权限、分页、时效或短链契约时，继续本方归一化、隔离成功接线和失败保护；正式依赖保留阻塞，不能猜URL/字段或把本票整票关掉。
- 不发明业务TTL，不把我方查询时间当提供方观测时间，不以`permission_checked=true`代替完整覆盖；失败只保留当前范围和脱敏原因，不强求伪造成功证据。
- 本票已授锁实施；下游只可消费后续经主控实际验收集成的明确代码合同，不能凭本派单解除依赖。隔离接力与正式整票关闭分别登记，见`decision-code-dependencies-2026-12-05.md`；正式外缺原样传递，不计本票完成。

## 已核实的旧跨群事项测试兼容

07相邻回归发现`test_trade_group_priority.py`的五例仍预设“跨群及私聊的同条件新求购自动合成一项需求”。主控在未含07改动的固定`9d45c2fae85441909462698ea6f5fc5581c94b0e`独立复现同样**5 failed、14 deselected、5.65秒**，报告在忽略的`runtime/connectivity-acceptance/07-baseline-group-priority.xml`。这不是07来源保护导致的失败。04已批准并实现同本人、同群/四维来源、唯一事项关联；不能为兼容旧夹具放松产品归属。

允许在已授锁的该测试文件精确更新这五例及必要Harness选择器，保留其真实跨授权群查货、preferred仅排序、转发、原条件、库存镜像冲突、无伪跟进及数量阳性：按实际群选择独立需求，不能继续强求全库只有一项；跨群/私聊新求购验证各自独立且不改原需求。原跟进用例如需只观察原群需求，可通过已有公开decide暂停新增私聊需求，再保留原群/可选私聊实际通知目标和额度断言。镜像冲突用例应逐项核对所有独立需求零错误跟进/额度，并保留原需求fingerprint/token不变。不能删除这五例、跳过、改成unknown，或修改业务代码恢复跨群隐式合并。首次候选失败和基线复现须在本票证据分别记载。

## 冻结前已核实的兼容与历史接缝

主控在不含07产品的干净`ee07ec0ee518ac8313a505821e9bd509d25cb803`运行`.scratch/workbench-main-switch/test_sample_inventory.py`，**43 passed、8.19秒**，报告`runtime/connectivity-acceptance/07-baseline-local-sample-all.xml`；相同最小规则阳性在07可变树已复现失败。不能把本次11个连锁失败当作旧夹具问题。`LocalSampleInventoryBackend.resolve_member().dataset_id`是身份审定集，`backend.dataset_id`是商品集，两域不要求相同。保留真实sender/group/scope及来源冲突保护，去掉跨域强制相等假设，不更改身份授权或样本fixture。

owner已用既有`test_workbench_runtime.py::WorkbenchRuntimeTests::test_supplier_reference_partial_and_all_sales_refresh_the_live_catalog`复现合法example.local商品引用在严格解析后失效（1 failed、25 deselected、1.56秒）。批准窄扩锁`middle_platform/workbench_runtime.py`，只改`WorkbenchBackend.resolve_product_reference`：已通过原有语法、集合及权限核验的别名返回时，将嵌套`query_evidence.reference`与外层同步为实际请求的原literal reference。不改其它方法，不伪造来源/覆盖或放松严格解析。该既有阳性测试允许必要补强，不能删除或改成unknown。

最后相邻接缝暴露共享测试适配器新增严格证据后的两处来源包装不一致，批准精确测试扩锁：`test_workbench_connectivity_demand_lifecycle.py`两处只覆盖flat source的多余wrapper移除，直接用已归一的shared Backend，保留标准持久SCRM及多机型共享数量/结构化缺项全部断言；`test_workbench_wecom_reply.py`仅`sample_goods`同步该样本fixture的嵌套sample domain/dataset并移除冲突synthetic标志，保留实际source/version/完整覆盖及vendor原消息ID、旧源/歧义/零发送阳性。不能以批量填verified/complete或产品放宽source_conflict代替兼容。

不可变历史需经公开correct/associate重查询和重启验证：同一原帖、source_message_ids和商品先后三个可信来源版本，中间回执仍可读；同一受控时刻连续不同条件的完整空集均保留原condition_version和receipt。复用现有audit，以实际条件/关联/安全回执区分事实，重复同一事实仍幂等；普通publication的完整空集、价格冲突或unknown也不能只更新当前值而丢历史。不建新证据库，不以advance时钟或换原帖规避碰撞。预审是可变树静态报告，最终通过只据固定SHA。

## 完整写锁

```text
middle_platform/contracts.py
middle_platform/business.py
middle_platform/recognition.py
middle_platform/scoped_inventory.py
middle_platform/sandbox_state.py
middle_platform/web/workbench/app.js
.scratch/workbench-main-switch/sample_inventory.py
```

新增测试可写`tests/test_workbench_connectivity_platform_queries.py`和`tests/test_workbench_platform_queries_ui.py`；必要精确相邻测试范围为`test_trade_business.py`、`test_trade_inbound_references.py`、`test_scoped_inventory.py`、`test_trade_sandbox_runtime.py`、`test_trade_group_priority.py`、`test_purchase_model_options.py`。后两者仅为保留已核对的跨授权群真实工具、结构化样本合法正例及其准确fixture，不删除断言或把阳性改为unknown。`sample_inventory.py`只补当前指纹固定且完整枚举的查询来源/覆盖证据，不改成员/路由/发送或其它脚本流程；保留顶部USER_CONFIG与CLI覆盖。说明仅`docs/integrations.md`和本票`evidence/07-platform-queries.md`。其它文件只读；确需修正已有fixture时先向主控给出具体失败、旧契约与最小扩锁，不批量放宽校验或更新无关断言。

标准工厂已有`trade_adapters`，不机械扩大server/config/run_business范围。只有正式具名提供方契约和所需标准装配明确后，主控才批准具体新增provider及实际必要装配文件。不创建任意插件加载器、新查询服务或库存后台。

## 必须交付的行为

1. 通过标准`create_app(settings, trade_adapters=...)`及正常公开业务/原帖入口，继承可信稳定商户、群和卖家上下文查询；结果按既有旧跨授权群与本群语义分别解释。原短链仅解析当前原文来源，保留原引用、稳定商品集合与卖家/群，不抓取任意用户URL，不用条件相似搜索代替解析。
2. 查询只在具备可信权限、完整范围/覆盖和所需事实时确认empty；省略products、分页不全、来源不明、权限/身份冲突、分支失败或覆盖不足均保留unknown及安全原因，不生成无货承诺。正例与同范围可信完整空集必须同时验收。
3. 形成明确标为本方归一化的安全查询证据，保留提供方/数据域、实际条件、viewer、适用群/卖家、覆盖、源观测依据、我方查询时间和脱敏结果。字段必须由获准适配器真实证据映射，不能称为正式接口本来提供的字段。未知证据不填默认完整值。
4. 当前条件的match_check可读回安全原因及查询证据；条件变化和重新查询后，旧条件的回执保留在现有不可变审计，不能套用当前条件。复用现有TradeStore与审计，不预造第二套证据数据库。
5. 正常publication详情显示既有`reference_receipts`及原短链/商品/卖家/群/目录或源版本/权限/我方解析时间；正常求购详情与完整链路展示实际查询证据和matched/empty/unknown。样本、合成和正式来源明确区分，不将自报或样本冠名正式库存。
6. 员工确认、昵称或档案改名不改变业务权限；买家仍以自己的凭据访问，认证及买家页面的整票改动留11。卖货/报售写入留10，本群证据留08，原生寻址留13。
7. 同最终源码，合成SCRM持久交接→标准full→connected从正常页面查看成功、有权卖家查询、完整空集、缺覆盖/无权/超时/来源冲突及短链证据；重启保留回执，重复事件不扩大查询或生成重复动作。仅预构造服务或Node假DOM不能替代标准装配及实际浏览器。

## 验证、交付与停止条件

先公开入口红测，再按最小纵向行为修复。复用现有隔离Python3.12与可信合成依赖；先新专项和UI，再必要业务/短链/样本/04与05接缝；不机械重跑已验收12或全仓矩阵。实际Orca浏览器用`ORCA_CONNECTIVITY_PLATFORM_BROWSER=1`和主控已核实的`ORCA_BROWSER_WORKTREE`容器，不用会被SCRM夹具清除的`SCRM_*`标志，finally关闭自建页与随机回环服务，不focus。

CI已明确豁免，不触发、重跑、查询或等待Actions，未运行不记通过，提交带`[skip ci]`。不合main、不部署、不启用真实规则、不读取正式凭据/库、不调用真实模型或平台、不群发。原脏树只读保护。

只在票分支提交推送，交付固定基线、最终完整SHA、精确远端读回、实际diff、首次失败/修正、passed/failed/skipped分列与正式依赖缺项。产品集成变化须同步必要验证，纯主控文档不无限追赶。只有Sol独立验收、串行集成、必要接缝和push读回后释放锁；正式提供方未知时保留未完成，不以缺项解释页面替代真实成功。
