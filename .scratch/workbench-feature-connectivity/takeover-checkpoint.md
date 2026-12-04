# 01–24 主控移交检查点：原 Orca Sol 已停止

记录时间：2026-12-05 00:56 Asia/Shanghai。

## 写入权与调度权释放

- 已完整读取原目录 `takeover-request-2026-12-05.md`。用户指定本机 Codex Desktop 原对话接管完整01–24的主控、验收和唯一集成写入权；本 Orca Sol 自接管指令到达起停止新派工、测试、返工、提交、推送和PR写入。
- 本文件是本次唯一必要交接写入，不提交、不推送。完成本文件及只读安全核对后，原主控不再改产品或集成文档。后续旧Worker回执/自动唤醒只转交信息，不自动恢复调度或写入；仅用户明确恢复原主控职责才能恢复。
- 三个运行中的本机只读子审查均已收到停止指令并明确结束，无仍在运行的自有测试/服务/浏览器或端口。没有派发12返工，没有联系任何Worker要求继续，没有停止真实SCRM、受管服务或删除工作树。
- Run、原Worker、所有分支、唯一总PR和成果全部保留。此为主控移交，不是取消程序，不将01–24标完成，也不把12视为验收或锁已释放。

## 身份、Git与现有账本

- 原Sol真实身份：`orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`；接管前实际 `orca status --environment local --json` 核实 `caller.live=true`，Orca `1.4.287`。新接管者不得冒用原sender。
- 唯一Run：`run_9a35a14b3d78`，本次实际 `run-current` 已核实。不得建立重复Run或总PR。
- 唯一协调/集成工作树：`C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`。
- 分支：`codex/workbench-feature-connectivity`。
- 当前HEAD：`d618ba022e093f6e0a867f163e2cb14b49533684`。接管指令后实际只读核对未变；尚未集成12。
- 正式远端：`https://github.com/reterwang/automated-group-operations.git`。本轮接管前已核实远端集成tip为上述d618；接管指令后不再fetch/push或进行远端写入。
- 最新已验收产品：`41f96bdbb0dde9cec9cf5a73b24eb3c9428138e8`，已验收集成01、02、03、23，共4/24。后续a612/d618仅协调资料，不增加已验收产品。
- main最后核实：`ecaabd2dd9bb18712d1f2544b09989631227795d`，本程序未改main。
- 唯一总PR：[#10](https://github.com/reterwang/automated-group-operations/pull/10)，最后核实open/draft、未合并、head=d618；正文仍4/24及12执行中，本次未更新。
- 接管指令后、创建本文件前 `git status --porcelain=v1` 为空，tracked工作树干净。预期本文件是唯一新增未提交文件；ignored精确快照、探针及测试报告原样保留。
- `program-status.md` 最后更新时间仍为2026-12-05 00:07，12仍写执行中；本次不再更新它，应以本检查点补充12交付与审查发现。`evidence/12-sol-acceptance.md` 尚未创建。
- 原目录 `C:/Users/admin/Desktop/AI项目/自动化群运营系统` 只读保护，未reset/clean/switch、覆盖、批量stage或整包复制。

## 12 精确交付与范围

- 原Worker：asus16，工作树 `C:/Users/Administrator/orca/workspaces/automated-group-operations/greenling`，默认Codex，setup=skip。
- Task：`task_fb3e1b0822ba`；Dispatch：`ctx_8bd690023f82`。
- 固定基线：`a612d989ebcd786315b69a352ff78c676e125db9`。
- 分支：`refs/heads/manual-group-notice-adapter`。
- 交付SHA：`e45aa33f3a51f803138c4722aaee7b6c61ef9506`；产品/Worker测试SHA：`0b83f9e5d450c11d4fffa5dd69dcd2a3a56670c8`。
- e45是0b83的直属证据文档提交，Sol已用 `git diff --exit-code` 核实两者产品/测试/说明文档树一致。两提交均含 `[skip ci]`。
- Sol接管前已精确ls-remote读回并fetch e45，核实a612祖先关系、完整diff/允许范围及 `git diff --check`。正确范围比较是 `git diff a612d989ebcd786315b69a352ff78c676e125db9...e45aa33f3a51f803138c4722aaee7b6c61ef9506`；不能用分叉后的d618..e45误判主控资料删除。
- 累计11文件均在授锁内：6产品、2新增测试、2说明文档、1Worker证据。未改既有 `tests/test_workbench_group_send.py`。
- 产品文件：`middle_platform/config.py`、`middle_platform/workbench_group_send.py`、`middle_platform/workbench_bridge.py`、`middle_platform/web/workbench/admin.js`、`integrations/scrm106/wecom_customer_service_demo.py`、新增 `integrations/scrm106/scrm_manual_group_send.py`。
- 新测试：`tests/test_scrm_manual_group_send.py`、`tests/test_workbench_connectivity_manual_notice.py`；说明文档：`docs/integrations.md`、`integrations/scrm106/README.md`。
- Worker证据：`.scratch/workbench-feature-connectivity/evidence/12-manual-group-notice.md`，存在于e45，尚未合入本协调分支。
- 精确验收快照：`runtime/connectivity-acceptance/12-e45aa33/`；来源archive：`runtime/connectivity-acceptance/12-e45aa33.tar`，均Git忽略。不切换主控/Worker检出，不把候选SHA当已验收基线。

## 12 审查发现：不再派返工，只交接

### Standards / 安全轴

- 子审查 `/root/review02_standards` 未发现明确编码标准违例或可操作气味，但已在合成connected链路确证一项 **P1安全候选**，最终定级及处置交新主控。
- e45产品 `middle_platform/workbench_group_send.py:376` 最后一次epoch/白名单检查与 `middle_platform/workbench_group_send.py:384` SCRM POST不在同一撤销事务保护内。延迟POST窗口，经原 `whitelist.save` 把目录撤销为test/off，确认 `permit=False` 且命令数仍0，再放行POST，两种撤销仍得到submitted，各触发一次11029。
- 这违反12派单“目录撤销至test/off必须零通道调用”和防校验到提交间变化的要求；绿专项不抵消此发现。未调用真实服务，产品未改，未向原Worker发返工。
- 独立探针5 passed，覆盖production阳性、test/off单元及test/off真实connected回环。
- 证据：`runtime/connectivity-acceptance/12-standards/test_notice_handoff.py`、`runtime/connectivity-acceptance/12-standards/test_connected_notice_revoke.py`、`runtime/connectivity-acceptance/12-standards/probe-results.txt`。最后命令exit=0，回环fixture已退出，无遗留session/PID/端口。

### Spec / 行为轴

- 子审查 `/root/review12_spec` 自己覆盖的规格行为未发现可复现实现P2；此结论不否定安全轴新增撤权竞态。`_epoch`已等价实际授权回调，“另建动作”清空目标和正文，不自动复制unknown；SCRM密钥CONFIG复用疑点也已排除，不应当作缺陷重提。
- 独立探针保留原 `weiling_exec_command` 并仅截获HTTP边界，核实11029实际wire为client/type/data(conversation_id/content)、不受自动规则/营业窗口阻挡、七维键冲突、五种SCRM占位后撤销/换client、unknown防重和回执脱敏。
- 首跑18 passed、1探针自身failed：误查未核实契约回滚后不存在的表，并非产品失败。停止指令前已完成原探针修正重跑19 passed，42.98秒；session `23157` exit=1、`59035` exit=0。未修改产品。
- 证据：`runtime/connectivity-acceptance/12-spec/spec-independent.xml`、`runtime/connectivity-acceptance/12-spec/spec-independent-final.xml`及同目录ignored探针。已停止，无未结束命令、服务、浏览器或端口。

## 已运行测试与进程归属

- Worker自报643 passed、0 failed/skipped/cancelled，含最终Orca connected公告与独立SCRM恢复浏览器，未运行CI。完整分组、首次红测/fixture修正及命令在Worker证据中；不是Sol独立643通过。
- Sol独立在精确e45 archive使用 `runtime/connectivity-acceptance/venv/Scripts/python.exe`（Python3.12.13），运行 `python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_connectivity_manual_notice.py tests/test_workbench_group_send.py`。
- 实际结果46 passed、0 failed、1 skipped、0 cancelled，94.49秒。唯一skip是按需connected公告Orca浏览器，**尚未Sol实际运行12最终版公告或独立SCRM浏览器**。报告 `runtime/connectivity-acceptance/12-e45aa33-specific.xml`；exec session `98611` 已exit=0。
- Sol Node24.15.0对 `middle_platform/web/workbench/admin.js` 的 `node --check` 通过。尚未运行Sol相邻矩阵、集成接缝或12实际浏览器；接管后不补跑。
- 首次误用Worker机器的 `%LOCALAPPDATA%/OrcaDevTools/AutomatedGroupOperations/venv/...`，本机不存在而在执行前CommandNotFound；之后改为上述既有本机venv。不是产品断言失败，未联网安装。
- 本次恢复初次只读 `orca identity --json` 被CLI拒为unknown command，无副作用；随后依官方指南 `orca status --environment local --json` 正确核实身份。
- 接管后只读Win32_Process核查，没有匹配12 archive、12-standards、12-spec或pytest的存活Python/Node/Orca测试进程；三子审查也明确确认无遗留自有进程。未发现需要停止的自有监听端口。本次未启动Sol浏览器tab，未触碰受管19483/19484/18082/18079。
- 所有现有ignored快照、探针、临时数据和报告保留，不做清理。没有将超时当退出，也没有停止真实SCRM/受管服务。

## 未处理来信与锁

- 当前需要新主控处置的Worker完整来信：`msg_ac59dfb1e82f`，12 worker_done，Task/Dispatch及e45如上，outcome=succeeded。原Sol尚未回复、未发返工、未验收/集成。不要仅因Orca Task已结算就关闭正式票或自动启动业务下游。
- 本次三个子审查最终来信均已读并完整转述于本文件；均停止。历史01/02/03/23问题与交付已按旧账本处理，不重答过期问题或重派已验收票。本次未消费式轮询 `check` 信箱；不存在宣称已核查所有未来迟到来信的保证。
- 12整票锁仍保留：上述6产品、`docs/integrations.md`、`integrations/scrm106/README.md`、`tests/test_workbench_group_send.py`、2新增测试、Worker证据。锁随程序移交新主控，原Sol停止行使写入权；**不是已验收释放**。
- 01/02/03/23已验收集成且锁已释放。04仅备单，未授实际执行锁；20/22未派工、未授锁；其余票按原完整任务图待前置，不新增业务依赖。
- 正式12仍缺11029提供方响应契约、真实机器权限及正式路由证据；生产 `MANUAL_NOTICE_RECEIPT_VERIFIER=None` fail-closed，不把合成verifier/HTTP200/truthy当正式成功。正式缺项与已发现产品竞态分开，不可宣称5/24或解锁依赖12的13/16。

## 下一主控可用准备及边界

- 04完整派单和原脏工作选择性复用资料已经在分支内；上次laptop32 environment仍 `remote_runtime_unavailable`。本次接管文件明确新主控直接本机实施、不等待其恢复；原Sol未另派、换机或更改原Worker数据。
- 20准备子审查 `/root/review02_scope` 已停止，所有只读命令exit，无进程/端口；未写 `runtime/connectivity-acceptance/20-preparation.md`，未形成最终全锁/验收矩阵。
- 其已有结论：20无业务前置，不依赖12普通文字回执；主要缺口为每群持久配置/独立启停、正常页面/API/remote/bridge/runtime控制链、真实运行状态及标准启动可信读取装配。与04确定争用 `app.js`，如补装配也争 `server.py`；22同样争 `app.js`。不得拆半票绕整文件锁。
- SCRM group_members缓存/11040刷新尚不能当四维可信完整当前成员和重入身份，12人工公告授权也不等于可信名册或商品判据；现有只读准备不授权伪造正式来源。
- CI本轮经用户明确豁免，未执行/未通过不阻塞但不计通过；不触发/重跑/等待Actions，保留历史计费失败，新commit适用时 `[skip ci]`，不改workflow/付费/分支保护、不重写历史。
- 25、main合并、受管工作台/SCRM部署、真实回调/配置、真实模型/平台写入/通知/群外发及独立收件人验收均未授权。原工作保护、精确SHA、必要审查/测试和唯一总PR合同继续有效。

**交接状态：已停止派工和写入，可以接管。** 本文件完成后原Sol不再写入；当前没有仍在运行的自有测试进程。
