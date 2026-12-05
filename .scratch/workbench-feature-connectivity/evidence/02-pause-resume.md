# 02 全层暂停与恢复：Worker 隔离验证

- 执行机 `asus16`（environment `0f09929b-c61d-46a6-aaac-4068bf64518a`），Run `run_9a35a14b3d78`，Task `task_f3d369c223f7`，Dispatch `ctx_3434badd8a4c`。
- 开工 `HEAD` 为干净的 `1f8d9d0a22f6d799051d645954b4d6351c1de90f`；实际 worker 身份读回正式私库同一基线，使用默认 Magpie provider 和项目隔离 Python 3.12.13，无配置或凭据改动。
- 交付前 `git fetch origin refs/heads/codex/workbench-feature-connectivity` 读回 `288a7cd020fcbc8db0c1a8ef60292542fa071e7c`；相对固定基线只有主控工单、证据与账本文档，没有更新的产品，不需合入。
- 独立交付分支 `refs/heads/connectivity-02-pause-resume`；不推集成分支，不另开 PR。

## 行为与边界

- Connected 正常界面提供全局恢复，账号、群与事项界面显示层级、原因、版本、未解除的上层约束。继续复用角色、CSRF、已有事项决定和审计；按已审阅版本提交范围控制，过期返回 `409`，同版重复恢复不移动起点。重建桥接后仍读回原起点。
- 明确恢复或重新打开全局自动化策略时，持久记录该控制的未来执行起点，和 01 进程起点叠加，不改 `runtime_send_after`。旧入站仍可供识别及查看，但不补发。新合法触发能推进；同群多账号隔离。独立手动群发入口、部署开关、白名单、规则实例、静默和 23 入站/recovery 契约未改。
- 普通消息和平台写入在 runner 的提交边界校验，使用原序列化锁和持久租约。先进入提交边界的动作完成，控制变更不能穿透该次提交；暂停与恢复后不再调用已排队的旧提交。`unknown`、`executing`、`submitted`、`confirmed` 保留原记录、动作键和尝试次数，结果不明只沿原核对。
- 原生动作继续沿用 01 的 `submission_guard` 和原事务：新求购能引用旧合法卖家帖，新到货能关联旧求购；恢复不补发等待开窗的到货。专用样本引用在既有 `_block()` 复核，没有改样本脚本，旧求购和暂停期求购均不触发 endpoint，恢复后新求购才提交。样本声明及有限回执不变。

## 测试证据

- Red：首个 connected 测试先修正环回测试客户端会话（原 `403`），随后确认原实现恢复即多出 1 条旧消息提交（`1 failed`）；加范围起点与提交守卫后该用例通过。新增同群跨账号用例先出现 `0` 次而非 `1` 次实际提交，修正待处理入站的按账号筛选后通过。到货红测首次在暂停期实际跑了 runner、被旧暂停检查提前截断；仅推进时钟的复测验证恢复后的最终提交守卫。
- 第一次规定矩阵 `471 passed, 7 failed, 1 skipped`：4 处主动补发/重建旧跟进的预期被替换成不补发、保留原载荷和释放未使用额度；3 处 Node v20.18.0 将已有 ES 模块当作 CommonJS，未改旧 smoke 测试，验证进程使用 `NODE_OPTIONS=--experimental-default-type=module`。
- 新增 02 专项最终 `14 passed, 0 failed, 0 skipped`。最终规定矩阵 `491 passed, 0 failed, 1 skipped`；跳过的是 `tests/test_workbench_connectivity_scrm_recovery.py:15` 中按需启用的 **SCRM 浏览器** 演练。SCRM 恢复的离线合成回调、稳定原时间及零外发用例通过。本票的工作台浏览器不替代 SCRM 浏览器。
- 受限样本三套回归 `86 passed, 0 failed, 0 skipped`。两个 `node --check` 和 `git diff --check` 均通过。没有取消 pytest 用例。
- 额外 `tests/test_group_posting_compliance.py` 首次 `25 passed, 3 failed, 0 skipped`：同一参数化用例仍预期 global/group/account 恢复后补发暂停期的巡检提醒。Sol 仅批准扩围改此用例；保留暂停期零分类、零记录、零提交断言，恢复后验证旧事件可留下巡检记录但提交增量为 0，新事件严格晚于起点且只向正确群提交一次，重复入站不增发。相邻的跨重启不补发用例未改。
- 修正后将完整巡检套件加到规定矩阵同跑：`519 passed, 0 failed, 1 skipped, 0 cancelled`（巡检 28 项通过，仍只跳过同一个按需 SCRM 浏览器用例）。重新运行三套样本回归仍为 `86 passed`，两个 Node 语法检查和差异检查均通过。

```powershell
Get-ChildItem Env: | Where-Object Name -Match '^(SCRM|WE(COM|CHAT)|TRADE|MIDDLE_PLATFORM|AUTOLOOP|Q13|WORKBENCH)' | Remove-Item
$env:NODE_OPTIONS = '--experimental-default-type=module'
$python = Join-Path $env:LOCALAPPDATA 'OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe'
& $python -m pytest -q tests/test_workbench_connectivity_pause_resume.py
& $python -m pytest -q -rs tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_controls.py tests/test_workbench_shared_controls.py tests/test_workbench_runtime.py tests/test_workbench_bridge.py tests/test_workbench_api.py tests/test_workbench_connected_api.py tests/test_workbench_remote.py tests/test_workbench_connectivity_runtime.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_workbench_end_to_end.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_workbench_ingress.py tests/test_trade_notifications.py
& $python -m pytest -q .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_main_backend.py
& $python -m pytest -q tests/test_group_posting_compliance.py
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```

扩围复验在上述 `-q -rs` 矩阵命令的文件列表首位加入 `tests/test_group_posting_compliance.py`。

## 工作台浏览器

使用 `orca skills get orca-cli --reference references/browser.md`，从仅回环、独立临时库、真实 connected HTTP 桥接的合成工作台走普通页面。浏览器进程环境清除 `ORCA_ENVIRONMENT` / `ORCA_PAIRING_CODE`，标签页不 focus，登录口令由 stdin 提交。Browser 与中台记录版本 `02-isolated`、来源 `synthetic`，源码指纹同为 `91c783f69aefad4ac985b28d59b901ea5115b6c2a0b2913bca16e1a2fd236150`。

- 回环 `6743 → 6742`：总览提交暂停，恢复对话框显示 `isolated full-mode emergency（v1）` 及不补发提示；正常按钮确认后 toast `全局恢复已记录（v2）`。同页 `/api/state` 返回 `paused=false`、v2、恢复原因、起点 `1794535233`，恢复按钮消失，已确认消息仍只有原键 `reply:cca45b8b218949b89f388ff3ce507fa4d170347d`。先前短时实例超时导致 ref 失效，重启隔离实例后读回成功。
- 回环 `19623 → 19622`：正常界面暂停账号和群，先恢复群，页面确认「仍受上级控制约束」；随后恢复账号。真实读回账号及群均 `paused=false`、v2。业务中心同一事项正常暂停再恢复，读回 `human_paused=false`、`effective_paused=false`、v9、持久起点；已确认消息仍为 1 条。均关闭测试标签页和本票临时 fixture；未接触受管实例或真实通道。

## 完整改动范围

- `middle_platform/web/workbench/app.js`、`middle_platform/web/workbench/admin.js`
- `middle_platform/workbench_bridge.py`、`middle_platform/workbench_runtime.py`
- `middle_platform/business.py`、`middle_platform/wecom_test_purchase_quote.py`
- `middle_platform/posting_compliance.py`（P2 返工获准扩围）
- `tests/test_workbench_bridge.py`、`tests/test_workbench_controls.py`、`tests/test_workbench_connectivity_pause_resume.py`
- `tests/test_group_posting_compliance.py`（获准仅改一个参数化用例）
- `.scratch/workbench-feature-connectivity/evidence/02-pause-resume.md`

## P2 返工：同群多账号巡检

- 延续原 Dispatch `ctx_3434badd8a4c` 和分支；本次返工回执 Dispatch `ctx_d6a50445b603`，Task `task_16b5b8564b55`。开工是干净的 `018499969cdaf89576f946d5c26b6204262502a0`。正式集成 ref 读回 `be0a5fbdfbd0998bf76bf6401106e1a9f5e943d7`，相对固定基线仅新增或修改主控文档，无产品变更可合。
- 首次测试准备尝试在生产白名单登记同群双账号，公开写入按现有目录约束拒绝（HTTP `400`，`1 failed, 14 deselected`）；改用现有旧 mode 巡检 fixture，让第二账号正常入站并被工作台观测，但不改变巡检准入。Red：`-k posting_event_account` 在原产品上 `1 failed, 14 deselected`，暂停后仍调用一次分类并落一条违规巡检记录。原提醒提交守卫已阻止外发，这不是外发穿透。
- 在 `middle_platform/posting_compliance.py` 由持久化、已受理且与批次关联的源事件取账号，贯穿巡检领取前、待运行判断，以及普通提醒和原生引用提醒的执行前复核；不回退到按群猜账号。原准入、分类、动作键、租约和回执未改。Green：同一筛选 `1 passed, 14 deselected`。最终用例另核对恢复后旧事件可留记录但不补发，暂停同群另一账号时原账号的新事件仍能向正确群提交一次，重复事件无增量。
- 返工只改 `middle_platform/posting_compliance.py`、`tests/test_workbench_connectivity_pause_resume.py` 和本证据；之前的浏览器结果对应上节版本，本次无界面改动、未重跑浏览器。
- 外部缺项：原交付的 GitHub Actions run `47345173687` 四个 job 为 `failure`，没有执行步骤；Sol 核实 Windows job `145082856154` 的注释为近期付款失败或 spending limit 不足，日志对象返回 `404`。这既不是已执行的产品测试失败，也不是 CI 通过；未改 workflow、认证或计费，由 Sol 协调后续验证。
- 返工结果：最终 02 专项 `15 passed`（含重复事件零增发）；合并回归（含完整巡检）`395 passed`；样本套件 `86 passed`。各次复跑 `0 failed, 0 skipped, 0 cancelled`；两个 `node --check` 和 `git diff --check` 通过。返工基于原交付 `018499969cdaf89576f946d5c26b6204262502a0`，固定产品基线仍是其父提交；复查集成分支 `be0a5fbdfbd0998bf76bf6401106e1a9f5e943d7` 相对固定基线只有主控文档差异。

返工复跑使用与上节相同的隔离 Python、清理环境及 Node 选项：

```powershell
& $python -m pytest -q tests/test_workbench_connectivity_pause_resume.py -k posting_event_account
& $python -m pytest -q tests/test_workbench_connectivity_pause_resume.py
& $python -m pytest -q -rs tests/test_workbench_connectivity_pause_resume.py tests/test_group_posting_compliance.py tests/test_workbench_controls.py tests/test_workbench_shared_controls.py tests/test_workbench_runtime.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_connectivity_runtime.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py tests/test_wecom_test_purchase_quote.py tests/test_trade_group_patrol.py tests/test_wecom_patrol_native_contract.py tests/test_wecom_whitelist_enforcement.py
& $python -m pytest -q .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_main_backend.py
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```
