# 02 全层暂停与恢复：整票实施

当前派单补充：[CI本轮经用户明确豁免](ci-waiver-2026-12-04.md)。不主动触发/重跑/等待Actions，后续本票提交适用时加`[skip ci]`；不重写已交付提交、不改workflow/计费/全仓Actions/分支保护。必要代码审查、精确SHA、测试、浏览器、集成接缝和原整票锁仍保留，25边界不变。

你是Orca Terra执行Worker，只交付02整票，不是本程序主控。Sol为`orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`，完整程序Run `run_9a35a14b3d78`。01–24由Sol持续调度，25不在授权内；只推本票独立开发分支，不另开PR。

## 固定基线与开工闸门

- 唯一正式仓库：`https://github.com/reterwang/automated-group-operations.git`。
- 完整固定基线：`1f8d9d0a22f6d799051d645954b4d6351c1de90f`，已推送`refs/heads/codex/workbench-feature-connectivity`并由Sol精确读回。包含01交付741356a及23交付ad58e82a的已独立验收产品。01串行集成产品树与固定验收快照一致，相邻复验5 passed、29 deselected；01与23均已通过独立验收及集成，此后主控账本文档tip不改变本票固定开工SHA。
- 开工先核对`git rev-parse HEAD`、`git status --porcelain`、`git remote get-url origin`，必须是上述精确SHA、干净工作树和正式远端。否则停止写入并问Sol，不reset/switch原目录。
- 在实际Worker身份下核实`whoami`、隔离项目Python、现有默认Codex provider及后台Git读取。asus16既有Magpie provider/gateway已核实；裸CLI无OAuth不代替该模式的实际执行判断。不要切模型/路由、重新登录或复制凭据，不记录key/token/配置正文。沿用默认Codex，不传model/effort；`--setup skip`。
- 必读本检出`AGENTS.md`、`GLOSSARY.md`、`docs/agents/issue-tracker.md`、`docs/agents/triage-labels.md`、`docs/integrations.md`、`.scratch/workbench-feature-connectivity/spec.md`、`issues/02-pause-resume.md`、`orca-program-brief.md`，相关ADR若存在也读。ticket-drafts仅历史。固定基线账本可能仍记01待集成，以本自足派单的实际基线及Sol后续原Dispatch指令为准。
- 本票业务前置无。02整票锁在01验收、集成、复验和push后一次授予；laptop32的04/05/07因整票共享business/UI文件调度等待，不是新增业务依赖。每台默认一个活跃Worker。

## 一次授予的完整写入集合

产品文件：

- `middle_platform/web/workbench/app.js`
- `middle_platform/web/workbench/admin.js`
- `middle_platform/workbench_api.py`
- `middle_platform/workbench_remote.py`
- `middle_platform/workbench_bridge.py`
- `middle_platform/workbench_runtime.py`
- `middle_platform/business.py`
- `middle_platform/wecom_group_outbound.py`
- `middle_platform/wecom_test_purchase_quote.py`
- `middle_platform/posting_compliance.py`：21:47为已复现的多账号巡检暂停回归批准最小返工扩锁；只传递/复核02账号控制，不改巡检规则或接管20/21。完整指令见`02-rework-account-patrol.md`。

现有测试：

- `tests/test_workbench_controls.py`
- `tests/test_workbench_shared_controls.py`
- `tests/test_workbench_runtime.py`
- `tests/test_workbench_bridge.py`
- `tests/test_workbench_api.py`
- `tests/test_workbench_connected_api.py`
- `tests/test_workbench_remote.py`
- `tests/test_wecom_test_purchase_quote.py`
- `tests/test_group_posting_compliance.py`：21:24批准的单文件扩锁，仅同一activation暂停/恢复参数化用例及必要命名；旧提醒零提交、新合法事件一次提交和重复不再发，保留原重启反例。完整决定见`02-scope-reply-posting-test.md`。

已预准可选新增：`tests/test_workbench_connectivity_pause_resume.py`、`.scratch/workbench-feature-connectivity/evidence/02-pause-resume.md`。只在必要时使用，不为抽象而扩层。

以上文件可不改，但整票一次性授锁；任何其他文件或新依赖先通过Orca问Sol，不先写。不得改server/config、run_business/runtime_readiness、SCRM组件、交接身份/时间/recovery契约、主控账本/dispatch/正式票、其他票证据或本机样本启动产品脚本。后续票的规则、文案、正式运输和自动无回应暂停恢复不在02内。

## 交付语义与最小设计边界

1. 正常connected界面可完成全局、账号、群、事项暂停及恢复，特别补齐紧急全局暂停后的正常恢复入口。读回真正生效层级、原因、版本与可操作范围；使用现有角色、CSRF、版本冲突、审计及持久control/事项decision，不重构权限。
2. 下级恢复、保存策略或开启规则不解除上级暂停、部署禁用、白名单、工作窗口和规则范围。人工获准操作与自动规则的既有边界保留；不以新增自动化开关限制人工消息，也不放宽适用人工安全控制。
3. 控制变化只影响适用的未来执行条件。恢复、重启、重新启用均不补发旧工作；不通过刷新due、重建action key或重新inspect把unknown/executing/submitted/confirmed变成可重试。需要时在现有持久作用域控制上记录未来执行起点，范围应精确到global/account/group/item，跨群跨账号不串扰。
4. 不改变01的`runtime_send_after`来实现分群/账号/事项恢复；它是进程起点，应与本票控制起点叠加。保留01的原来源/recovery/新触发检查、旧mode兼容和默认不开启。
5. 原生提交沿用01可选`submission_guard`及原事务。按现有identity的purchase/arrival/source/trigger识别业务触发，不能把旧合法引用目标当旧触发：新求购可引用旧卖家原帖，新到货可引用旧求购。不要将所有purchase时间fresh检查放进共用`_workbench_allowed`而误杀到货。
6. 控制写入与最终提交保持既有串行/事务边界，覆盖暂停/恢复和提交交错；保留动作键、租约和有限回执语义。一般业务的message/backend、native以及受限样本引用端点都要验证实际提交边界，不仅检查UI布尔值。
7. `wecom_test_purchase_quote.py`直接走专用引用端点，不经过full原生outbound；`LocalSampleQuotes`继承其`_block()`。在本次获准公共接缝补适用来源/起点复核覆盖受限样本，保留其独立声明与历史hold，不必修改.scratch后端；如实际发现无法闭环则向Sol提最小扩范围。
8. 自动无回应暂停原因和直接恢复由16交付。02不能用人工按钮代替16，也不提前承包后续规则或运输票。

## 测试、浏览器与安全

按现有`tdd`技能红→绿，一次一个公开行为切片。父规格Testing Decisions已批准正常connected UI/HTTP→合成SCRM回调/既有持久入站→同一业务runner→适配器捕获实际提交→账本和页面读回，不需重新问用户测试方法。复用已有fixture/合成时钟和网络拦截，不建新测试框架。

验收矩阵至少包括：

- 正常公开接口执行四层控制，嵌套暂停逐层恢复及页面全局恢复；运营/管理员边界、CSRF、错误范围、版本冲突、重复恢复和重启持久读回。
- pause前queued、pause期新入站、resume后新触发分别观测：恢复瞬间旧message/backend/native/sample提交增量为零；新合法触发才推进。仅断言队列/内部函数不足以证明。
- 新求购引用旧合法原帖、新到货引用旧求购，按业务触发判断；scope/account/binding/group原有边界、静默、部署禁用、未知与recovery持续拒绝。
- unknown/executing/submitted/confirmed原记录和action key保留，结果不明只沿原inspect；暂停/恢复与发送并发不能穿透。原SCRM恢复保持原时间及零自动外发。
- 既有controls/shared_controls部分测试期待恢复立刻处理旧due/queued，先核实业务场景，再以已批准不补发语义准确调整预期；不得删历史/recovery反例、弱化公开入口或用skip掩盖失败。

使用`$env:LOCALAPPDATA/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe`，不使用真实SCRM环境。首先针对新增测试，随后至少运行：

```powershell
$python = Join-Path $env:LOCALAPPDATA 'OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe'
& $python -m pytest -q tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_controls.py tests/test_workbench_shared_controls.py tests/test_workbench_runtime.py tests/test_workbench_bridge.py tests/test_workbench_api.py tests/test_workbench_connected_api.py tests/test_workbench_remote.py tests/test_workbench_connectivity_runtime.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_workbench_end_to_end.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_workbench_ingress.py tests/test_trade_notifications.py
& $python -m pytest -q .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_main_backend.py
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```

`test_workbench_connectivity_scrm_recovery.py`默认浏览器按需跳过，需明确报告；不能把本票工作台浏览器当SCRM全链浏览器替代。对本票正常connected界面，先读`orca skills get orca-cli --reference references/browser.md`，在独立合成实例证明全局恢复按钮真实生效及同版结果，tab不focus；引用PowerShell的`'@eN'`，密码用stdin。清除测试进程`ORCA_ENVIRONMENT/ORCA_PAIRING_CODE`以免误作远端浏览器命令，Orca编排仍按preamble用local。浏览器不可用准确报缺项，不伪称通过。

测试先清理测试进程中的真实SCRM/WeCom/Trade/Middle Platform/Autoloop/Q13/工作台环境覆盖，独立数据/DB/空env和回环端口。禁止受管端口19483/19484/18082/18079、正式货盘、真实模型/通知/平台写入/真实群和收件人；不改回调/进程归属、不部署或启动原服务。新增能力默认不开启。standalone脚本顶部USER_CONFIG和CLI覆盖，无新内联注释或单字母变量，无关代码不动。

## Git、交付与停止条件

- 用户已授权本票独立开发分支提交/push。仅本票分支，不能推main或总集成分支，不能另开PR；唯一总PR是#10。
- 该机缺Git作者配置，Sol已核对本程序既有身份。本票commit及必要merge明确批准仅命令级使用`git -c user.name=Reterwang -c user.email=Reterwang@gmail.com`，不写local/global/system配置、不改认证，不伪造其他作者。
- 交付前fetch正式`refs/heads/codex/workbench-feature-connectivity`，核对最新已验收产品；若有新产品集成须合入并重验。纯主控文档tip无需无限追逐，但可无冲突合入；共享/业务冲突交Sol，由本Worker返工，Merger不代补功能。
- 交付完整ref/SHA、固定基线祖先、全diff文件清单、命令及真实passed/failed/skipped/cancelled分开、UI/版本/行为证据、持久化/不补发/并发反例和外部缺项，证据仅写本票文件。初次失败和修正保留，不只给最终绿灯。
- 用原preamble要求的`worker_done`回报，不自行关闭票或释放锁。缺权限、协议、范围或方法需变时用Orca问Sol并结束回合等答；不转问用户、不换模型/机器、不拆半票或接管后续票。写锁保留到Sol独立验收、集成、复验和push后释放；本票结束不是01–24程序结束。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
