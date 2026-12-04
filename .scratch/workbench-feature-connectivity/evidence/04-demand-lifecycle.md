# 04 求购生命周期与人工纠偏交付证据

日期：2026-12-05，Asia/Shanghai。本文件记录本票实现与隔离验收；主控 Sol 仍负责最终独立验收、串行集成和释放锁。

## 执行身份与版本

- 执行方式：协调机上的本地直接子代理 `/root/backend_coverage_audit`，独立工作树 `C:\Users\admin\orca\workspaces\自动化群运营系统\connectivity-local-04`；不是 laptop32 的 Orca Worker，不将历史远程派单文件冒认为本次执行回执。
- 既有 Orca Run：`run_9a35a14b3d78`。本次本地续办没有新建 04 Task/Dispatch；不填造远程 ID。
- origin：`https://github.com/reterwang/automated-group-operations.git`；仅交付分支 `codex/connectivity-local-04`，不推 main、不另开 PR、不合并总集成。
- 本地接续固定基线：`d618ba022e093f6e0a867f163e2cb14b49533684`。
- 04 首次实现提交：`24b1688164a48c37a24887464f5cdc7e836e5eb8`。
- 正常合入已验收 12 的产品提交：`daecad524e3297d70100292d06dfd86941fd55cd`；合并提交 `c02cbd4e9fbdd897999c68f8339b5334033fe19d`，未重写历史。
- 独立审查返工后的最终产品提交：`cd31a1ae7fac4244b46bdedf5804843a4f9c9028`。后续交付提交仅增加本文件并调整获准的 controls 旧测试预期，不改变产品。
- 交付前精确 fetch 总集成分支读得 `d58fdb861bdb4a1ef98e3893b6db85df9a136058`；相对已合入的 daecad 仅 `.scratch/` 协调文档，无新产品或测试，按主控要求不追逐文档合并。
- 本轮 01–24 的 CI 经用户豁免：未触发、查询、重跑或等待 Actions；所有新增提交带 `[skip ci]`。CI 未运行，不计通过。

## 实际改动与行为

截至 cd31，相对 daecad 的本票改动共 19 文件。产品仅在完整授锁的 10 文件内：`contracts.py`、`phone_catalog.py`、`purchase.py`、`recognition.py`、`business.py`、`server.py`、`wecom_group_rules.py`、`scoped_inventory.py`、工作台 `app.js`、`.scratch/workbench-main-switch/sample_inventory.py`。其余为 5 个既有测试、3 个新增测试及 `docs/purchase-model-options.md`。最终交付另有本证据和经主控单文件扩锁的 `tests/test_workbench_controls.py`，共 21 文件。

1. 标准 `server.create_app()` full 构造使用带目录的通用 `TradeRecognizer`。新购核目录，不吞通用补充、修改、取消、完成、客服与澄清。配置目录缺失或损坏时应用仍可构造，以脱敏 `unavailable / phone_catalog_load_failed` 留待核，新购不能伪装已确认；已有生命周期和客服/澄清保留。
2. 多机型任选共用一份数量，各机型独立目录、来源和版本证据。容量/颜色/成色任选、明确不限、原机、电池、保修、地区、渠道及排除原话可持久读回。单值与任选互斥，原识别与当前条件分开保留。
3. 结构化分支查询逐一检查权限、完整覆盖、来源/数据集、范围、库存和属性事实；稳定库存只计一次，缺字段、矛盾、分支失败或无法证明的排除项均保持 unknown，空快照也不能绕过排除项未知。
4. 稳定发言人、商户、同群、同会话与托管周期保护生命周期。无唯一关联、跨人、跨群、伪造编号或条件冲突进入待核；保留已存在的非托管私聊显式本人事项兼容契约。
5. 正常详情页提供纠正、拆分、合并和结束。标准服务/HTTP/关联 issue 的人工修正需要原因和当前版本；合并明确最终量、核对全部来源版本和剩余量并保留来源并集。拆分守恒，冲突刷新不丢条件、数量、选择、确认和原因草稿。
6. 人工纠正、拆并、完成与取消快照已有待处理批次并继承保护，旧 buy/revise/cancel/complete 不得覆盖新条件、结构决定或重建已结束事项。
7. 所有会增加 `recognition_revision` 的批次恢复/继续/纠正/关联，含 issue 递归及无 replacement recognition 的入口，均先核已登记事项、人工决定与不可重放副作用。未登记 waiting/processing/blocked 批次只恢复原流程时允许 pause/resume/continue 控制历史；无副作用的识别失败仍可重试。batch 的 confirmed 消息和所有 submitted 消息（含本机 echo）不能借新 key 重发；原动作详情只读及 publication 直接关联的既有契约保留。
8. 群商品原帖数量按稳定库存去重，同时保留同库存的不同原帖供引用。CSV 演练先全商品排除已认领，再对有效商品集汇总，最后限制最新三件展示；已排除库存不残留计数，展示上限不截断总量。

既有 `tests/test_wecom_workbench_ingress.py` 的精确 source-batches 断言，经主控明确批准做最小测试扩锁：新增校验 `original_recognition/effective_recognition` 与持久批次一致，保留原文、时间和零外发断言。未改 SCRM fixture、正式 SCRM 入口或运行配置。

## 红到绿与独立审查返工

以下是同票缺口的首次有效失败与修正记录，重复通过不累加：

- 初始生命周期 4 failed / 3 passed：合并最终量 5 变为 8、缺省/超量接受、跨群取消。随后修正标准服务行为。
- 标准 full 构造发现通用 recognizer 没有目录；补正常构造路径并保留所有通用意图。配置坏目录导致实际工厂构造失败；补 unavailable 降级而非替换测试服务。
- 标准服务原因校验 3 failed；关联 issue 与 `resume + recognition` 的缺省/空/空白原因进一步红测，24 个服务/标准 HTTP/递归入口用例通过。
- 旧识别/未关联旧购/分支查数证据 3 failed；结构人工决定前排队 buy 曾在拆分后重建第四个事项，8 个 buy/revise/cancel/complete × split/merge 回归通过。
- 实际 JS 拆并冲突草稿 1 failed / 1 passed，修后 2 passed。
- c02 前相邻回归曾为 C 265 passed / 2 failed / 1 Windows skip、D 241 passed / 1 failed。两处群规则失败来自去重删除不同原帖；改为只去重数量。D 是 source-batches 新字段精确旧断言，按主控批准补断言。三处原失败点定向 3 passed / 6.00s；最终 c02 矩阵见下。
- 独立审查在 c02 复现 P2：已完成来源 batch 不带 recognition 的 resume 返回 200、revision 增加，run 后新建第二条 active 求购。首先永久标准 full HTTP 红测得到 200 而期望 409；统一守卫后，4 决定 × batch/自动生成 issue × complete/cancel 共 16 个拒绝，以及 4 个未登记暂停/识别失败正常恢复正例通过。
- 主控实复现 CSV 已认领 A3 台还残留总量、B1 台被误作合需 3 的 matched；永久回归首次失败，改排除后汇总。首次调整把总量挪到展示 cap3 后，4 件各 1 台合需 4 又变 empty；追加永久红测并改到展示截断前汇总。合需 4 matched/展示 3、合需 5 empty，原帖全部保留。
- 同一 P2 的副作用核对：纯合成受信 production 路由、安全 clarify 形成 confirmed 消息后，旧 batch resume 200，run 生成第二个 clarify 与第二次合成发送。另经原 inspect 流程形成 `submitted + local_echo_confirmed`，也可绕过；两个永久 HTTP 红测均失败，batch 守卫补齐后拒绝且保留原动作读回。
- cd31 固定前最终窄回归：26 passed / 104 deselected / 22.00s，含全部返工反例、恢复正例、CSV 展示反例和原 publication 关联契约。
- 独立 reviewer `/root/review_04_final` 在 cd31 再核原 5 个重排入口：全部 409、事项/批次/actions/audit 无写入，run 不复建；未登记 waiting 的 pause→resume 200→processed/1 clarification。前后固定 SHA、干净状态和 diff check 一致。其未替本票运行最终矩阵或浏览器。
- 最终额外加入 `tests/test_workbench_controls.py` 后，接缝组出现 122 passed / 4 failed / 174.84s。四处旧预期仍要求同商户跨 G01/G02 共用一项，与 04 同群归属要求冲突；独立 `git archive c02` 快照精确复核同四例，4 failed / 7 deselected / 10.47s，证明不来自 cd31 守卫返工。主控批准仅该文件的测试扩锁并复核实际 diff：改为两群独立 id/来源、G01 原条件与来源保留、G02 本人新项正常处理，全部原暂停范围、blocked batch、发送 G02、额度与零旧补发断言保留。未回退产品；调整后整文件与暂停恢复接缝 26 passed / 69.52s。

## 已完成的 c02 全矩阵

这是返工前历史完整矩阵，不能冒称在 cd31 重复执行。原始日志均在忽略目录 `runtime/connectivity-04/`，failed/skipped 分列：

| 组 | passed | failed | skipped | 耗时 | 日志 |
| --- | ---: | ---: | ---: | --- | --- |
| A：本票核心、条件与表单 | 111 | 0 | 0 | 81.47s | `matrix-A.log` |
| B：purchase/schema/catalog 全组 | 137 | 0 | 0 | 1.67s | `matrix-B.log` |
| C：业务生命周期、媒体、相邻群规则 | 267 | 0 | 1 | 190.02s | `matrix-C.log` |
| D：库存/演练适配、bridge、connected、控制、入站接缝 | 242 | 0 | 0 | 206.90s | `matrix-D.log` |
| 实际 Orca 浏览器 | 1 | 0 | 0 | 140.50s；52 deselected | `browser-final.log` |

C 的唯一 skip：`tests/test_trade_media.py:171`，Windows 无法创建符号链接（OSError）；未改测试或系统权限去隐藏跳过。所有命令都正常 exit 0；无 cancelled。

```text
python -m pytest -q -rs tests/test_workbench_connectivity_demand_lifecycle.py tests/test_purchase_model_options.py tests/test_workbench_model_options_ui.py
python -m pytest -q -rs tests/test_purchase_schema.py tests/test_purchase_agent.py tests/test_purchase_model_confirmation.py tests/test_phone_catalog.py tests/test_catalog_purchase_trade.py
python -m pytest -q -rs tests/test_trade_business.py tests/test_trade_demand_continuation.py tests/test_trade_demand_source_fidelity.py tests/test_trade_target_ownership.py tests/test_trade_media.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py
python -m pytest -q -rs tests/test_scoped_inventory.py .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_local_reply_backend.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_connectivity_runtime.py tests/test_wecom_workbench_ingress.py
```

## cd31 最终相关回归

返工相对 c02 只有 `business.py`、`wecom_group_rules.py` 两个产品文件、同票永久回归与说明文档。目录、识别、contracts、UI 和已验收 12 产品均没有再改。按主控要求收敛最终复验，不机械重跑目录 137 或 12 全矩阵。

| 组 | passed | failed | skipped | 耗时 | 日志 |
| --- | ---: | ---: | ---: | --- | --- |
| 本票核心、条件与表单 | 135 | 0 | 0 | 128.37s | `final-core-cd31.log` |
| 业务生命周期、群规则、CSV、到货及推送相邻 | 221 | 0 | 0 | 218.02s | `final-business-group-cd31.log` |
| bridge/connected/controls/暂停恢复，调整旧预期前原始结果 | 122 | 4 | 0 | 174.84s | `final-bridge-controls-cd31.log` |
| controls 整文件及暂停恢复，获准调整后 | 26 | 0 | 0 | 69.52s | `final-controls-adjusted-cd31.log` |
| 实际 Orca 浏览器 | 1 | 0 | 0 | 140.83s；76 deselected | `final-browser-cd31.log` |

原始接缝组的 4 个失败已按前述同群契约更新并完整复验，其余通过不重复累计。最终没有未闭环失败或 cancelled；本轮相关新复验没有 skip。`node --check` 与相对 daecad 的 `git diff --check` 均正常退出。

```text
python -m pytest -q -rs tests/test_workbench_connectivity_demand_lifecycle.py tests/test_purchase_model_options.py tests/test_workbench_model_options_ui.py
python -m pytest -q -rs tests/test_trade_business.py tests/test_trade_demand_continuation.py tests/test_trade_demand_source_fidelity.py tests/test_trade_target_ownership.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_group_csv_inventory.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py
python -m pytest -q -rs tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_controls.py tests/test_workbench_connectivity_pause_resume.py
python -m pytest -q -rs tests/test_workbench_controls.py tests/test_workbench_connectivity_pause_resume.py
node --check middle_platform/web/workbench/app.js
git diff --check daecad524e3297d70100292d06dfd86941fd55cd..HEAD
```

Python 使用既有隔离环境 `C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol\runtime\connectivity-acceptance\venv\Scripts\python.exe`。各命令先清除继承的 `SCRM/WECOM/TRADE_/MIDDLE_PLATFORM/AUTOLOOP/Q13/WORKBENCH/NODE_OPTIONS`，使用各自独立临时数据与合成 adapters；网络拒绝 fixture 保持启用。

## cd31 实际浏览器与边界

最终 cd31 浏览器通过 1 passed / 76 deselected / 140.83s。原始结构化记录为 `runtime/connectivity-04/browser-cd31/lifecycle-browser.json`，0 工具错误，console `entries=[]`、`truncated=false`。三张原始 Orca 临时截图已复制到本票忽略目录以免临时链接过期：

- `runtime/connectivity-04/browser-cd31/step-1.png`：人工纠正和版本冲突刷新后的当前条件及原识别读回。
- `runtime/connectivity-04/browser-cd31/step-2.png`：合并 409 后条件、数量确认、来源选择及原因完整保留；已实际查看图片核对布局。
- `runtime/connectivity-04/browser-cd31/step-3.png`：服务重建、页面重载后的已结束事项与当前条件；已实际查看图片核对内容。

上述本地 artifacts 不提交 Git，不含正式凭据或真实群内容；原始记录内保留工具返回的临时截图路径。

```text
ORCA_DEMAND_LIFECYCLE_BROWSER=1
ORCA_BROWSER_WORKTREE=path:C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol
ORCA_DEMAND_EVIDENCE_DIR=C:\Users\admin\orca\workspaces\自动化群运营系统\connectivity-local-04\runtime\connectivity-04\browser-cd31
python -m pytest -q -x tests/test_workbench_connectivity_demand_lifecycle.py -k normal_persistent
```

同一用例使用真实仓库代码的合成 SCRM CallbackHandler/source SQLite/outbox/bridge、标准 full 工厂和 connected HTTP；仅模型端点/库存后端/消息 adapter 为合成替身。重复回调原消息/交接/事项只一份；页面读原消息、原识别与当前条件，纠正并制造 409 保存草稿，实际拆分/合并与合并 409 保留选择和确认，实际结束，断连恢复保留原时间和 `delivery_mode=recovery`、零自动外发，重建服务和重载页面读回同一持久来源与历史。

实际 Orca 浏览器不 focus、不切前台，密码经 stdin，清除 `ORCA_ENVIRONMENT/ORCA_PAIRING_CODE`。临时服务只用随机回环端口，显式排除 19483/19484/18082/18079；finally 关闭所建 tab 与服务。未操作 native desktop、运行中 SCRM、正式回调、真实群、正式货盘、正式凭据或受管 connected 实例。

这些结果证明本票仓库代码的正常构造与合成链路接通，不证明正式目录/模型/平台提供方已验收、真实收件人可见、正式业务功能全开或已部署。真实外发、main 合并、部署、正式链路验收仍各自授权。

## 交付核对

全部最终验证已收拢。交付提交只有本证据及获准的 controls 测试调整，产品保持 cd31；普通 push 仅指向 `refs/heads/codex/connectivity-local-04`。主控回执同时提供最终交付 tip、精确 `git ls-remote origin refs/heads/codex/connectivity-local-04` 读回、基线/12/产品祖先核对与干净状态，避免在本提交内容里自引用其提交 SHA。本票不自行释放主控锁、不替代主控最终接受和串行集成。
