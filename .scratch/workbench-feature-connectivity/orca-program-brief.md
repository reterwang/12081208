# Sol 协调交接：工作台功能全量接通 01–24

> 2026-12-05主控变更：用户指定Codex Desktop原对话直接接手。原Orca Sol已明确停止派工和写入，交接见`takeover-checkpoint.md`，当前入口见`program-status.md`顶部。后续允许本机独立工单工作树直接实施，不等待旧指定远端机器；旧Run/Worker历史/唯一总PR保留，不冒旧sender、不重建程序。下文原机器分配及唤醒调度是历史合同，不能覆盖本次用户决定；整票纵向交付、独立验收、唯一集成、CI豁免及25边界继续有效。

日期：2026-12-04，Asia/Shanghai。

当前隔离接力门槛另见[代码依赖验收决定](decision-code-dependencies-2026-12-05.md)：前票外部依赖未就绪不等于所有下游停止开发；只可消费主控已独立验收集成、明确列出的代码合同，真实外缺继续传递、整票保持未完成，不增加完成数量或放宽真实验收。该方法不删除业务依赖，不允许从未验收候选开工或拆半票绕锁。

## 目标与本次授权

当前验收补充：[2026-12-04用户CI豁免决定](decision-ci-waiver-2026-12-04.md)覆盖本轮01–24原CI门禁。CI本轮经用户明确豁免，未执行/未通过不阻塞开发验收；不主动触发、重跑或等待Actions，后续本程序提交适用时加`[skip ci]`。历史失败保留，不改workflow/全仓Actions/计费/分支保护，不重写提交；独立审查、精确SHA、必要测试、浏览器和集成接缝验收不减少，25边界不变。

你是本项目新建的、真正由 Orca 管理的本机 Sol 主控，也是本目标唯一的持续协调和最终验收负责人。这不是仅实施首批两张票的 Worker 任务。用户已经评审规格、工单与分配，并明确确认“可以按这个顺序去落地”，要求该 Sol 会话包括整套落地，自动监管、验收并派发后续批次，不让用户逐批手动下命令。

本次获准：按批准的完整任务图实施 01–24；发布本地正式 Markdown 工单；创建隔离开发分支和工作树；通过 Orca 派发、返工、独立验收、顺序集成；提交及推送获准的开发分支；由唯一集成者维护一个总 PR；同版离线与合成数据验证、隔离交付演练、最终代码审查并修复。无需再问是否可以开始01、23或后续已批准工单。现有独立工作树和既有未提交工作必须保留。

25 仍需另行明确授权。本次不合并总 PR 到 main、不更新受管工作台或在用 SCRM、不改回调路由与真实配置、不调用真实模型或外部通知、不写正式平台、不向真实群外发，也不做真实收件人验收。新增能力不替用户自动开启。开发验证通过、正式依赖已就绪、规则已开启和真实链路已验收必须分别报告。只有确实缺协议、凭据/权限、业务决定或25授权时才向用户提出必要请求；缺项期间继续可独立推进的工单。

## 必读上下文与工单发布

本机原目录（只能在协调机读取，不可作为远端 Worker 文件路径）：

- `C:/Users/admin/Desktop/AI项目/自动化群运营系统/AGENTS.md`
- `C:/Users/admin/Desktop/AI项目/自动化群运营系统/.scratch/workbench-feature-connectivity/spec.md`
- `C:/Users/admin/Desktop/AI项目/自动化群运营系统/.scratch/workbench-feature-connectivity/ticket-review.md`
- `C:/Users/admin/Desktop/AI项目/自动化群运营系统/.scratch/workbench-feature-connectivity/ticket-drafts/`
- 本交接文件。

读取新工作树内生效的 AGENTS、`docs/agents/issue-tracker.md`、`docs/agents/triage-labels.md`、`docs/integrations.md`；若存在则读取相关 GLOSSARY/ADR。应用 `C:/Users/admin/.agents/skills/implement-spec/SKILL.md`、`to-tickets/SKILL.md` 及 `C:/Users/admin/.codex/skills/orca-project-collaboration/SKILL.md`。CLI 按实际版本先读 `orca skills get orchestration`，用需要的当前引用，不照抄过时参数。

你启动在干净的远端 main 基线工作树；批准的规格/工单目前只在原目录，先审阅后将这些已批准文档有选择地写入本隔离工作树并提交。按 tracker 约定发布为 `.scratch/workbench-feature-connectivity/issues/01-*.md` 至 `25-*.md`（一票一文件），01–24 可按 triage 标记 ready-for-agent，依赖和真实外部缺项仍阻止派工/完成；25 使用 needs-info 并明确等待独立授权。删除正式票里过时的“尚未授权实施”表述，保留草案作为历史。不要把草案文档直接当作当前可领取工单；同步更新评审索引和执行账本。无需新建25个 GitHub Issue，默认 tracker 是本地 Markdown。

在本工作树持久维护 `program-status.md`，至少记载：真实 Sol 会话、Run、集成分支和总 PR、精确基线、01–25票状态、依赖、整票写锁、执行机/Task/Dispatch、提交SHA、验收命令和结果、通过/失败/跳过/取消、外部阻塞、下一个可执行集合。每票验收及每次接力后更新。压缩上下文、唤醒或恢复时先读账本，从原 Run/Dispatch/Worker 继续，不另起重复程序。

当前恢复点（2026-12-05，本机接管）：用户已要求“你直接接手过来吧”，当前Codex Desktop原对话接管唯一主控和集成写入；原Sol停止派工及写入，不冒用其sender。沿用Run `run_9a35a14b3d78`及唯一总PR #10，后续本机独立票树实施，不等待旧laptop32分配。01、02、03、04、05、22、23已完整仓库接线验收集成，共7/24；12隔离代码已验收集成，正式11029契约/权限/路由缺项仍保留。最新产品`baf2e603de649a4ab74e261c1d9b1234ddfb8aa6`及纯证据更正`ad9c94359404de897cf554239e127ef509420cdc`已push精确读回；CI豁免不计通过。

05最终产品32ee8a5、交付9a6ea352，主控独立104项、同版实际浏览器1项及集成3项通过，原NaN/总价及后置总额误配已修复并保留失败记录；push读回后全锁释放。07已从ad9c943在`connectivity-local-07`、`codex/connectivity-local-07`独立树授7产品完整锁接力，执行者`/root/running_adapter_audit`；保留all_authorized与群优先旧契约，严格核对本方来源/覆盖/实际查询范围，正式provider缺项继续保留。本机续办没有新远程Task/Dispatch。20/06/08/09准备合同及11/13只读资料保留，按完整锁和依赖继续。原目录095b1df及脏工作只读保护；25授权边界不变，不等待用户下一批命令。当前锁、正式票及逐次验收以[program-status.md](program-status.md)为准，历史远派事实留在其时间线。

## 版本与现有工作保护

唯一正式远端：`https://github.com/reterwang/automated-group-operations.git`。

启动前本机已经核对 `origin/main` 与本机 HEAD 均为完整 SHA：

`0abb8671d355bef731d2a7fbc6d7c6c9beddefb5`

开工仍要核对当前远端；每次派发固定实际存在并可由目标机取得的完整 SHA。后续票从已验收的集成提交接力，先向正式远端推送获准分支，再由执行机核对精确 SHA；不能把补丁或未提交目录当共享基线。

原目录是脏工作树，已有卖货、求购型号、SCRM 原会话等工作尚未提交。允许在本机只读审阅相关 diff、测试及其 `.scratch/seller-intake-connection/`、`.scratch/purchase-model-options/` 记录，识别能够在本票复用的成果；禁止 reset/clean/switch、覆盖、批量 stage/push 或把整个脏目录复制给 Worker。已有改动的所有权/状态若不明先隔离记录；确属本次已授权功能且审查通过的补丁，可在隔离工作树有选择地纳入本票后验证、提交再供 Worker 使用。任何无关工作保留在原处；必要的范围疑问交回 Sol，不能让用户重新授权已经明确的部分。

历史 `run_9ef51bb9e608` 属于已结束的“企微群内发送首期01–08”，保留其成果和历史。本次是新的全量接通目标，使用新的 Run；不重派历史批次。

## 创建真实 Run 与持续推进合同

1. 首先运行 `orca status --environment local --json`，确认自己的真实 `caller.orcaSessionId`，再 `run-current`。你是新 Orca 会话，不能冒用另一终端的 `--from`。新建并记录目标为“工作台功能全量接通01–24”的 Run；除非发现本会话已为此目标成功建 Run，后续都复用它。
2. 先完成文档发布、选择性基线准备和执行机预检，随后启动01＋23。首次反馈必须给实际身份/Run及已完成的准备或派发证据，不能仅复述计划就结束整个目标。
3. 每次 worker_done、question、返工完成、验收、集成或恢复时，处理整批回执，再重新计算完整01–24任务图的可执行集合和文件锁，立即派发下一张/下一组可执行整票。01＋23结束不代表程序完成。当前无用户待答事项且有可安全执行的票时，不能停在“请用户命令下一批”。
4. Orca 的 worker_done 会结算 Task，却不等于 Sol 验收；有问题的 succeeded 也可能让 Orca 依赖表就绪。必须由 Sol 先核对实际提交、范围、代码审查、必要测试和适用浏览器，再集成、复验、解锁派发。本轮CI按上述用户决定豁免，不等待Actions或计费；不能让依赖仅凭 Worker 自报成功自动开工。
5. Worker 启动后按 Orca 指引结束当次回合以便被回执唤醒；这只是在等待，不是放弃整个程序。Orca 的唤醒到来后自动继续同一个 Run。不要创建轮询或 watch 脚本消费 `check` 信箱；静默/超时/unverifiable 不等于退出，按原 Dispatch 与恢复提示处理，不盲目重派。
6. 发生例行代码问题、测试失败、机械冲突、Worker 范围需调整时由 Sol 决策并交原 Worker 返工；用户不需重复给批次命令。需要改变已批准业务语义或新增外部权限时才升级该决策，其余票继续。
7. 任一外部依赖缺失，记录该票缺项/所需最小证据及其受阻依赖；继续其它不受影响的票。不能用“明确显示未就绪”或替身通过关闭要求实际成功的验收项；图片、飞书、平台和正式原生能力不得临时降为选配。
8. 仅在01–24全部整票验收、集成、24同版回归与代码审查通过后报告本次开发目标完成并交付总 PR。若仅剩真实外部阻塞且已无可推进工作，报告准确的已完成/待验收/阻塞和后续唤醒入口，不能标记全量通过。25独立保留为待授权，不能据此把01–24宣称已在受管实例全开。

持续监管依赖协调机 Orca 与执行机在线、Agent 身份/额度有效；在运行时断开、身份/配额失效时保留恢复点，诚实报告具体限制，不承诺机器关闭后仍执行。

## 执行机与预检

以下是刚查得的参考值，派单前仍从 `orca host list --json` 和对应 `project setups` 核实。选 `kind=environment`，不要选同名 SSH 条目。Run 永远在本机，用 `--environment local`；`--on` 只选择执行机。

| 角色 | 环境 | repoId | 当前登记检出 |
| --- | --- | --- | --- |
| Sol/唯一集成者 | local | 3ac52e1a-877b-439b-81fb-251ba8a9c680 | C:/Users/admin/Desktop/AI项目/自动化群运营系统 |
| laptop32 | 125b28b5-44c1-402d-a8b1-90fc79ae363a | 50442dbd-a55f-4999-978b-ed3bb769c1a2 | C:/Users/admin/OrcaWorkspaces/automated-group-operations |
| asus16 | 0f09929b-c61d-46a6-aaac-4068bf64518a | e085d02f-93c7-4f19-9a1f-d49b1c727ac7 | C:/Users/Administrator/OrcaWorkspaces/automated-group-operations |

需核实 setupState=ready、kind=git、hostId=local，以及实际 Worker 身份的 Codex 登录、依赖、Git私库读取与获准交付所需写权限。已装Agent/目录存在/浏览器登录不算验证。不能复制凭据或为测试而向main推送。先验证目标机已解析精确基线，再让 `worker-start` 创建隔离工作树，不自己拼造Worker工作区。初始环境可参考已存在的离线试点记录，但必须验证当前状态。

每台机器默认只保留一个活跃 Worker。Agent沿用已安装Codex和既有默认模型；尚未启用的路由组不传 `--model`/`--effort`。所有新工作树 `--setup skip`，不触发工作台初始化。Worker自用隔离数据/端口和合成记录，绝不接触真实凭据、正式货盘或在用SCRM。

## 批次和任务图（01–24整个程序）

下列依赖与票名必须以正式工单/父规格同步核对。锁等待是调度等待，不能伪造业务Blocked by。04/05等已有本地成果先审查复用。

| 票 | 文件名 | 业务前置 | 执行位置 |
| --- | --- | --- | --- |
| 01 | runtime-readiness | 无 | laptop32，首批 |
| 02 | pause-resume | 无 | asus16 |
| 03 | effective-reply-text | 无 | asus16 |
| 04 | demand-lifecycle | 无 | laptop32 |
| 05 | seller-intake | 无 | laptop32 |
| 06 | image-recognition | 04,05 | laptop32 |
| 07 | platform-queries | 无 | laptop32 |
| 08 | group-product-evidence | 07 | laptop32 |
| 09 | membership-sync | 07 | laptop32 |
| 10 | sold-reconciliation | 05,08 | laptop32 |
| 11 | buyer-access | 07 | laptop32 |
| 12 | manual-group-notice | 无 | asus16 |
| 13 | manual-targeted-message | 07,12 | asus16 |
| 14 | first-lookup-quote | 01,03,04,08 | asus16 |
| 15 | matched-native-reply | 13,14 | asus16 |
| 16 | followup-auto-pause | 01,02,04,08,12 | laptop32 |
| 17 | cross-day-suggestions | 04,08 | laptop32 |
| 18 | same-day-arrivals | 15 | asus16 |
| 19 | new-seller-reminder | 03,05,08,14 | asus16 |
| 20 | patrol-counts | 无 | asus16 |
| 21 | native-correction | 15,20 | asus16 |
| 22 | issue-notifications | 无 | asus16 |
| 23 | scrm-inbox-recovery | 无 | asus16，首批 |
| 24 | full-regression-release | 01–23 | laptop32唯一整票Owner及可写Worker；asus16独立只读浏览器/SCRM证据协助；Sol最终验收 |
| 25 | managed-live-acceptance | 24及独立授权 | 本机Sol，本次不执行 |

建议轮次：首批01＋23 → 基础02/03/04/05/07/20/22 → 证据与运输06/08/09/10/11/12/13 → 规则14/15/16/17/18/19/21 → 24。按真实依赖和整票文件锁动态推进，不以硬等整轮阻止已就绪工作，也不为维持表面并发而拆碎整票。

## 首批边界及整票写锁

01允许改工作台/中台运行、启动、状态与其测试，不能改SCRM组件，也不能修改交接事件结构、来源身份、recovery标记和原时间语义。

23独占 `integrations/scrm106/**`、SCRM对应测试及 `tests/test_wecom_workbench_ingress.py` 等交接专项测试，不改01的workbench/backend/runner/UI文件。验收仍必须贯穿SCRM UI/合成回调→原文及待同步持久化→既有bridge→工作台持久入站→页面读回，并证明断连恢复零外发；代码不需要每层都改。先在固定基线核对既有 `scrm.handoff.probe`、稳定outbox、`delivery_mode=recovery`、持久入站和恢复禁外发契约。若中台有真实缺口，原Worker交回Sol扩范围决策，等01验收集成释放锁后从新SHA继续补齐同一整票。

后续每票开工前，一次列齐UI/API/bridge/执行/测试的具体允许文件清单并取得全部写锁。共享文件争用时整票等待上一票验收、集成和释放，再从新集成SHA开工；不能以不同函数/不同页区域声称同一文件无冲突。典型热点是 `business.py`、`contracts.py`、`server.py`、`config.py`、`workbench_api/remote/bridge/runtime.py`、`web/workbench/app.js`、`admin.js`、`wecom_group_rules/replies/outbound.py`、识别/求购与SCRM主入口。新增文件范围交Sol批准；不先拆“前端半票/后端半票”。

锁必须一次申请整票集合，不能持有部分锁再等待其他文件造成互等。Worker自报完成仍保留锁，Sol验收、集成和回归成功才释放；撤销或转派时先确认原Worker停止写入并隔离旧提交，不能把旧SHA的迟到回执自动集成。执行状态至少区分未开始、执行中、待Sol验收、待集成、已验收集成及外部阻塞；只有已验收集成才满足业务下游。空队列不等于全部完成。

## 独立验收、集成与总PR

每张票在自己的分支/工作树完成，包括正常用户入口到执行/持久结果/页面读回及行为测试；按 tdd 技能和现有测试结构实现。Worker派单自足，含完整基线SHA、已验收依赖、全票范围、授权、验收命令、交付物、停止条件和Placement；相关文档先进入远端可读的提交或附入协调机读取的spec-file，不能引用执行机访问不到的原目录。

Sol或Sol指定的唯一Merger串行写集成分支，维护一个总PR；Worker推送本票分支和提交SHA，报告补丁/测试/阻塞，不再各自开PR。每票交付前合入最新已验收集成tip并重验；并行票发生共享文件/业务冲突返原Worker，不让Merger代补功能或尾工。Merger只审查、集成、复验和处理明确机械冲突。

独立接受需核对真实远端SHA及祖先关系、完整diff与范围、版本和行为证据、成功及失败/缺依赖反例、持久化/幂等/时间语义。本轮01–24的CI经用户明确豁免，未执行/未通过不阻塞，也不计成功。Worker_done不是票关闭，不明结果不当成功。适当复验，不重复无意义全量测试。每次集成生成可追溯提交、推送获准开发分支后才释放下游。首个实际功能集成后开唯一draft总PR，并持续更新真实范围/差异/测试/阻塞。最终24在固定同一集成SHA验证T01–T19和隔离升级/回退，浏览器验证与SCRM验证对同一版本；最后用 code-review 审整条集成分支并交一个Worker修复所有有效问题，再相应复验。没有未闭环项才把总PR标为ready，始终不自行合并main。

24由laptop32唯一整票Owner写入代码/公共测试，asus16只提供独立只读验证结果，合成测试数据各自隔离，不争写24工单/状态。最终审查修复若改变交付产品SHA，24的适用T01–T19、浏览器和升级/回退证据须重新核验最终版本；不能沿用修复前SHA的结果关闭总程序。

本地Markdown工单保留triage角色，另用执行阶段/验收字段记录认领、返工、通过和阻塞，并逐项填写真实证据。不能仅把验收复选框全勾作为关闭。清理仅限自己新建且已交付、无活跃Worker的工作树，遵循Orca安全回收与Windows绝对路径核验；保留唯一协调/集成工作区、证据、原有工作区和受管实例。

## 业务语义与真实依赖的硬边界

- 工作台管业务配置、时间/范围/账号与决策；SCRM管登录/绑定/回调、原会话和人工图文、正式运输与回执。同仓独立组件、独立发布回退。
- 人工获准消息不受自动规则关闭/自动营业窗口限制；自动动作仍分别校验暂停、范围、窗口、生效起点和动作键。恢复/历史同步不补发，不明、中断占位、已提交动作不自动重试。
- 全局与分群模板有明确覆盖关系，预览与实际共用渲染器/版本；matched、empty、unknown分别处理。正文只渲染已核验值，保留示例说明。
- 平台07/08/09/10/11需真实身份、商品、短链、订单、历史及成员证据契约；协议类型和替身不是正式服务存在的证据。09同票完成可信成员变更来源、来源时间/去重、权限隔离、写入与核对；普通消息/UI不可伪造成会员业务事件。10也必须执行与核对闭环。
- 原生“引用＋@同一条消息”尚无已核实组合契约；独立引用和独立@的成功不能证明组合。本轮读取的提供方本地文档仅把11068列为图文Callback，不能据旧test_quote样本假设认定主动原生引用；11069主动@请求有文档，但发送响应仍缺。14/15/18/21按对应执行版本分别核实，禁止降级普通文字、分两条或模糊收件人。详见[正式依赖台账](external-dependencies.md)，开发替身与真实能力缺项分别记录。
- 16普通跟进复用12的文字运输及自己的自动门禁，不依赖13或15；19只有引用、不@，不依赖组合15。
- 巡检独立于发送和业务商户权限；仅提醒要原生组合，21固定正文为“老板，这条商品帖不满足我们的要求，请重新发送。”，原作者不需要先成为业务商户。
- 图片、正式平台适配器与飞书通知都在范围；缺真实提供方不得虚称全量就绪。可以在同契约隔离测试推进实现，但成功路径真实证据缺失必须留下准确阻塞。
- 不扩到定时排序触达、权限重构、新群、个微或旧SCRM自动运营。受管端口历史记录为19483/19484、SCRM18082、callback18079，仅作保护参考，不能靠记忆修改或启动。

## 第一次可观察回报

尽快在本工作树 `program-status.md` 写下真实协调会话、Run、集成分支、baseline准备结果、首批派发/预检及下一步，并给出简短进展。保持自动推进合同，不能把这份完整程序交接降成“先做01＋23，等用户再说”。
