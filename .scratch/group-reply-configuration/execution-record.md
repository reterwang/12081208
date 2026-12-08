# 群回复配置：实施执行记录

更新日期：2026-12-08
最新确认：用户已确认两机执行 04–13、最后本机 14；唯一 PR #13 的已验收 head 为 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2`，PR／push 两组跨平台 CI 全成功。当前分配、受管主控接棒、现场预检和首单自足派单见 [持续执行安排](continuation-plan.md)。下文保留首批发布前的历史快照，不能将其中“未建 PR／CI未运行／本轮不派”当成最新状态。

记录阶段：本机离线签收、发布 PR 前的快照；发布后的 PR、准确 head、远端 ref 与 CI 以 PR 正文交付回执为准。
正式工单：[工单与依赖总览](ticket-plan.md)
调度与验收：[Orca 分配计划](orca-plan.md)

## 最新执行记录：2026-12-08 22:33 +08:00

本节覆盖下文发布前的 PR／CI／04+ 未派快照，保留原阶段历史。唯一受管 Sol caller 为 `orca_session_id:6d208fd2-07a4-4023-af74-a78e6241c7e5`，本机 Run 为 `run_d892ced028a8`，原 Desktop 主控此后只读。接棒身份、两机自身后台预检及原始回执关键值见[持续执行安排](continuation-plan.md)。

| 项目 | 当前记录 | 验收边界 |
| --- | --- | --- |
| 01–03／唯一 PR | accepted-offline；PR <https://github.com/reterwang/12081208/pull/13> | 准确起点 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2`；沿用已验收跨平台8 checks全success证据，接棒当次远端分支再次核实一致 |
| 两机开工预检 | passed | 各自后台 Git可读取／获取准确对象，干净登记目录、固定Python 3.12.13／Node 24.22.3及requirements-dev匹配，pip check与默认Codex实际调用均通过；Worker自身上下文仍复核 |
| 04／laptop32 | accepted-offline，集成CI待核 | 交付 `374f87abe471bf1adae864f7b39e1514f1e82171`；远端、祖先、17文件和实际双消费者核对通过，三轴无P1/P2；新集成head的CI门槛前仍保留整单写锁 |
| 05–14 | not-started | 用户确认顺序及硬依赖不变；逐单独立验收、接回同一PR、重核精确head和必要CI后继续 |
| 本轮测试／交付 | Sol独立100 passed；338 passed／1 failed；34 passed | 既有50ms时序失败、准确旧基线及受控时钟诊断均如实记录于04 Comments；未放宽生产或测试。交付SHA的完整CI run `48078391309` 四片全success，不替代待核的新集成head CI |
| 合并／部署／重启／真群／历史补发 | 禁止，未执行 | 本轮只离线开发与验收，不触碰原脏工作区或运行数据 |

## 1. 用户授权与既有默认规则的例外

用户原话：“先在本机执行1、2、3，验收后提pr，然后后续工单以pr为基线接棒”。

- 拆分已经批准，14 张正式工单发布到 `issues`，`Status: ready-for-agent`；执行状态单独记录，不把 ready 当完成或开工。
- 本机从 `origin/main@ecaabd2dd9bb18712d1f2544b09989631227795d` 的隔离工作树串行实施 01→02→03，Sol 每单验收后释放下一单；验收完成后提交、推送并创建同一 PR。
- 本计划明确允许后续以已验收 PR head 接棒，覆盖项目原“前置先合入 main”的默认规则；仅适用于本计划，不改项目全局指引。
- 下游基线必须是包含必需前置、Sol 已验收、实际执行身份从远端可取得的完整 head SHA；PR 号、移动分支、未提交改动和 Worker 回执不能代替。
- PR 每次更新都重新核实完整 SHA、前置关系、差量与必要回归／CI，再释放新的下游；已派任务继续固定原 SHA，不自动跟随更新。多个前置必须实际集成进选定 head，业务依赖保持原 DAG。
- 当前授权不包含合并主线、部署、重启受管工作台、变更在用 SCRM／群开关、真实群验收或历史补发。

## 2. 首批实施台账

| 项目 | 当前记录 | 验收证据／后续填写 |
| --- | --- | --- |
| 执行位置 | 本机独立工作树 `group-reply-configuration-01-03` | 不复制原脏工作区或修改原运行数据；共享交付不记录机器绝对目录 |
| 起始对象 | `ecaabd2dd9bb18712d1f2544b09989631227795d` | 本次选定的准确 origin/main 起点；不随移动分支更新 |
| 01 | `accepted-offline` | 阶段提交 `176914700eb99b2f9c054dc64de00a4fd294887d`，父提交为上述起点；[复用取舍及阶段验证](baseline-reuse.md)已记录，首批离线验收通过 |
| 02 | `accepted-offline` | 源码阶段提交 `db89305ef056799dbd8cf0bc00d5c628ef8edbaa`；继承、备用值、冲突、样本首查两组合及只读核实已验收；new_seller 实际消费留 10，Excel 统一消费留 05 |
| 03 | `accepted-offline` | 同一源码阶段提交 `db89305ef056799dbd8cf0bc00d5c628ef8edbaa`；S03 固定正文配置、四组合、协议、持久化及详情／列表读回已离线验收；[公共合同](reply-plan-contract.md)已形成 |
| 04–14 | `not-started` | 正式工单已发布；按真实 frontier 与接棒门槛排程 |
| 首批同一 PR | 尚未创建 | PR 链接以创建后的 PR 正文交付回执为准 |
| 最终完整 head／远端 ref | 尚待最终文档交付 | 完整 head、远端 ref 以 PR 正文交付回执为准；不在本提交中自引用最终文档提交 SHA |
| PR CI | 尚未运行 | 各分片结果及缺口以 PR 正文交付回执为准，本机离线通过不等于 CI 通过 |
| 下游接棒验收 | 未释放，本轮不派 04+ | Worker 开工再核实实际身份可取得包含所需前置的准确 head，CI 门槛仍待核 |
| 合并／部署／真实群验收 | 均未执行 | 分别保留待授权／待执行，不由离线通过推定 |
| Orca Run／Task／Dispatch | 未创建 | 首批本机执行；后续真实派发后才记录 |

Sol 已核对首批两分片、末轮针对性修复复跑和独立只读审查，01–03 按本单范围签收为 `accepted-offline`。本机离线验收完成与远端接棒门槛分开记录：PR 尚未创建、CI 尚未运行、实际 Worker 身份可取性尚未核实，本轮不派 Orca 或 04+。04–14 均未启动，不能由公共接缝已存在推定这些消费者已完成。

## 3. 本批离线验收证据与交付边界

阶段结果用于定位各改动时点的核对范围，不与两分片重复相加。两分片对应各自执行时的源码快照；执行期间最终两处 P2 修复后，相关 12 项定向复跑全过，源码阶段提交为 `db89305ef056799dbd8cf0bc00d5c628ef8edbaa`。本记录没有声称该提交重新完整跑过两分片。

| 证据 | 已确认结果 | 限制 |
| --- | --- | --- |
| 01 基线专项 | [复用记录](baseline-reuse.md)列出发送／入站／生命周期首轮及修复复跑、Excel 55 项、原生 inbox 28 项和巡检 32 项阶段结果 | 保留原先首轮 3 项失败和后续修复事实；不是首批最终整体验收 |
| S03 配置／API／UI 与三项旧群规则回归 | 46 passed | 对应当时改动时点；后续改动仍纳入最终两分片 |
| connected 最小 shell／业务权限投影 | 4 passed，9 deselected | 对应 `tests/test_workbench_reply_configuration.py -k "shell or business"`；connected 上游环境未知保留 `synthetic: null` |
| 权限桥接与验收工作台回归 | `python -m pytest -q tests/test_workbench_remote.py tests/test_wecom_acceptance_workbench.py`：124 passed | 已验证拒绝伪造 actor、旧两字段保存保留 new_seller，以及真实待复核或条件 fixture；不代表全套运行或真群通过 |
| 本机 workbench 分片 | 2026-12-08：918 passed，1318 deselected，586.03s | 准确命令见下方；四个测试根均保留 |
| 本机 core 分片 | 2026-12-08：1316 passed，2 skipped，918 deselected，783.32s | 与 workbench 互补；两处分支缺口见下方，不伪称全平台覆盖 |
| 末轮两处 P2 修复复跑 | `python -m pytest -q tests/test_workbench_posting_counts_ui.py tests/test_configured_patrol_outbound.py --tb=short`：12 passed，9.05s | UI 实际打开抽屉可见双目标／两份快照正文；中断后 action detail 与 state 采用一致的只读结果投影；包含在源码阶段提交，12 项不与两分片重复相加 |
| 静态检查与独立审查 | `node --check middle_platform/web/workbench/admin.js`、`node --check middle_platform/web/workbench/app.js`、`git diff --check` 均通过；独立只读 review 无 P1／P2 | 审查与本机检查不替代远端 CI 或真实群结果 |
| 源码阶段提交 | `db89305ef056799dbd8cf0bc00d5c628ef8edbaa`；父提交为 01 阶段 `176914700eb99b2f9c054dc64de00a4fd294887d` | 文档收口另行提交；该源码 SHA 不冒充最终 PR head |
| 首批 PR／远端完整 head／CI | PR 尚未创建，CI 尚未运行 | 最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取 |
| 下游释放 | 04+ 为 `not-started`；本轮不派 Orca | 无须 main 先合并，但必要 CI、准确前置及实际身份可取性门槛未自动通过 |

两分片的准确命令：

```text
python -m pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data -k workbench --durations=10 --tb=short -ra
python -m pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data -k "not workbench" --durations=10 --tb=short -ra
```

两分片合计 **2234 passed、2 skipped**；末轮 12 项属于受影响用例复跑，不再累计为新增通过数。两处 skip 分别为未设置 `AUTOLOOP_TEST_REPO` 的 autoloop 真实上游集成，以及当前 Windows 环境无法创建 symlink；其余对应的离线替身／路径防护回归不等于这两项已运行。

03 的配置、协议及持久化专项证明的是隔离事件与合成协议链路。未部署、未重启受管工作台，未修改在用 SCRM 或真群开关，未执行真实群测试；历史 unknown 未续发。02 的 new_seller 解析与 UI 已完成，但实际新卖家消费者仍读取群备用正文，修正留工单 10；Excel 首查统一配置消费留工单 05。

## 4. 盘点与预检证据的时点

`implementation-status.md` 保留规格形成时只读盘点，源码证据指向原仓库与原提交；其中运行状态不是本次实施或部署声明。机器登记、占用和发起身份来自 `orca-plan.md` 所记 2026-12-08 15:47–15:55 +08:00 预检，本次未重新查询。

因此 laptop32 原在途任务、asus16 当时无 active、CLI 版本与 `no_active_sender_terminal` 均只作历史参考，后续 Orca 开工前重新核实。它们不应阻止已授权本机 01／02／03；不为取得新鲜状态而触碰其他线程控制、凭据或受管服务。

## 5. 文档记录与签收口径

- 已按批准拆分发布 14 张正式工单，保留最小业务依赖和全部原验收项；没有发布 `ticket-drafts` 目录。
- 父 spec 原需求、验收条件、`ready-for-agent` 状态保留，仅追加本次实施授权及指向本记录的说明。
- 工单总览、Orca 计划和各工单中的接棒基线规则已改为本次授权；原仓库文档与既有未提交工作未修改。
- 最初发布工单时只写文档；随后已按用户授权完成本机 01–03 实现和阶段测试。该历史发布记录不能继续解读为本批尚未开发。
- 本次文档按 Sol 确认的离线结果收口并勾选 01–03 本单验收项，不执行 staging、提交、推送、PR 创建、Orca 操作、服务重启或群消息。最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取。
