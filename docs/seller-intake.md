# 卖货自报提取与原帖候选

标准 `full` 后端沿用通用 `TradeRecognizer`。卖货与求购共用机型目录和只读 `lookup_phone_models` 工具；正常的求购、修改、取消、完成、售出、客服、澄清、聊天及独立 `answer` 处理继续保留。没有要求目录的旧离线通用识别契约保持兼容。

卖货提取是对商户原话的结构化记录。目录只核对机型，提取结果不创建平台商品、不修改库存或价格，也不证明可售、订单或成交。

## 从原消息到页面

已有企微入站接受原生事件后，按原路由和批次处理。识别结果中的 `seller_intake` 随批次持久保存；来源详情、人工待办和审计沿用现有接口，不增加另一套接入或调度入口。

- 「运行记录 → 识别批次」的运行链路显示每件自报、原始识别与当前有效处理。
- 待核批次形成「核对卖货提取与原帖」待办。来源详情保留逐项原因和原消息。
- 「业务中心 → 本群商品原帖」按原生事件保存原帖、短链、卖家和逐件提取；展开卡片可核对报价、数量、机况及目录依据。
- 货源列表分别显示平台价和自报报价；缺少平台价格时显示待核对。
- 现有运行状态中的「机型目录」读回配置声明、实际加载情况和安全的目录状态摘要。`contract_verified=false`，不把已加载标成正式业务验收通过。

## 识别与证据契约

通用返回形状为 `{intents, purchase_intake?, seller_intake?}`。只有核验通过的卖货进入有效 `intents`；其它已通过的业务意图继续独立处理，卖货待核不吞掉同批合法求购或澄清。

`seller_intake` 保留：

| 字段 | 含义 |
| --- | --- |
| `status` | `recognized` 表示自报提取依据已核对；`needs_review` 表示至少一项待核 |
| `model`、`catalog_sha256`、`catalog_status`、`lookups` | 当次模型、目录摘要与查表记录 |
| `intents` | 安全保存的原始卖货提取副本 |
| `items[]` | 每件的意图序号、来源事件、原链接、完整原文、原提取、状态及原因 |
| `items[].effective_intent` | 仅通过项具备的有效卖货意图 |
| `collection_failures` | 原帖收集或关联失败的持久原因，由业务处理补充 |

卖货字段包括机型原词、品牌来源、目录编号、版本和明确的规格；可选自报报价、数量、机况原话及属性。支持的结构化属性为电池健康、是否原机、所在地、购买渠道和保修天数。未说明的数量、报价或规格不补默认值。

每件须绑定一个唯一原消息，链接与该消息实际提取的唯一链接一致。`item_text` 保存该件连续原文；同帖多件分别提供片段，可以共用原消息和短链。`price_evidence`、`quantity_evidence` 和 `attribute_evidence` 分别核对数值、语义与逐商品归属。合法数字、原文中出现过某个数值或目录候选都不足以证明归属；跨帖、跨件借用价格、数量、版本、机况等转待核。未覆盖的表达、否定、范围或无法配对的条件保守待核。

`quoted_price` 表示单件自报价格。原话含总价、总计、合计、打包或整批等总额时，只接受原文明示的逐台单价证据；总额本身保留原话待核，不按邻近金额猜归属，也不除以数量换算。原文明示「数量2台 单价1500元 总价3000元」时，可保留其明示单价 1500；只有总价时不补造单价。

原提取中的非有限数值递归保存为 `{"invalid_number":"NaN"}`、`{"invalid_number":"Infinity"}` 或 `{"invalid_number":"-Infinity"}`，界面显示无效数字。相关卖货不生效，原始证据仍能严格 JSON 序列化；混合求购批次的 `purchase_intake.original_intents` 使用一致的安全副本。

## 待核与原帖边界

缺链接、来源不唯一、目录不可用、机型未唯一确认、字段不合法、证据不一致或显式歧义均保留待核。常见原因包括 `product_link_missing`、`source_unverified`、`catalog_unavailable`、`model_unresolved`、`seller_schema_invalid`、`item_evidence_unverified`、`price_evidence_unverified`、`quantity_evidence_unverified`、`attribute_evidence_unverified` 和 `recognition_ambiguous`。

原生事件、群、账号、绑定、稳定卖家身份或发布来源不足时，以 `seller_original_unverified` 留待核。仅提取成功不能绕过原帖收集的来源和身份门槛。

一帖明确多件保存为一条原帖和多份 `seller_items`，标记 `multiple_products_need_review`。现有平台证据只支持单件关联时，不把它伪造成多个平台商品，也不调用单件读取器把整帖证明成一个可推荐商品。恢复批次仍保持待核。已有认领、群失效等排除证据保持 `excluded` 优先；自报待核不能把它降为未知或恢复可推荐。

重复原生事件不新增候选、待办或动作；重启保留原文、提取和决定。断连补同步只补入站，仍受既有恢复事件禁自动外发的约束。

## 本人报售与状态核对

本人报售复用既有 `mark_sold` 动作。05 的正常卖货仍只收录原帖，不创建发布记录或写平台。合法报售到达时，须由原文短链或已有发布记录唯一关联本人、同群、同账号和绑定的持久原帖，并由当前原帖证据核实唯一商品；随后只查询本人在该群的实际库存。显式 `publication_id` 失败不回退另一个原帖；显式 `product_ids` 与原帖冲突、另一商品即使属于同卖家同群、同短链存在多个原帖或一帖多件待核时，均不能扣减。

仅通过核验的原帖可形成稳定的本地报售关联锚点。它保留原帖事件、原消息、批次、短链、四维路由和关联版本，重复入站或重启不另建一份；界面明确 `source=seller_report`、`platform_order=false`。锚点不能作为新建平台商品或订单的证明，也不提供恢复发布等普通发布操作。聊天中的独立认领 `1` 只作认领证据，不触发报售。

库存的 `permission_checked=true` 只证明读权限。报售还要求同一次库存快照显式提供内部 `sale_permission` 合同：操作为 `mark_sold`，当前允许，本人卖家、范围、原群和已有原路由一致，精确列出商品及对应库存版本，并与查询回执来自同一权威来源。缺写权限、数量不可靠、超出库存、商品版本不明或原帖关联不足时不提交。准备、派发前和人工重试均重新核验当前资格、数量、库存版本及预留；原帖证据的关联 revision 不充当库存 CAS 版本。

执行提交与自动、人工核对共用严格回执校验：须对应原动作键、范围、卖家、群、精确商品、报售数量、全部售出标记、预期版本及当前尝试，并具有可信来源、权限核验和实际效果证明。只返回 `confirmed` 字样、接受提交、错动作或目标、超时、部分或冲突均不能把整笔投影为成功。执行与每次核对的有限安全回执分别追加到历史，凭据和任意提供方载荷不展示。

结果未知或已提交时不重新执行；GET、展开和刷新只读。只有同动作核对明确未执行、明确允许沿原键重试且关联及当前尝试核验成功后，才开放人工重试，并再次核当前权限和库存。消息的「确定未发出」不能授权平台报售重试。操作沿用角色、CSRF、当前版本及必填原因；409 刷新后保留草稿，不自动重新提交。

运营可在「运行记录 → 动作与回执 → 卖家报售」查看原帖、精确商品、数量和旧库存快照、写权限依据、提交前复核、同动作核实及安全历史；锚点详情可打开原动作。界面不提供任意商品、卖家或数量的平台写入面板。

## 运行依赖与验证

正常 `full` 构造从 `TRADE_PHONE_CATALOG_FILE` 指定的独立目录加载，模型及凭据由获准部署环境提供。实际模型的数据使用授权、正式目录、商户与群身份、可信原生来源、平台商品/库存/订单证据分别核对；合成成功链不证明这些正式依赖就绪。真实外发和受管部署仍遵守[接入与数据边界](integrations.md)。

本接线的离线测试包括：

```text
python -m pytest -q -rs tests/test_seller_intake.py tests/test_workbench_connectivity_seller_intake.py tests/test_workbench_seller_intake_ui.py
python -m pytest -q -rs tests/test_trade_inbound_references.py tests/test_workbench_group_product_posts.py tests/test_workbench_group_product_evidence.py tests/test_posting_publication.py
python -m pytest -q -rs tests/test_workbench_connectivity_sold_reconciliation.py tests/test_workbench_sold_reconciliation_ui.py
```

`tests/test_workbench_connectivity_seller_intake.py` 使用合成 SCRM 持久回调，经标准 `create_app(..., trade_adapters={..., "clock": clock})` 装配实际 `TradeRecognizer` 和目录，再到 connected 工作台。不在构造后补装 recognizer 或目录；真实网络与平台执行被阻断。

需运行实际 Orca 页面检查时，在已核对的独立浏览器容器中设置 `ORCA_CONNECTIVITY_SELLER_BROWSER=1`，并明确 `ORCA_BROWSER_WORKTREE`。测试仅启动票源码的临时回环服务，排除受管端口，后台操作页签，密码经 stdin，最后关闭自己的页签与服务。五类批次及原帖卡片检查为成功多帖、一帖多件、缺链接、无效数字和总价待核。具体版本、命令、真实结果与正式缺项见[05 接线证据](../.scratch/workbench-feature-connectivity/evidence/05-seller-intake.md)。

报售的实际页面专项使用 `ORCA_CONNECTIVITY_SOLD_BROWSER=1`、明确的 `ORCA_BROWSER_WORKTREE` 及可选 `ORCA_SOLD_EVIDENCE_DIR`；正常登录后从记录打开未知报售，填写原因核实同一动作，再重启并从列表重开读取历史，最后关闭自建页签与随机回环服务。报告与截图见[10 报售证据](../.scratch/workbench-feature-connectivity/evidence/10-sold-reconciliation.md)。

合成权限、库存和页面验收不证明正式提供方已经支持报售。正式报售含义、原子版本比较与写权限、部分操作及共享库存处理、幂等保留、同动作核对和原键重试合同仍须由提供方材料核实；缺失时真实写入保持阻塞，受管更新与真实平台操作另行授权。
