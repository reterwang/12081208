# Weiling client_id 漂移自动刷新与管理器停止服务修复

Status: in-progress
Type: task
Owner: Sol

## 目标与范围

Weiling 每次登录随机重新分配 Client ID。受管工作台的成员读取与原生群目录必须在
client_id 漂移后自动刷新，且刷新不能改写稳定身份、不能劫持其他绑定的 Client ID，
目录不可达/账号缺失/匹配歧义时必须失败关闭。管理器“停止服务”必须真实停止进程，
停止失败不得再报“已停止”。全程走热修快速通道：推 origin 分支 → 精确 SHA 导出快照部署
→ 回流 PR。

## 变更文件

- `.scratch/workbench-main-switch/wecom_members.py`：`probe_live_clients`、
  `refresh_registry_client`、`write_runtime_client`，`_binding` 漂移自愈，
  `force_refresh` 重探测，配置 `client_id` 退化为回退默认。
- `.scratch/workbench-main-switch/test_wecom_members.py`：漂移自愈、歧义/缺席/不可达
  不写入、force_refresh 重探测等断言（46 通过）。
- `integrations/scrm106/scrm_instance_runtime.py`：`stop()` 校验真实停止结果，
  可执行文件与启动时登记不一致或终止失败时抛 `INVALID_STATE`，保留 pid/状态；
  停止路径改用 `_manifest_from_row`，不再重写 manifest 丢掉 `process_executable`。
- `integrations/scrm106/scrm_account_manager.py`、`scrm_launcher.py`：停止时不再传
  猜测的可执行文件路径，使用实例启动时写入 manifest 的真实 `process_executable`。
- `integrations/scrm106/test_scrm_instance_runtime.py`：新增 5 个停止回归测试。

## 验收

- 无漂移时零写入：registry `client_id=2`、`version=13`、`runtime-client.json` 均不变。
- 漂移时自动自愈 registry + runtime state，`version+1`；稳定身份任一变化则拒绝写入。
- 现场 121 个群目录与 11 名成员昵称可读；白名单接口 version 9、原选择不变；
  全局员工接口 `configured=true` 且返回昵称。
- 后端 19484 / 前端 19483 串行重启后 healthz 双通过。

## Deployment receipt 2026-12-10

- Branch pushed: `codex/hotfix-client-refresh-manager-stop` @
  `2fa184fd3fba25a067b0689404e0ea3d74b8f2c8`；回流 draft PR #18
  （https://github.com/reterwang/12081208/pull/18，base=main@03f100e）。
  分支基线为 02bb6de（同一现场已部署谱系），PR 排队期间现场继续跑热修 SHA。
- 受管实例（Packages root `TradeWorkbench-main-5dc19ea-19483`）in-place 更新：
  新快照 `source-2fa184fd3fba` + zip sha256
  `17F3DFFAC219A636E32A00DC5D33052A9C22CE5369E8A83ECF6AF301E5C79E5E`；
  `main-runtime/wecom_members.py` 替换为快照适配器（SHA256
  `61019631EC1B71D1F03D6CDF57EBC908737CB263BC9167CCB57F8D62B105B50C`）；
  `deployment.json` 更新 source_directory/source_commit/snapshot_archive_sha256。
  旧文件备份于 `main-runtime/restart-backups/hotfix-2fa184f-*/`。
- 部署时对部署目录专属的 `main-runtime/wecom_group_directory.py`（未入库的
  原生群目录适配器）应用同样的漂移自愈补丁（导入 `probe_live_clients` /
  `refresh_registry_client` / `write_runtime_client`，`_binding` 漂移自愈 + 探测
  缓存）。若后续重新部署覆盖该文件，需重新应用此补丁或改用库内
  `WeComMembers.group_directory()`。补丁后文件 SHA256
  `5FA5C98AAA1D206737AE88360CC07F329BC785851969EBA9B81573BCBE171125`。
- 串行重启完成：backend PID 38248（19484），frontend PID 55628（19483），
  两处 `/healthz` 均 ok；`running.json` 记录 source_commit `2fa184fd3fba...`。
- 现场验收（只读）：probe 实测 live client=2 与 registry/state 一致（零写入）；
  白名单 API 121 个群（version 9，测试群 test / 111测试群 pending 原选择不变）；
  全局员工 API 返回成员昵称（如 侠客汇-售后顾问-南廷、万紫微）。
- 管理器（18079）与 Weiling（8060）本轮未重启、未触碰；管理器进程需重启后才会
  加载新的停止逻辑。
- 运行中管理器实际加载 `企微全自动化运营-scrm系统新\scrm106`（未入库运行时
  目录）：同一停止修复已同步应用到 `scrm_instance_runtime.py` /
  `scrm_account_manager.py` / `scrm_launcher.py` 并通过 `py_compile`；
  运行时 `scrm_instance_runtime.py` SHA256
  `4C6697BDA78AA9198C9D07FD9040CB37935821A1CC8CA2C397321AA64B4B93A2`。
  管理器进程需重启后才会加载该修复。
- 未改任何群选择、成员角色或消息；未发消息。

## Comments

- 2026-12-10：根因确认——管理器 `stop_receiving` 用打包版 `SCRM.exe` 路径做进程
  校验，源码模式实际进程是 `python.exe`，`_terminate_process_tree` 校验不匹配后
  静默返回且状态仍被置为 stopped，造成“显示停止但服务仍在跑”。
