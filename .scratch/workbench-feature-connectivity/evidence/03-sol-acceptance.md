# 03 Sol独立验收

日期：2026-12-04，Asia/Shanghai。Sol为本程序唯一协调/集成写入者，Run `run_9a35a14b3d78`；CI本轮经用户明确豁免，不触发、重跑或等待Actions，不计CI通过。25、main合并、部署及真实业务未授权。

## 首交付版本与范围

- 原Worker Task `task_5e52001a0c72` / Dispatch `ctx_21fa2e95e77a`，通过`msg_960216120040`回报succeeded。Worker自报516 pytest passed、0 failed、1独立SCRM按需浏览器skipped、0 cancelled，两个Node语法/diff通过及同版connected浏览器；这些不自动等于Sol验收。
- Sol实际`git ls-remote origin refs/heads/feat-03-effective-copy`精确读回`232fad0c6fbc3071bdee25d5723c1f803ff738ce`并fetch，固定基线`ed4289e54f690e996c2328b3fb641882c957e5fd`祖先成立，diff --check通过。交付提交消息含`[skip ci]`。
- 累计10文件均在03已授完整锁内：6产品、3验证及Worker证据。产品为`wecom_inventory_reply.py`、`wecom_group_rules.py`、`workbench_runtime.py`、`web/workbench/admin.js`、`web/workbench/app.js`及`sample_inventory.py`；验证为03新增专项、bridge既有测试及本地样本实际提交测试。没有改SCRM、运输适配器、事件/动作键或主控正式票。
- 主控tip `a04f027b1f58c84b90c43b7da697e5f9369a71ae`相对固定基线仅协调文档，按派单合同无需无限追赶纯文档；未将它冒充Worker产品祖先。当前未集成232fad0，03全部锁仍保留。

## Sol隔离验证

- 由精确Git对象archive至忽略目录`runtime/connectivity-acceptance/03-232fad0`，不checkout/覆盖任何Worker或原脏目录。Python为本机独立开发venv的3.12.13，环境清除SCRM/WeCom/Trade/Middle Platform/Autoloop/Q13/工作台及NODE_OPTIONS覆盖。
- `pytest -q -rs tests/test_workbench_connectivity_reply_text.py .scratch/workbench-main-switch/test_local_reply_backend.py --junitxml=../03-232fad0-specific.xml`：43 passed，0 failed/skipped/cancelled，18.03秒。包含正常配置→新触发→隔离实际正文、继承/覆盖、决策后改配置拒旧动作且保key。
- 本机Node `v24.15.0`，两份修改JS的`node --check`均通过。其余原派单17个测试文件独立矩阵473 passed、0 failed、1 skipped、0 cancelled，440.15秒，报告`runtime/connectivity-acceptance/03-232fad0-neighbor.xml`。合计43＋473＝516个不同用例通过，1个独立SCRM浏览器按需跳过（`test_workbench_connectivity_scrm_recovery.py:15`），没有把工作台页替代该跳过。
- 相邻矩阵实际包含inventory_reply、workbench reply/rules/bridge/connected API/remote、sample_inventory/main_backend/local_admin_ui、test_purchase_quote、group_replies/arrival_push/new_seller、02暂停/01运行时/23恢复及end_to_end；未重复累加之前已跑的03专项和local_reply_backend。矩阵通过不覆盖所有配置变化后的跨消费者组合，不能抵消下述动态P2反例。
- 规格/行为轴及实现/安全轴分别只读审固定diff和必要上下文，均动态确证下述同一P2，其余未发现新增阻断。确证产品问题已交原Worker返工；未减少精确SHA、独立代码审查、必要测试、同版浏览器或集成复验门禁。
- Sol尚未对本候选版启动浏览器或集成服务，不沿用Worker浏览器结果冒充独立验证；若审查确认缺陷，优先修复最终版再独立浏览器验收。正式平台、真实通道/收件人及SCRM独立浏览器分别记录，不由本票connected页面替代。

## 首交付不接纳：P2跨消费者回归

- 实现轴动态确证新增缺陷位于`wecom_group_rules.py:642–645`：首查文案版本检查进入公共`_review_before_send()`，被`WeComGroupArrivals._verified()`用来核实旧empty事实，导致无关配置变化阻断合法新到货。
- 固定ed4289e与232fad0禁网/临时库六例对照：无配置变化，两版均首查已submitted、新到货transition=1且native离线call=1；仅改new_seller_text或followup_hours 12→13，empty_text保持，旧版仍1/1，新版变`unknown/first_reply_text_changed`、transition=0/call=0、arrival_push缺失。不是将已提交旧首查重放，也不是要求03承接18运输。
- Sol不接纳、不集成、不解锁；原03完整锁仅增加`middle_platform/wecom_group_replies.py`，限首查文案freshness在自身原准备事务内复核，不得污染独立新到货/建议的资格门禁。原动作键/未知不重试/01–02未来起点、样本完整预览校核及有效文案版本不减。返工文件`dispatch/03-rework-first-reply-freshness.md`。
- 标准规格轴的六个独立故障探针已通过：matched/empty继承全局后决定到提交间改配置拒旧正文、override不受无关全局变化影响、旧全局两字段迁移/版本、旧长正文及等旧默认覆盖、迁移后旧写409、库存/成员失效unknown；这些不覆盖上述新到货反例，不能以已绿矩阵抵消确证回归。
- 规格轴另独立对照新到货：无配置变化1 transition/1隔离提交，仅改分群new_seller或empty继承时仅改全局matched，都在empty正文/模式不变时变unknown且0/0，旧首查action保持。两轴证据相互印证；不是正常403/CSRF或unknown输入被误当缺陷。
- 一次`orca orchestration send --environment local --to dispatch:ctx_21fa2e95e77a --type handoff --body-file dispatch/03-rework-first-reply-freshness.md`成功，Orca `delivery=reopened`、`followUpOf=ctx_21fa2e95e77a`，当前返工Task `task_e106bc71f832` / Dispatch `ctx_984395a55594`、state=ready、agent=codex，仍原houndshark工作树。无重复Run、替代Worker、模型切换或旧提交重写；后续只接受本返工最终回执，旧232fad0迟到消息不自动集成。

## 最终返工独立验收通过，待串行集成

- 最终消息`msg_1506d9004e03`来自上述原Worker返工，交付`refs/heads/feat-03-effective-copy@0676fd32ffc2551e39a7f4eda9ba283fb5d1ab25`。Sol再次以正式远端`ls-remote`精确读回并核对Git对象，ed4289e固定基线及232fad0首交付均为祖先，累计/增量diff检查通过。累计11文件仍在授权范围，增量只有两产品、专项及Worker证据，不修改运输、到货、回执或主控文档。
- 原P2根因已修复：公共业务资格不再比较旧首查文案版本；同一比较进入`WeComGroupReplies._gate()`，仍在原`_prepare()`准备前后各检查一次，并由既有`outbound.attempt()`的同一事务包围。动作键、占位、unknown不重试、01/02来源/暂停/未来起点/recovery语义均未改。
- Sol从精确Git对象archive到独立忽略快照`runtime/connectivity-acceptance/03-0676fd3`，清业务环境覆盖后运行`pytest -q -rs tests/test_workbench_connectivity_reply_text.py .scratch/workbench-main-switch/test_local_reply_backend.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py --junitxml=../03-0676fd3-specific.xml`：**127 passed、0 failed/skipped/cancelled**，174.95秒；包含最终21专项、真实样本渲染提交及首查/到货接缝。本机Node24.15.0两文件语法检查通过。首版已绿而本次产品未改变的其它矩阵不无意义全重跑，也不把首版516计作最终版新覆盖。
- 两独立只读审查轴最终均无新增阻断。实现/事务轴5个独立禁网临时库探针全部通过，实际观察准备前后守卫使用同一非空SQLite连接；准备中改正文被第二次守卫以原key拒发，零调用、重启不补发；unknown改配置/重启仍只有原一次调用。规格/行为轴22个独立探针通过：旧配置/样本/unknown、matched/empty×继承/覆盖×拒发/不明原key、准备中改配置，以及同日/跨日新货对照。仅改分群new_seller、followup或全局无关分支不再阻断合法新到货；跨日仍只生成人工建议，重复入站/重启不增发，旧首查不变。两轴探针数与pytest数分开，不按重复场景累计。
- Worker最终报告21专项通过；相邻首次528 passed、1 failed、1 skipped，唯一失败为回环`/internal/run`客户端3秒读取超时，未改任何产品/测试/超时值原样单跑端到端3 passed；其最终唯一覆盖550 passed、0 unresolved failures、1独立SCRM按需浏览器skipped、0 cancelled。此为Worker证据，不冒充Sol127项；首次超时和首交付P2事实均保留。

## Sol最终版Connected浏览器与实际正文

- Sol亲自使用Orca1.4.287、Electron45.4.1、Chromium156.0.8078.100，在上述0676精确快照启动独立回环connected UI1328→后端1327，全部配置、库、账号和事件合成。使用现有`ReplyHarness`实际样本链路，真实模型/普通发送器/业务端点被禁止，样本专用提交被捕获；仅允许回环HTTP，不占受管19483/19484/18082/18079。新helper只在忽略runtime，顶部USER_CONFIG及CLI覆盖；不是修改正式运行配置。
- 实际正常页面登录、保存全局三个分支v1，matched保存分群覆盖、empty明确从旧覆盖切回继承；有效来源/已保存值/草稿分开可见。两个版本冲突分别经浏览器正常PUT得到HTTP409，全局与群草稿均保留、保存按钮禁用；只读eval核对textarea值，未注入JS代替写操作。载入最新值后全局v2、分群v3，保存/刷新前累计提交0，启用实例/起点未改变。
- 两条新合法合成求购分别为`sol03-final-matched`与`sol03-final-empty`，不同获准合成商户。实际捕获恰好两条专用提交，正文逐字等于各自持久preview；matched为`group_override`/群v3，empty为`global_default`/全局v2/群v3，裸占位符为零。保留`source=sample-miniapp-json`、固定演练声明、至多三件可信样本明细、原求购引用、准确四维路由；两个回执均为submitted/not-delivered，不称收件人可见。
- 规则页刷新实际读回两条事件、matched/已核实无匹配状态及“JSON样本·已提交·未验证送达”回执。页面重载后全局有效文案仍可读；最终捕获仍2条、普通发送0。仅关闭本次新建标签页和回环服务，合成证据留在忽略runtime，不动受管服务。SCRM独立浏览器未在本次重跑；14/18/19正式运输、正式平台和收件人验收不由本票替代。
- 操作中一次旧浏览器ref失效，按技能重取snapshot；一次PowerShell内嵌引号使只读eval报语法错，改为正确引号后读回，两者均不是产品失败。两个409是有意反例，不计失败测试。CI继续经用户明确豁免、未触发/等待、不计通过。
- **结论：0676最终返工开发整票独立验收通过，待Sol串行集成、产品树一致核对、01/02/03/23接缝复验及开发分支push精确读回后释放锁。** 25、main合并、部署与真实业务不扩权。

## 串行集成与锁释放

- 主控验收记录提交b240f8a后，以`[skip ci]` merge消息串行集成0676，产生`41f96bdbb0dde9cec9cf5a73b24eb3c9428138e8`；无冲突/代补产品，`git diff --exit-code 0676fd3 HEAD -- middle_platform integrations tests .scratch/workbench-main-switch`通过，产品及测试精确一致。
- 在真实集成工作树清业务环境执行01/02/03/23接缝：全局恢复、同群账号巡检、恢复后新到货引用旧求购、full重启来源/引用分离、connected运行线程通知、SCRM持久恢复，以及03新到货8参数和实际样本正文2参数，共**16 passed、0 failed/skipped/cancelled**，64.57秒。报告`runtime/connectivity-acceptance/03-integrated-targeted.xml`。
- `git push origin HEAD:refs/heads/codex/workbench-feature-connectivity`成功，`git ls-remote`精确读回41f96bd；main仍ecaabd2未由本程序修改。03完整写锁正式释放，进度4/24；CI豁免而非通过。
- 下一frontier为04/05/07/12/20/22，优先04＋12完整无交锁候选。laptop32本次项目登记读取返回`remote_runtime_unavailable`，asus16成功ready；不能凭旧预检派04或擅自换机，先继续可用机器上的12准备/预检。原脏目录其它写入者已推进095b1df，13份04源字节哈希未变；仅准备惰性精选文档，不整提交引入、不接管原工作。
- 已尝试仅一次对最终Worker消息`msg_1506d9004e03`回复验收结果，Orca返回`terminal_not_found`且`effectsApplied=false`：原终端无live pane或durable mailbox，未送达；不盲重试、不为通知重开Task。正式验收结果和锁释放由本账本/工单/唯一总PR记录，不依赖这条通知成功。
