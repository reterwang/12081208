# 05 本机接通只读准备

准备时间：2026-12-05，Asia/Shanghai。

唯一集成树：`C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`。
核对 HEAD：`c24dd09c5322084bd1333f6c018e856092aa7a89`；读取开始时 `git status --short` 为空。
本文件只是主控授权的准备记录，不改变正式票、执行状态或文件锁，不代表05已经开工或验收。

## 授权与复用边界

- 本轮仅只读准备；只新增本文件，不建分支、不提交、不启动服务、不查 Actions、不操作平台或群。
- 04仍独占其产品文件；05只能在主控收取04、明确授锁并固定新的集成 SHA 后实施。本文行号对应 c24dd09，不把04未集成成果冒作当前事实。
- 原目录 `C:/Users/admin/Desktop/AI项目/自动化群运营系统` HEAD 为 `095b1df9603179f192a11f5244bc62ee160deccd`，仍有未提交工作。仅选择性查看卖货相关现有内容，未覆盖、复制整文件或改变原目录。
- 主控明确允许本文件未被 ignore 时保留为未暂存；不改 ignore，不整包 stage。

## 已定位的接线缺口

1. **标准 full 主干只有通用 sell。** `middle_platform/server.py:81` 构造通用 `TradeRecognizer`；c24dd09 的 `middle_platform/recognition.py:18` 有 sell/sold 意图，但没有 `seller.py`、卖货目录校验及 `seller_intake`。05应在04完成的通用主干上补卖货证据校验，不换成旧 `CatalogTradeRecognizer`。
2. **群原帖只保存原文及短链，未保存逐商品抽取证据。** `middle_platform/group_product_posts.py:126` 从 sell 来源映射原帖，`:141` 要求每条消息恰好一项映射，`:160` 保存原帖。两件明确商品共用一个原帖时目前会被跳过。`middle_platform/business.py:601` 对由原帖收集器接管的 sell 直接返回，因此该组合可能变为 processed 而无原帖、无卖货待核。05必须使它成为可核对的逐商品证据加一条原帖候选，或因确有歧义明确待核，不能静默完成。
3. **没有卖货异常的持久处理与详情证据。** `middle_platform/business.py:532` 仅处理 purchase_intake；`:1890` 的 source_batch_details 仅带 purchase_intake。需增加卖货抽取结果、目录摘要、原文来源、逐项待核原因，并用既有 `_issue` 生成可见待办。失败卖货不能吞掉同批已验证的求购、修改、客服或澄清。
4. **现有 UI 只有通用货源和求购目录证据。** `middle_platform/web/workbench/app.js:237` 缺卖货专用待核标题，`:766` 只渲染 purchase_intake，`:506` 批次统一显示原中台业务识别。需展示每件的规格、报价、数量、机况原话、来源与目录候选；自报数量/价格不得显示成已核实库存/平台原价。
5. **就绪状态未区分卖货目录能力。** `middle_platform/runtime_readiness.py:15` 的 batches 仅依赖 platform/recognizer，`:147` 无目录依赖；`middle_platform/web/workbench/admin.js:1174` 已有正常运行状态表。04提供标准目录对象后，05可在既有 batches 状态中读回其加载/缺失状态，不新建第二套调度器或假执行阶段。
6. **不需要新增桥接 API。** `middle_platform/workbench_bridge.py:423` 透明传递业务 state，detail/decide 也沿用现有入口。新增证据可经原有状态/详情返回；不能为05绕过登录、CSRF、作用域和版本检查。

## 最小完整文件锁建议

下列锁只能由主控在04释放后正式授予；不是本准备自行持有。

| 文件 | 05限定用途 |
| --- | --- |
| `middle_platform/seller.py`（新增） | 卖货 Schema、原帖/目录/机况证据校验、规范化结果；选择性复用已有实现 |
| `middle_platform/recognition.py` | 在标准通用意图主干校验 sell，保留所有既有意图及 answer；与04目录工具共用 |
| `middle_platform/business.py` | 持久 seller_intake、逐项待核与来源详情；卖家报售仍沿既有归属/数量约束 |
| `middle_platform/group_product_posts.py` | 精确原帖映射、同帖多件的证据收录及无法收录原因；不降低可推荐门槛 |
| `middle_platform/web/workbench/app.js` | 正常批次/待办/原帖或货源详情显示卖货证据与自报状态 |
| `middle_platform/runtime_readiness.py` | 从实际已加载标准识别器/目录读回卖货依赖缺项，沿用批次运行状态 |
| `middle_platform/web/workbench/admin.js` | 对新增目录依赖给正常页面中文名称及明确缺项展示，复用既有状态表 |

说明文档可新增 `docs/seller-intake.md`。预准新增测试建议为 `tests/test_seller_intake.py`、`tests/test_workbench_connectivity_seller_intake.py`、`tests/test_workbench_seller_intake_ui.py`。

若04最终标准构造已绑定目录，05无需再锁 `server.py`；确认新的固定 SHA 上构造与目录契约后复用即可。无需改 contracts、wecom_group_rules、API、remote、bridge、SCRM主入口、运输或真实配置。

**不默认迁入 `GroupMessageSupplies`。** 05票允许「事项/原帖候选」接通。先把可核对抽取结果与原帖候选接到正常通用链即可；自动把自报帖转成可匹配库存、人工核库新流程、替换群查询器与成交状态写入，不是最小接线前置。若主控决定整合这部分既有成果，应单独核对其批准语义并扩清楚产品/测试锁，不能以选择性复用为名直接带入。

## 旧成果可复用与不可照搬

- 原目录 `middle_platform/seller.py` 已有 SELLER_PROMPT、卖货字段/来源 Schema、逐原消息与目录证据校验、seller_result 和待核原因，适合作为方法参考。已有 `docs/seller-intake.md` 的后半段包含本地结构化库存和人工核库语义，不能不加核对地整篇引用为05已交付范围。
- 原目录 `CatalogTradeRecognizer` 是「新求购识别返回 no_draft 后再跑卖货」；该包装器缺通用 revise/cancel/complete/customer_service 主干，不能替换04已完成的标准 `TradeRecognizer`。
- 原目录 `.scratch/seller-intake-connection/test_seller_connection.py` 的缺链接/型号未解/引用来源不明用例可改写复用，但它使用 `.scratch/workbench-main-switch` 的 ReplyHarness，不是标准 full 主验收。其成功用例还断言不生成 publication，不能与后来文档的 reported 本地货源混为同一已验收版本。
- 现有卖货校验中的原话包含关系和数值边界只是基础。跨帖报价互换、原机/维修证据语义冲突、同帖多机型版本互借，应在新的通用链中保留反例，不能仅信任模型 prompt 或将目录候选当商品身份。

## 建议先红反例与最小验收

以下是拟新增/改写的红测设计，**本次未写测试、未执行测试，不计通过**。

1. **正常 full 构造接线红测。** 不注入替代 recognizer，用脚本化 JsonEndpoint 输出通用 sell 与逐项目录调用；合成 SCRM 回调经现有待同步持久交接、标准入站和批次入口到 connected state/detail。应读回完整卖货证据；当前基线缺 Schema/目录绑定/持久处理。
2. **混帖与同帖多件。** 同一批两条原帖分别为15 Pro/3000/链接A、16 Pro/4000/链接B；断言规格、报价、机况与链接不串项。另测一原帖明确两件、共用链接，保留两份商品证据及一份原帖，不静默丢弃。故意交换来源ID、短链、目录候选或报价依据必须待核，不能采纳。
3. **缺项与异常。** 无链接、目录未唯一确认、错误原生来源、模型/目录失败、无法一一对应的报价，均有 blocked/可见待办、明确原因及原文；不变成 not_seller/processed，也不自动追问/发消息。一个卖货失败不阻断同批其它已验证通用意图。
4. **报售只关联、状态执行留给10。** sold 只作用于同一稳定卖家/群/唯一已关联事项；多个候选、数量不明、他人/跨群 publication_id 待核。05不得新加平台写入或把报价、认领直接记为订单成交；沿用旧授权执行路径的行为另作回归，不扩大它。
5. **持久化与幂等。** 重复原事件与批次恢复不新增候选/待办/动作；重启后 batch、issue、source_batches 证据保持一致。复用01/02/03/23已形成的启动起点、暂停、有效文案和仅补入站约束，不重测12人工公告。
6. **正常页面。** 在 connected 实际浏览器检查业务中心本群原帖/货源、运行记录批次、人工待办、原文及目录候选/待核原因；自报与核实状态准确。缺目录依赖有可见原因。纯返回结构或 Node 假DOM不能替代主验收。

可复用的已有离线接缝：

- `tests/test_trade_inbound_references.py:354` 多来源分离；`:368` 同合集明确不同商品/报价；`:384` 不明或重叠映射；`:418` 人工纠正不能补造链接；`:430` 只读原链接工具与归属。
- `tests/test_workbench_group_product_posts.py:37` 原帖重启保留；`:61` 群/商户/原生证据；`:79` 多帖独立与歧义映射。
- `tests/test_workbench_group_product_evidence.py:73` 覆盖不足；`:118` 引用认领独立；`:188` 同链接不同原帖证据独立。
- `tests/test_posting_publication.py` 原文链接、未知链接和来源回显不降级。
- `tests/test_wecom_workbench_ingress.py` 合成回调、断连持久化、原时间与无自动补发。
- `tests/test_workbench_connectivity_runtime.py` 标准 full 构造及阶段异常隔离；04最终 lifecycle 测试在其集成后复用通用主干夹具。
- `tests/test_trade_media.py` 仅复用已有无媒体猜测/冲突约束；图片能力整票仍归06。

## 仓库接线与正式依赖分别判断

05的通用识别、持久证据、原帖候选和正常页面接线可用合成模型/来源在独立临时库完成，不被07平台或25真实验收阻止。正式运行仍需获准模型与消息数据使用权限、实际有效机型目录、稳定且获准的商户/群身份，以及可信原生来源。

原帖结构化完成不代表可售、库存准确、订单成立或消息已送达；正式商品/短链/库存/订单读取归07/08，报售状态执行与读回归10。协议和离线替身不证明正式适配器存在；本次没有读取正式依赖状态、密钥、运行库或在用服务，不能声称这些依赖已就绪。

本准备完成仅表示05最小方法与测试入口已定位，正式票仍保持原状态，04锁仍不触碰。
