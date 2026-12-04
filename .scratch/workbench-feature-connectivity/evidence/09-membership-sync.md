# 09 会员状态同步：作者实现与隔离验收

日期：2026-12-05，Asia/Shanghai。状态：产品与永久测试已冻结，等待 Sol 独立审查；正式提供方依赖未就绪，不关闭整票。CI 按用户决定豁免，未查询、触发、重跑或等待，不计通过。

## 版本、授权与实际范围

- 原 Run `run_9a35a14b3d78`，唯一总 PR #10；本机接手，无新远程 Task/Dispatch。
- owner `/root/review_04_final`；独立票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-09`，分支 `codex/connectivity-local-09`。
- 开工基线 `d9bf61143202bdcf365aaaae39c37e1800a2fa7b`，开工核对 HEAD 与干净状态。冻结产品与永久测试 `6fbbfbfada59e98db4028653e26f2d772e9bba6a`，提交含 `[skip ci]`。
- 冻结提交相对基线恰 9 文件：`middle_platform/contracts.py`、`middle_platform/business.py`、`middle_platform/workbench_runtime.py`、`middle_platform/web/workbench/app.js`；新增 `tests/test_workbench_connectivity_membership_sync.py`、`tests/test_workbench_membership_sync_ui.py`；仅局部增强 `tests/test_trade_business.py`、`tests/test_workbench_connectivity_runtime.py` 的两个原会员阳性；`docs/integrations.md`。
- 仅本文件追加作者证据。没有修改 API、remote、bridge、server、config、store 或 17 的独占文件。产品冻结后未改。
- 主控指定最终仅合入纯协调 tip `3ee4030c17908d01d9a136a02718c4f647698a74`；截至本记录尚未合入、未推送，等待主控独立验收后续办，不追其它票产品。

## 已实现的公开行为

可信 member 机器事件只作提示；正常标准 `create_app(settings, trade_adapters=...)` 的 full 运行从权威 resolve 核对稳定商户、完整六坐标、joined/left、当前性、权限、真实源观测与 source_change。事件没有新必填字段，显式 source_change 才要求逐项相符。不同来源或目标不比较修订；同来源内拒绝旧修订、同修订冲突、源观测倒退和身份换绑。同一权威变更换事件包装仍指向首批次原动作键。

原动作占位先持久，再复核当前状态、权限、路由 epoch 以及持久化最新已知权威变更，之后才 execute。重入、读失败、撤权和已知新修订均不能提交旧状态。仅既有 `sync_membership`，保持 `remove_group_display_only=true`；不改变库存、售出或商户权限。

Semantic inspect 修正为实际 payload.operation，并携带原动作键、原 payload 与尝试。execute、自动 inspect、人工 inspect 共用有限状态、同动作/目标/变更/尝试关联及安全字段归一化。超时、中断、unknown/submitted 不重 execute。原始安全回执先追加不可变历史再更新当前判定；错误关联或读中撤权保留安全原回执但不确认，凭据与任意嵌套载荷丢弃。

仅同动作 inspect 明确未执行、允许同键重试、关联及当前 attempt 核实后开放人工 retry；仍核当前版本、原因、权威状态和权限。消息未发送证明不能放行平台同步。原消息与 mark_sold 结果契约保持。

正常运行记录按 operation 区分会员同步；原权威快照、提交前复核、稳定目标、源观测/不透明版本、提交与效果核实、原回执及判定历史可读。GET/展开/刷新均只读。核对复用现有角色、CSRF、expected_version 与必填原因；409 只刷新并保留草稿，不自动 POST；reply_admin 隐藏执行入口并保留原服务端拒绝。

## 最终实际验证

报告根为 `C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/`；使用该根 `venv/Scripts/python.exe -m pytest ... -q --junitxml=<报告>`，`PYTHONDONTWRITEBYTECODE=1`。下列矩阵各自记录，不相加为全量数量。

| 范围 | 真实结果 | XML |
| --- | --- | --- |
| 冻结产品两份新专项：33 个标准 full/connected 行为 + 18 个 UI 行为 | 51 passed，0 failed/errors，1 opt-in browser skipped，91.09 秒 | `09-final-specialists-r2.xml` |
| 实际 Orca 正常页面验收，同冻结产品与永久测试 | 1 passed，0 failed/errors/skipped，44.37 秒 | `09-browser.xml` |
| 业务、full、bridge、消息路由、防重账本、runtime、HTTP unknown/retry 必要相邻 | 144 passed，4 failed，0 errors/skipped，140.22 秒；4 项均基线继承，见下表 | `09-final-neighbors.xml` |
| 固定 BASE 独立 git archive，复现全部 4 项继承失败 | 4 failed，0 errors/skipped，7.35 秒 | `09-baseline-inherited-failures.xml` |
| 普通来源伪造成员拒绝、可信变更去重/冲突、缺配不能用页面会话替代、full synthetic 不放权、服务器 sandbox 旧回投 | 9 passed，0 failed/errors/skipped，2.54 秒 | `09-source-auth-seams.xml` |
| 原业务会员与原 01full 会员阳性，仅批准两处具名合成 proof 增强 | 2 passed，0 failed/errors/skipped，15.13 秒 | `09-existing-membership-green.xml` |
| UI 相邻：会员、通知、卖家录入、原帖证据 | 43 passed，4 既有 opt-in browser skipped；此后仅本票快照措辞和两原因映射，已由最终专项验证 | `09-ui-neighbors.xml` |

`node --check middle_platform/web/workbench/app.js` 和 `git diff --check` 通过。没有把 skip、失败文件的 green 名称或 CI 豁免计为通过。

### 实际 Orca 浏览器

Orca 1.4.287，读取当前内置 orchestration、orca-cli 及 browser reference；使用已核实 worktree selector `path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`。独立标志 `ORCA_CONNECTIVITY_MEMBERSHIP_BROWSER=1`；仅随机回环 `http://127.0.0.1:3127` 的临时 connected 服务，标准 full 上游经隔离 HTTP 边界与合成权威平台相连。

正常登录 → 运行记录 → 会员动作抽屉，读原来源/六坐标/待核实/安全 execute 历史；填必填原因点同动作 inspect → 效果已核实及 execute/inspect 历史；重启上游再刷新从列表重开，历史仍可读且 GET 不重读权威源。最终 `execution_count=1`、`effect_count=1`，SCRM 出站表与 messenger 发送均为零。

日志/回执 `09-browser/membership-browser-{log,receipt}.json`；三张截图已目视并复制留存为 `09-browser/membership-{1,2,3}.png`。finally 最后记录 `closed=true`，服务 shutdown/server_close/thread join 完成；3127 端口无监听。全部合成来源清楚标记，未访问受管固定端口或真实平台。

### 4 项继承失败，交 24 集中核对

独立基线来自 `git archive d9bf61143202bdcf365aaaae39c37e1800a2fa7b`，目录 `runtime/connectivity-acceptance/09-baseline-d9bf611`，无本票产品覆盖。与候选矩阵逐项同错，未修改越锁旧测试或需求实现。

| 完整 nodeid | 两版本一致的失败事实 |
| --- | --- |
| `tests/test_trade_reply_routing.py::ReplyRoutingTests::test_current_batch_routes_cross_group_and_private_replies_without_changing_origin` | 旧断言跨群共一项，实际按群为两项；期望 1，实际 2 |
| `tests/test_trade_reply_routing.py::ReplyRoutingTests::test_group_revision_routes_to_current_batch_and_preserves_original_group` | 旧断言跨群改原项数量 7，原项仍为 5 |
| `tests/test_workbench_runtime.py::WorkbenchRuntimeTests::test_group_pause_does_not_block_shared_demand_in_another_authorized_group` | 旧 helper 断言仅一个共享需求，按群实际两项 |
| `tests/test_workbench_runtime.py::WorkbenchRuntimeTests::test_split_merge_preserves_quantity_sources_and_checks_every_source_version` | 合并未提供显式 quantity，既有合同拒绝 `merged quantity requires an explicit reviewed target within the source remaining quantity` |

这组与已验收 04 群内事项和显式合并数量合同的兼容由主控/24 登记处理，09 不以放宽权限、跨群合并或删除测试通过。

## 红绿索引与真实失败保留

| 纵向片 | 首次失败证据 | 通过证据 |
| --- | --- | --- |
| 原 operation 与目标核对 | `09-red-inspect-operation-public.xml`：1 failed，inspect 错发 backend | `09-green-inspect-operation.xml`：1 passed |
| 缺权威 proof 不 execute | `09-red-source-evidence.xml`：1 failed | `09-green-source-evidence.xml`：2 passed |
| 同权威变更换事件包装仍同键 | `09-red-canonical-change.xml`：1 failed | `09-green-canonical-change.xml`：3 passed |
| 排队后重入/换绑/撤权/读失败 | `09-red-preexecute-authority.xml`：4 failed | `09-green-preexecute-authority.xml`：7 passed |
| 来源修订与乱序 | `09-red-source-order.xml`：4 failed、1 passed | `09-green-source-order.xml`：5 passed |
| 错动作/operation/目标/变更/attempt/权限的 inspect | `09-red-inspect-association.xml`：6 failed | `09-green-shared-receipt.xml`：8 passed，含自动/人工及阳性 |
| 自动 inspect 不能误 confirmed | `09-red-automatic-receipt.xml`：1 failed | `09-green-shared-receipt.xml`：8 passed |
| 未执行仍须同键许可 | `09-red-retry-proof.xml`：1 failed | 正确/拒绝配对纳入最终 51 passed |
| 坏 source 结构不能 503/不能授权 retry | `09-retry-pairs-and-malformed.xml`：26 passed、1 failed | `09-green-malformed-receipt.xml`：6 passed |
| 读中撤权保安全 raw 不确认 | `09-red-readback-revocation-audit.xml`：1 failed | `09-green-readback-revocation-audit.xml`：1 passed |
| 已知 rev11 后旧动作 reader 倒退 rev10 不能获得重试许可 | `09-red-known-source-rollback.xml`：1 failed | `09-green-known-source-rollback.xml`：3 passed |
| execute 坏 state 仍留安全动作/目标/回执字段 | `09-red-malformed-execute-audit.xml`：1 failed | `09-green-malformed-execute-audit.xml`：1 passed |
| 原会员阳性旧 fixture 缺权威 proof | `09-existing-membership-red.xml`：2 failed | 仅具名增强两处，`09-existing-membership-green.xml`：2 passed；原事件与业务断言保留 |
| UI 列表/来源 | `09-ui-records-red.xml`：2 failed | `09-ui-records-green.xml`：2 passed |
| UI retry 严格门禁/角色 | `09-ui-retry-red.xml`：6 failed、3 passed | `09-ui-retry-green.xml`：9 passed |
| UI 原因/版本/409 | `09-ui-inspect-red.xml`：3 failed、1 passed | `09-ui-inspect-green.xml`：4 passed |
| UI 同键 retry 表单 | `09-ui-retry-form-red.xml`：1 failed、2 passed | `09-ui-retry-form-green.xml`：3 passed |
| UI 快照与撤权原因 | `09-ui-authority-red.xml`：1 failed | `09-ui-authority-green.xml`：1 passed |

不计产品红例的夹具/断言失败也保留：最初 `09-red-inspect-operation.xml` 是 loopback bound method setup 失败，之后才有真实 public 产品红例。`09-green-inspect-association.xml` 实为 6 passed、1 failed；新增 postflight resolve 后测试误取最后请求，改为按真实 inspect 路径取请求，未放宽关联断言。

`09-final-specialists.xml` 实为 50 passed、1 failed、1 skipped；`09-green-timeout-restart.xml` 与 `09-timeout-restart-diagnosis.xml` 均 1 failed，不能按 green 文件名计通过。根因是新夹具把内部管理 client 与 remote HTTP 边界共用 Flask cookie jar，restart 的内部 login 改了 csrf，remote 缓存旧 csrf 却因共享新 cookie 在 GET 返回 200，随后 POST 403。仅新夹具分离 `remote_client`；重启后其新 jar 无会话，正常 GET 401 → remote 登录 → 新 csrf → POST 通过。没有改成员 approved、商户权限、操作员角色或产品 API/bridge。`09-green-restart-session-fixture.xml` 2 passed，最终 `09-final-specialists-r2.xml` 全部相关场景通过。

## 正式依赖与交付边界

正式具名 provider 身份解析、当前成员来源/源修订、读写与 inspect、六坐标/动作/attempt 回执关联、幂等保留及同键重试合同仍缺材料。`/v1/trade/*` 是我方归一化协议，不冒称提供方真实路径；缺配或证据不足保持待核。隔离浏览器和合成成功不代表正式同步已启用、真实链路已通过或整票关闭。

未合 main、未部署或更新受管工作台、未操作真实群/回调/在用 SCRM、未读取正式库或凭据、未调用真实模型/平台/通知。原 Desktop 脏树未修改。等待主控独立验收后，仅合入指定协调 tip，再普通 push 本票分支并精确 ls-remote 读回；由唯一主控串行集成总分支。
