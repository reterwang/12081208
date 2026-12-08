# 原生群接入与全局成员身份交付记录

- 执行：laptop32；Run `run_0c6f76e61700`，Task `task_987dd9125d2c`，Dispatch `ctx_1d1810f22dd7`。
- 基线：`ecaabd2dd9bb18712d1f2544b09989631227795d`；任务分支：`codex/group-onboarding-global-members`。
- 关键替换范围：`middle_platform` 服务、认证桥接和工作台静态资源；受管 `main_backend.py`、`wecom_members.py`、`local_reply_backend.py`、`sample_inventory.py`；SCRM `scrm_middle_platform.py` 与 `wecom_customer_service_demo.py`。
- 启用原生模式前，需另行核对目标实例的目录协议、注册绑定、运行账号、已授权独立商户后端、模型及 SCRM 到受管中台的 `scrm.onboarding.v1` 契约。当前运行快照不是基线，需由 Sol 对照现存能力、备份、策略、原测试库和端口单独做替换验收。
- 迁移：旧逐群记录保留。只有当前入群证据匹配的旧员工角色可以沿用，冲突须重新确认；不可核对不自动认定为商户。恢复目录后不自动恢复 epoch，显式确认才启动新批次。
- 回退：先停止新增原生范围，保留数据库、旧记录和新证据，协调回退两端原生开关；不重新入列或提交挂起动作。回退旧启动器前以独立备份核对原路由和原样本能力，不以恢复旧库重写业务历史。
- 仅使用合成离线替身及独立回环浏览器实例；不接触真实群、不发送、不部署、不合并。`submitted` 不是送达。
- 浏览器：使用 Edge、独立临时用户目录、动态回环端口、临时库及合成数据。操作与回读见 `evidence/operations.md` 和同目录三张截图。

## 验收记录

Windows 本机 `Python 3.13.17`（隔离 `.venv`，仓库 `requirements-dev.txt`）、Node `24.22.3`；本机未复跑 CI 的 Python 3.12 / Linux 组合。

- `pytest -q tests/test_wecom_whitelist_enforcement.py tests/test_workbench_wecom_group_whitelist.py tests/test_workbench_group_whitelist_ui.py tests/test_workbench_posting_roster.py tests/test_workbench_posting_roster_ui.py tests/test_wecom_workbench_ingress.py .scratch/workbench-main-switch/test_main_backend.py .scratch/workbench-main-switch/test_wecom_members.py .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_sample_inventory.py`：175 通过。
- `pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch -k 'workbench' --durations=10`：769 通过，862 未选，1 个既有连接端到端用例发生临时 503，单独复跑通过（`tests/test_workbench_end_to_end.py::test_connected_workbench_reads_original_data_and_controls_its_worker_and_policy`）。全分片未宣称全绿。
- `pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch -k 'not workbench' --durations=10`：861 通过，770 未选，1 个依赖独立 Autoloop checkout 的测试跳过。
- `node .scratch/group-onboarding-global-members/browser_acceptance.mjs`：通过，含真实浏览器登录、目录刷新、搜索、选择、保存、全局员工筛选与移除、目录失败、缺失 CSRF 及伪造 operator。
- `git diff --check`：通过。真实绑定、原生供应商响应实测、真实商户后端、受管现存快照和真实渠道提交/收件人送达均未执行。

## PR 12 首轮返工

laptop32，Task `task_99348612f053`，Dispatch `ctx_00541c11c85d`。在 PR 原 head `19fa2c5aa66cfac41424c06a7f5c565d174d1a3c` 追加提交；base 仍为 `ecaabd2dd9bb18712d1f2544b09989631227795d`。未部署、未合并、未启用真实群或发送。PR：https://github.com/reterwang/automated-group-operations/pull/12

| 编号 | 修复与合成验收 |
|---|---|
| R1 | `wecom_members.py` 分开稳定人员域与当前绑定证明。`posting_roster.py` 按通道/业务域/账号/绑定定位；核实同一供应商实例的绑定后，刷新 client/registry proof 并显式重确认群仍沿用员工；身份不能延续则可见待核。原 PR 旧键只在当前完整 proof 精确匹配时迁移；否则保留为未归域待核，不能用 raw ID 自动匹配为员工。 |
| R2 | 只在该人员移除或显式重核时建立非员工事件边界；未改动的商户不重新确认，不废止其旧来源。真实消费者继续读同一角色解析。合成链路验证移除员工本人旧事件冻结但另一商户旧事件仍为非员工。 |
| R3 | 旧代次不匹配和旧名单不可用均保留待核原因；同一人跨群冲突显示，未审核人员不随其他人保存自动解决。管理员显式重核后只对符合新边界和当前群证明的新事件生效。 |
| R4 | 实际 CallbackHandler 对已有、已验证原群收件范围的员工、自发及图片写入原表；断开原文留存和旧业务分支。SQLite 回读原文/类型/方向并验证重复回调仅一条，无 legacy enqueue、needs 或普通发送。 |
| R5 | SCRM outbox 保留在线代次；断连前未 claim 的 pending、retry、SCRM bridge 重建前 pending 按 recovery 留证且中台不产生新 batch。恢复后真正新消息完成识别和事项处理，重复与旧 epoch 不补发。 |
| R6 | 只有成功接收且身份仍可核的当前 epoch 消息刷新接管证据；旧消息探针、超时、重建中台都不能标 active，业务身份资格状态与接管分开。 |
| R7 | 实际 `local_reply_backend.create_app` 与 SCRM bridge 组合：第二群独立 approved/货盘查询都带原生群 ID，核实库存后事项可回读，计数为处理完成；旧历史 hold、第二群无引用提交。原群样本/引用由原有定向与分片回归覆盖。 |

### 返工验证

Windows laptop32，隔离 `.venv` 的 Python 3.13.17、Node 24.22.3、Edge。下列 pytest 使用 `.venv/Scripts/python.exe -m pytest`。

- 上节完整十文件定向命令：最终版 176 通过（103.78 秒，包括加强后的第二群链路及新增真实 local-reply 组合）。
- `-q .scratch/workbench-main-switch/test_main_backend.py::test_workbench_native_second_group_via_scrm .scratch/workbench-main-switch/test_local_reply_backend.py::test_workbench_native_local_reply_combination`：两条合成链路通过。原 head 证据：R6 旧探针使接管状态误变 active；将 R7 组合测试复制到 `git archive 19fa2c5aa66cfac41424c06a7f5c565d174d1a3c` 临时展开目录，返回 `nothing` 而不是 `done`。没有为每个 R 单独记录原 head 红测；R2 直接断言公共角色边界，未逐项重放每个商品/群规/发送场景。
- `-q tests deploy/test_prepare.py .scratch/workbench-main-switch -k 'workbench' --durations=10`：771 通过、862 未选、1 失败（既有 `test_connected_workbench_reads_original_data_and_controls_its_worker_and_policy`，本次为恢复后回环 `/internal/run` 三秒 HTTP 读取超时，不是 HTTP 503 或业务断言）。`-q tests/test_workbench_end_to_end.py::test_connected_workbench_reads_original_data_and_controls_its_worker_and_policy` 单独复跑 1 通过，不代表全分片绿。
- `-q tests deploy/test_prepare.py .scratch/workbench-main-switch -k 'not workbench' --durations=10`：861 通过、1 跳过（外部 Autoloop checkout）、772 未选。两分片在补强个别回归断言前启动，最终版本另跑定向用例。
- `node .scratch/group-onboarding-global-members/browser_acceptance.mjs`：实际 Edge 复验通过；搜索、勾选、保存、目录读回、稳定域延续、待核后确认、员工移除与失败状态。证据在 `evidence/operations.md` 和同目录四张合成截图。
- `git diff --check`：通过。GitHub Actions 两个 run 合计 8 jobs 因账户付款失败或额度限制未获 runner，没执行测试；未修改 CI、重试或变更 Billing。未使用真实供应商、真实账号、数据或渠道；Python 3.12/Linux 矩阵及受管现存实例留待验证。

回退保持旧数据库、旧逐群记录和历史活动；不要将迁移后角色、恢复 outbox 或第二群历史重新排队。若计划恢复本 PR 之前配置，先关闭 native、核对 hold 与原群原样本/引用角色；新旧两端协同替换，隔离验收绑定、当前成员证明、epoch 与独立批准。运行快照及实际权限未核实，不得把本次离线验收当部署许可。

## PR 12 第二轮：精确路由的业务后端状态

laptop32，Task `task_daf5ce64fc5e`，Dispatch `ctx_78395313d255`；从 `d2ab138c5ec9212f3c2c08d7ee646f76a019c6b8` 追加，固定 base `ecaabd2dd9bb18712d1f2544b09989631227795d` 不变。

- 状态通过 `business_identity_capability(route)` 区分原群精确样本 `sample`、同账号/绑定/作用域的其他群已配置独立后端 `requires_member_approval`、无配置或不匹配 `pending`。能力读取不查询商户后端、不授权成员；接管、试运行、当前成员、已批准商户与发送条件不变。无需数据迁移，回退此提交只恢复旧状态展示。
- 先在原 head 加断言，执行 `.venv/Scripts/python.exe -X utf8 -m pytest -q '.scratch/workbench-main-switch/test_local_reply_backend.py::test_workbench_native_local_reply_combination[True]' --tb=short`：1 失败，实际接管后 API 返回 `pending` 而非 `requires_member_approval`。修复后真实 local-reply 装配用例同时覆盖已配置与未配置，保留 SCRM 交接、识别、库存与事项回读；未批准成员、员工、未选群、旧 epoch、成员/目录失效与禁发均有断言。三类前端标签由 Node 定向用例验证。
- 最终 `.venv/Scripts/python.exe -X utf8 -m pytest -q .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_main_backend.py .scratch/workbench-main-switch/test_sample_inventory.py tests/test_workbench_wecom_group_whitelist.py tests/test_workbench_group_whitelist_ui.py --tb=short`：103 通过，0 失败或跳过，61.86 秒。首次实现因缺省后端动态属性触发 1 失败，改为仅调用类上明确声明的能力方法后整组复跑通过。Windows Python 3.13.17、Node 24.22.3；`git diff --check` 通过。
- 合成 Edge headless 执行 `node .scratch/group-onboarding-global-members/browser_acceptance.mjs --output <临时目录>` 通过；`evidence/05-business-identity-capability.png` 显示样本与逐人核准标签均不代替接管证明。该浏览器 fixture 提供能力替身；实际装配的三个能力值由 Python 状态 API 回读验证。
- 上一 head 的全量集由 Sol 独立完成：Python 3.12，`python -B -X utf8 -m pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch --durations=12`，1632 通过、2 跳过、exit 0；本轮仅跑受影响定向集，不把上一 head 的全量结果当作本轮或 Actions 的结果。Actions 因付款或额度未执行，Linux 矩阵与真实实例未验收；不部署、不合并。
