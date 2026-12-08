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
