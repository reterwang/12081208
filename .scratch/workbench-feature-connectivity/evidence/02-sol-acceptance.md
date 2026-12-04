# 02：Sol独立验收与返工记录

日期：2026-12-04，Asia/Shanghai。当前阶段：原Worker返工6af5b2c已独立验收并串行集成为ed4289e，产品树一致、接缝5 passed、push精确读回，整票锁已释放。首交付P2与CI失败保留历史；CI本轮已经用户明确豁免而非通过，不再等待计费。本文件不以Worker succeeded关闭工单。

## 固定版本与范围

- Run `run_9a35a14b3d78`；原Task `task_f3d369c223f7` / Dispatch `ctx_3434badd8a4c`；asus16，原分支`refs/heads/connectivity-02-pause-resume`。
- 正式远端读回及fetch均为`018499969cdaf89576f946d5c26b6204262502a0`；固定已验收产品基线`1f8d9d0a22f6d799051d645954b4d6351c1de90f`为祖先，完整11文件差异均在原整票锁和21:24单测试扩锁内，`git diff --check`通过。
- Worker自报最终扩围矩阵519 passed、0 failed、1按需SCRM浏览器skipped、0 cancelled；样本86 passed、Node语法/diff通过及隔离connected四层浏览器。自报与Sol独立结果分开，不以工作台浏览器冒充SCRM浏览器。
- Sol所有验证从0184999的`git archive`隔离快照执行，未使用Worker变动中的工作树或原脏目录。快照及机器私有输出仅留Git忽略的`runtime/connectivity-acceptance/`。

## Standards轴

完整固定差异按AGENTS、接入边界、GLOSSARY及派单/扩锁审查：0明确标准违规、0可操作异味发现。控制写入的业务库→管理库锁序、最终提交前状态/租约/控制复核、原生事务守卫和仅queued清理均未发现确定安全退化；未重排unknown/executing/submitted/confirmed或改动作键。未新增standalone脚本、内联注释或单字母变量。这是静态审查，不代表规格或行为全通过。

## Spec轴与Sol独立反例

发现1项P2：同群多账号时，暂停账号仍执行巡检分类并产生违规记录。依据02派单的精确账号作用域及已批准扩锁要求保留的“暂停时零分类、零记录、零发送”不变量。

根因：`workbench_runtime.py`的`_scope_controls`在未传账号时退回`_account(group)`；bridge对多账号群返回空字符串。`posting_check`在bridge的`action_allowed`中直接放行，posting自身`_group_allowed`又只传群，导致暂停账号没有被复核。

独立规格轴与Sol各自在固定快照、临时目录及socket/urllib全阻断下执行：

1. `PostingHarness.start()`，登记原账号和`other-account`在同一群的员工入站；
2. 既有HTTP控制暂停原账号；
3. 原账号新合法入站的合成违规事件，经正式`/internal/run`执行；
4. 实际读回新增一次classification、一条account_id为被暂停账号的violation记录、posting_check confirmed；message实际提交为零。

规格轴另用原生商品整改fixture复现分类和`publication_link_missing`记录；native守卫False、提交零。一般消息路径反例未复现穿透：暂停账号batch保持waiting，活动账号batch processed，唯一发送载荷对应活动账号。因此这是原暂停不变量/作用域回归，不虚称外发穿透，也不是20/21新巡检需求。

决定：交原Worker最小返工，仅为02作用域接缝增加`middle_platform/posting_compliance.py`产品锁；新反例放原已授02专项测试文件，原巡检测试锁不无限扩大。完整指令见`../dispatch/02-rework-account-patrol.md`。Sol不在集成分支代写功能补丁。

## 独立命令与真实结果

- 独立Python3.12.13在固定0184999快照运行三套main-switch样本回归：86 passed、0 failed/skipped/cancelled。测试环境清除真实业务覆盖，独立SCRM目录、DB和合成数据。
- Sol最初照搬asus16所需的`NODE_OPTIONS=--experimental-default-type=module`，但本机Node24.15.0已拒绝该环境选项，初次语法命令在解析源码前失败。清除此选项后，同一SHA的app.js/admin.js两份`node --check`均通过；不改产品或测试掩盖工具差异。
- 519项扩围矩阵已启动；确定P2后仅停止经过PID/命令行/解释器归属核验的本次矩阵进程，避免继续对需返工版本作无意义全量复验。该次没有最终统计，不声称519通过或把过程点数计作完成；记一次主动停止的命令运行，不伪造逐用例取消计数。修复版改用先专项再适用相邻回归。
- 本次未另启动旧交付版浏览器实例：已有确定P2需改产品SHA，不能沿用旧SHA浏览器关闭修复版。Worker的浏览器证据仍单列为自测。

## CI外部阻塞

历史事实与当时决定如下；后续用户已明确豁免本轮01–24 CI，当前以文末决定及`../decision-ci-waiver-2026-12-04.md`为准，不再因以下计费情况阻塞验收/集成/接力。

精确0184999的push工作流`47345173687`（Offline tests）为completed/failure；Ubuntu/Windows × workbench/core四job均failure且无执行步骤。Windows workbench job `145082856154`的annotation明确job未启动，原因是账户近期付款失败或spending limit不足，需账户侧检查Billing & plans；日志对象不存在返回404。没有证据把这四个job记为产品断言失败，也不能记CI通过。

Sol只使用本机既有Git身份读取该仓库注释，凭据仅在进程内使用、未打印、写文件或跨机复制。Orca浏览器未登录GitHub而返回私库404，未触发新登录/权限；仅本次创建的浏览器tab已关闭。

不修改workflow、不禁用检查、不盲重跑受计费阻止的job、不处理付费设置。离线修复继续；CI门禁保留真实外部缺项，不能以本机通过替代。01/23此前已完成的CI结果不受此条混用。

## 当前结论

02原Worker返工已通过向原Dispatch发handoff唤醒，Orca返回delivery=reopened、followUpOf=`ctx_3434badd8a4c`；本次返工Task `task_16b5b8564b55` / Dispatch `ctx_d6a50445b603`，复用原asus16工作树和分支，state=ready。产品未集成，全部写锁保留。01–24仅01、23已验收集成；后续03/04等仍按完整图和共享整票锁等待。本票修复后再独立复核最终SHA、适用行为、浏览器和CI，main合并、受管部署及真实业务均未执行，25继续待另授权。

## 22:01 返工交付待独立验收

- 当前Task/Dispatch通过`msg_4a2fa169d2af`交付`refs/heads/connectivity-02-pause-resume@6af5b2c33051fa3fa50269fe9e949900948b2c1f`。Sol已从正式远端精确读回并fetch；原0184999及固定产品基线1f8d9d0均为祖先，返工3文件76新增/10删除，完整diff及`git diff --check`通过。
- 返工仅修改已批准的`middle_platform/posting_compliance.py`、原02专项和Worker证据。实现由已受理且批次相符的持久源事件取group/account，贯穿巡检领取、待运行判断以及普通/原生提醒执行复核；不再按多账号同群猜账号。是否充分仍由独立反例、相邻回归及静态审查验证，不预先判通过。
- Worker自报专项15 passed、含巡检相邻矩阵395 passed、样本86 passed，各次0 failed/skipped/cancelled；两JS语法及diff通过。Worker明确未重跑界面无改动的浏览器，旧浏览器结果不冒充6af同版独立证据。
- Sol正在从6af精确Git对象建立新的隔离快照，并复用两轴只读审查。新push CI `47349312409`显示completed/failure，尚需核对本次job注释，不能直接假设旧计费原因或误记断言失败。全锁继续保留，01–24仍仅2票已验收集成。

## 返工固定版独立验收结果

固定产品SHA为`6af5b2c33051fa3fa50269fe9e949900948b2c1f`，Sol由精确Git对象archive到新的忽略目录`runtime/connectivity-acceptance/02-6af5b2c`，独立Python3.12.13、临时数据/库和空SCRM环境，清理真实业务覆盖；未复制原脏工作或使用Worker变动中的检出。

- Standards轴：返工3文件、累计12文件均在授权内，静态0阻断。持久源accepted及batch关联、缺group/account拒绝、不猜群账号、原动作键/租约/回执、旧mode无控制器、分类/计数/权限及事务边界兼容。
- Spec轴：原P2的普通和native反例均通过；暂停来源账号零分类/记录/提交，恢复后旧事件可留记录但零提醒，暂停同群另一账号不影响原账号的新合法事件，准确账号/群/引用、一次提交、重复零增量。持久来源accepted失效/批次错配拒绝；native执行前来源失效或HTTP暂停返回blocked/definitely_not_sent，普通提醒claim后来源失效取消，均零通道调用。规格轴另在独立私有临时archive全网络阻断复跑4文件86 passed、0 failed/skipped，另7组故障反例通过；不与Sol覆盖数重复相加。
- Sol独立专项：15 passed，0 failed/skipped/cancelled，62.76秒；相邻14文件380 passed，0 failed/skipped/cancelled，763.90秒；三套main-switch样本86 passed，0 failed/skipped/cancelled，49.85秒。共481个不同用例，本次未出现测试失败或主动取消；两JS `node --check`及diff检查通过。历史0184999的首次失败/停止不改写。

实际命令（解释器为上述独立venv，工作目录为固定6af快照）：

```powershell
& $python -m pytest -q tests/test_workbench_connectivity_pause_resume.py --junitxml=$specific_report
& $python -m pytest -q -rs tests/test_group_posting_compliance.py tests/test_workbench_controls.py tests/test_workbench_shared_controls.py tests/test_workbench_runtime.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_connectivity_runtime.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py tests/test_wecom_test_purchase_quote.py tests/test_trade_group_patrol.py tests/test_wecom_patrol_native_contract.py tests/test_wecom_whitelist_enforcement.py --junitxml=$neighbor_report
& $python -m pytest -q .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_main_backend.py --junitxml=$sample_report
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```

## 同版正常connected浏览器

Sol通过Orca创建不focus的独立标签，回环前端4900→中台4899，独立临时持久库、BridgeHarness合成识别/货盘/消息及通知替身；full真实业务poll线程运行，正式依赖明确未配置。运行版本读回6af完整SHA、source=synthetic、source_fingerprint=`3df4a11ca3495d35ef0daef08d1e996da5e6c7746da51876545296821e35c9c1`、资产一致true。样本数据来源和正式可用性未混淆，不把替身确认当收件人可见。

1. 总览正常按钮暂停全局；恢复对话框准确显示原因、v1及“只解除全局、不补发旧动作”；确认后toast与HTTP持久读回paused=false、v2、恢复原因、automation_after=1794535231。
2. 账号与群正常入口分别暂停original-account与g1；先恢复群时对话框明确上级约束，成功提示“仍受上级控制约束”。HTTP读回group paused=false/v2，但该群与事项effective_paused=true，blocker精确为account:original-account；随后账号恢复，持久读回false/v2。
3. 正常业务详情暂停及恢复同一事项，读回human_paused=false、effective_paused=false、version=9、持久automation_after=1794535231；原因与层级可读。所有控制变化后仍仅原message动作`reply:cca45b8b218949b89f388ff3ce507fa4d170347d`，confirmed/attempts=1，零恢复补发或换key。
4. 初次在主页面自动刷新间使用过期ref，两次browser_stale_ref均未执行操作；重新snapshot并立即按唯一观察按钮操作后通过，未换端口或启动真实实例。正常页面与测试属于同一产品版本，不沿用Worker旧版浏览器。已关闭仅本次标签，stop标记令本次两个监听和线程正常退出exit0，受管端口/实例未触碰。

持久化/重启、冲突/CSRF/权限、嵌套控制、实际普通及native提交并发/去重/起点不补发由同版专项及相邻行为测试覆盖；浏览器不替代这些反例，也不冒充SCRM原会话测试。

## 当前用户CI决定与下一步

Sol在用户新决定到达前已核实新6af push run `47349312409`确属该SHA，四jobfailure且无步骤；Windows workbench job `145097250296`注释同样明确账户付款/spending limit导致未启动。这一事实保留为未执行，而非产品断言失败或CI通过。

用户随后明确“先不跑 ci 吧 验收 测试没问题就过 不要有阻塞”。Sol已完整读取并同步`../decision-ci-waiver-2026-12-04.md`：CI本轮经用户明确豁免，01–24及24最终验收不主动触发/重跑/等待Actions，未执行/未通过不阻塞；后续本程序提交适用时加`[skip ci]`。不改workflow、全仓Actions、付费或分支保护，不重写旧提交；必要产品验证不减少，25未授权。

本票当前代码/行为独立验收无未闭环缺陷，进入Sol唯一串行集成；全锁保持到集成产品树核对、接缝复验和开发分支push精确读回。完成后立即以新已验收共享SHA接力03，不再等待CI或询问下一批。

## 串行集成、接缝复验和推送闭环

- Sol先提交本轮用户CI决定和独立验收文档为eb6761f，再以`--no-ff`串行merge精确6af，生成`ed4289e54f690e996c2328b3fb641882c957e5fd`。两提交消息均带`[skip ci]`，未重写Worker或历史提交；main/workflow/计费/分支保护均未改。
- 对`middle_platform`、`tests`、`integrations`、`deploy`、main-switch及requirements逐路径`git diff --exit-code 6af HEAD`通过，产品树与已验收快照一致；无机械或业务冲突。
- 在集成树、新独立环境执行下列接缝5 passed、0 failed/skipped/cancelled、41.04秒：02全局恢复旧入站零提交、同群账号巡检、到货新触发引用旧求购；01 full重启旧触发隔离/旧引用目标兼容；01/23 full SCRM batch/maintenance/notification各一次。报告`runtime/connectivity-acceptance/02-integrated-targeted.xml`。
- 正式开发分支push成功，`git ls-remote origin refs/heads/codex/workbench-feature-connectivity`精确读回ed4289e完整SHA。02全部写锁释放，01–24现3票已验收集成；03固定新SHA进入实际asus16 Git/依赖预检并接力，不等待CI。
