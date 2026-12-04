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

更细的只读成果地图在主控审阅后补充；未确认部分保留原处，不阻塞01/23干净基线首派。
