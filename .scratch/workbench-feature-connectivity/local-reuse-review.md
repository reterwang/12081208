# 原脏工作只读审阅与选择性复用

日期：2026-12-04；Sol只读探索辅助审阅。原目录仍是main@`0abb8671d355bef731d2a7fbc6d7c6c9beddefb5`，存在18个tracked脏文件及未跟踪成果。未修改、stage、提交或清理原目录；未复制私有运行数据和凭据。本次仅发布授权文档，不把原脏源码当首批共享产品基线。

## 首批裁定

- 01应将必要运行语义落到正式可复现入口；不得依赖协调机未跟踪的`.scratch/workbench-main-switch/`。旧seller/model-options入口测试直接import该目录的`test_main_backend`/`deployment`及`test_local_reply_backend`/`ReplyHarness`，不是可跨机复用的独立测试。
- 23保留正式会话的人工图文和恢复契约。原脏SCRM新增`SCRM_TRADE_INBOX_LOCAL_READ_ONLY`为本机免登录只读试点，刻意隐藏人工回复、禁mark-read写库且不保障补同步；不迁入23，也不默认开启。基线已有正式inbox/bridge/recovery测试应优先验证。
- 原脏`scrm_wecom_test_quote.py`对11035直返code=200的4行兼容修复及专门新tests属于14/适配器候选，不当作23已完成证据。

## 后续复用与已知缺口

- 04/05相关`business.py`、`contracts.py`、`purchase.py`、`recognition.py`、工作台`app.js`混有卖货和多机型选项改动，不得整文件覆盖。Sol后续逐hunk审查并单票验证后提交共享，再供Worker接力。
- 卖货真正启用接线在未跟踪`local_reply_backend.py`，多机型样本查询在未跟踪`sample_inventory.py`；不能只拿产品diff就宣称旧入口验收可复现，更不能整体迁入受管脚手架。
- 03：旧`LocalSampleRules._test_reply_preview()`在调用super后硬编码模拟有/无匹配正文并覆盖text，须改为共用有效模板/渲染器，不能复用成已完成方案。
- 14：同一旧脚手架把任何原生引用（即便`availability_verified=False`）视为抑制；与可信有效货源回复的批准语义不符，应在正式入口用行为测试修正。
- 原测试结果仅是历史资料；本次未运行旧专项测试，不据此标记任何工单已验收。

## 18:45主线变化的后续裁定（覆盖前述时点事实）

远端main在首派前通过PR#9前进至`ecaabd2dd9bb18712d1f2544b09989631227795d`，包含`cf2c239`的本机工作台/SCRM适配保存及`ab8546f`的CI分片。Sol只把已在正式远端存在的最新main合入本程序开发集成分支，合并提交`55710404d19940e6af5390014a8b94527ae7d49b`；没有操作main、没有执行部署或真实业务。

- `.scratch/workbench-main-switch/`、SCRM本机只读模式、11035直返兼容和相应测试现在已是正式main的已提交源码，Worker可以在固定基线只读审阅。前述“未跟踪/不可跨机访问”仅描述18:45以前的快照，不再用于本次新基线。
- 新主线的本机只读模式仍是显式部署选项，不能被23冒充正式人工/恢复验收。保留用户已有模式及默认值，标准正式inbox路径必须独立通过图文和recovery契约。
- 原卖货/多机型产品改动仍不能整包当main成果；04/05择hunk审查、共享文件整票串行，先验证再提交。
- 旧脚手架的样本限定/历史hold是受限模式，01须显式区分而不能直接删除安全守卫；03/14的文案和可信货源语义仍待正式消费者验证。

### 后续最小候选地图

- 05：新`seller.py`、recognition的seller/CatalogTradeRecognizer、business卖货待办/来源、app.js卖货展示、seller文档和`test_catalog_seller_trade.py`/`test_workbench_seller_ui.py`；品牌规则共用phone_catalog/purchase/recognition，不能漏导入依赖。缺完整报售/错误分流/回调贯穿，不算整票完成。
- 04：contracts过滤/分支查询、purchase schema、recognition、business修正条件、wecom_group_rules匹配、app.js任选表单和`test_purchase_model_options.py`/`test_workbench_model_options_ui.py`；仅机型任选不等完整事项生命周期。
- 08：`tests/test_wecom_workbench_group_tray.py`是合成SCRM→connected货盘的良好候选，但脚本化sell intent不证明05模型接线。
- 所有旧通过数仅历史声明；本次只读审阅未复跑，不作为任何票验收。
