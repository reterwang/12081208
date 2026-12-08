# 08：明确广告／引流单独整改，正常交流不误计违规

Status: ready-for-agent
Execution status: accepted-offline
Type: task
Blocked by: 03（共享配置和提醒接缝验收通过）
确认承担：asus16；按用户最新两机分配和强阻塞继续规则，在06全部接棒门槛通过后从准确PR head接棒。07开工前暂挂，本单无其硬依赖；与其他巡检／配置／UI／协议改动串行整单写锁。自足派单见 [08派单](../dispatches/08-advertisement-reminder.md)。
规模／难度：中／中。

**What to build:** 适用群规明确禁止的独立广告／引流使用 S06 独立两段配置；从旧混合非交易分类中分开议价、正常交易交流和售后求助，后者不触发本期整改、不新增违规计数。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 独立配置与发送接缝可用，取得分类／台账／配置接入写锁；复用既有结构化判断及原文证据校验，不给旧 non_trade 桶换文案就当分流完成。
- 06 若已包含在选定已验收 head 中，复用多命中结构；尚未包含时使用约定公共接缝，14 验证组合，不额外增加业务硬依赖。

## 允许范围及停止条件

允许明确广告／引流识别、正常交流排除、S06 独立配置、两段消费、后台判据和次数展示。不能把所有非商品消息定义为违规，也不新增正常聊天回复或自动售后／议价能力。

## Acceptance criteria

- [x] 明确独立广告／引流有适用群规与原文判据，进入 S06，引用该消息、按配置艾特发言商户。
- [x] 议价、正常交易交流、售后求助不进入本期整改，不新增有效违规计数；原有后台处理与人工入口不撤销。
- [x] 证据不足仅待核；商品介绍或正常商品链接不被误识别为独立引流。
- [x] 独立两段正文、四组合、全局／单群来源、预览和实际消费者一致；新增场景不自动开启。
- [x] 计数仍按原消息身份一次，关闭消息不停止台账；配置变更和重启不补发旧记录。
- [x] P-PATROL、P-SEND、P-CONFIG 及相关 UI 回归通过；更新旧混合 non_trade 断言，不保留正常交流误报来迁就旧测试。

## 交付与验收边界

覆盖 S06，T01、T04、T07、T08、T11、T14、T17。交付对照样本、完整读回、准确 SHA 与结果；这里只增加已确认类型，不自动恢复闲聊整改、处罚或欢迎场景。

## Comments

- 2026-12-08：拆分已批准，正式发布；未启动。机器占用仍为上一轮快照，后续按实际预检和已验收 PR 准确 head 接棒。
- 2026-12-09 03:43 +08:00：06功能、准确集成完整push CI及asus16自身可取性已由唯一Sol分别独立签收，释放06整单锁，仅授予待启动本单。唯一准确基线 `29e83dfd7067dbc7bed9b880a382c7db2544ee27`；Sol读取push48140115703四片完整日志，Ubuntu／Windows workbench各955 passed，core各1368 passed／1 skipped，0 failed／cancelled，准确SHA／四根／原矩阵保持。core skip按源码及环境归因为未配置AUTOLOOP_TEST_REPO，-q仅汇总，不算已执行。PR仍open／未merged／main冲突且无准确head的pull_request run，不跟随main或代算旧对象。
- 本单方法由Sol固定：明确独立广告场景／reason为independent_advertisement，正常交流为normal_communication；旧non_trade对新事件保守legacy_non_trade_unresolved待核，不把旧桶直接升级S06。只复用获授权交易群既有禁止无关广告规则、原文证据及原路由／身份，不新建规则库；新S06双段默认关闭，沿用既有端点／purpose和配置字段，native与真实Local→SCRM分别接通。正常交流重新进入识别后，逐意图将clarify／customer_service转既有人工事项，避免新增普通外发且不丢混批独立求购；保留原后台／人工入口及非巡检普通客服路径。07裸1／引用／认领和05／06安全边界不改。
- 已核实22个独立测试文件及2个完整目录存在；本派单及允许旧断言调整须经只读审查，随后才交Orca实际派发。本刻Execution仍not-started，无Task／Dispatch，不因派单文件存在声称已开工；控制树未提交协调内容及原Desktop脏目录保持，不合main、部署、重启、真实外发或历史补发。
- 2026-12-09 03:49 +08:00：两轴只读派单审查未见范围／接线／防外发阻断；一处时间值表述已由Sol查准确源码纠正：生产echo为3秒等待／100ms轮询，50ms／1ms只是两项既有测试覆盖值，均不得修改。不是代码或期限变更，旧历史事实不追改。允许路径、自足材料、分类／S06默认关闭、旧请求与逐段保护、普通回复转人工及22测试文件／2目录均已核实，待Orca实际派发回执后记Task／Dispatch及开工状态。
- 2026-12-09 03:50 +08:00：已由唯一Sol从自己的合法caller实际派发至指定asus16。本机Run `run_d892ced028a8`，执行机实际Run `run_e9a05746c0a5`，Task `task_230ff31847f1`／Dispatch `ctx_391d740f0610`；派发request `b508ad28-8698-419a-b56a-e9efb53e59f1`，mutation／prompt request `71364253-3035-407d-98e1-98a5182058cc`。回执ready、turnStart observed且input_accepted／turn_started；随后asus16自身worker-show确认同一Task／Dispatch ready、live／working，无需重派或草稿恢复。
- Orca独立顶层树为 `C:/Users/Administrator/orca/workspaces/automated-group-operations/group-reply-08-advertisement`，worktree-show核实HEAD／baseRef均为完整29e83df、repoId及项目登记一致；初始分支refs/heads/group-reply-08-advertisement，交付按派单改名为独立codex/group-reply-08-advertisement。setup requested／effective均skip，默认codex且model／effort requested／effective均null，无provider或用户配置修改。08现独占巡检／配置／UI／协议整单写锁，开工不等于交付或签收；07保持blocked-before-start，10及后续未启动。当前只记录协调状态及同一PR正文，不推动新Git head，不同步本机未提交源码或触碰原Desktop脏目录与真实业务禁区。
- 2026-12-09 03:59 +08:00：Worker写入前自身预检通过；首次无名单入站方法问题 `msg_4e78fc2c1b71` 已由Sol独立查代码及只读复核后按[三类最小决定](../dispatches/08-unrostered-intake-decision.md)答复。只提前执行原已stage的queued检查或复用当前适用的同一持久记录，无名单仅暴露精确normal_communication、legacy_non_trade_unresolved及independent_advertisement三类，防止首次普通回复漏守门与广告因None误入货源；其他旧类别及07不变。不另建／重复检查，不重领executing／unknown；记录／事项／队列／审计时点提前不称纯读取。S06必须保留当前名单、冻结名单版本及原作者商户复核，无名单两段全开仍零提交，无generic fallback。首轮真实run／混批／复读纠正／重启／旧类别对照及最终完整三组已补入要求。
- 原问题answered、duplicate=false，reply `msg_35a9d8dd61a6`，request `1c640a5b-c64d-45d6-9c3d-7e619f4cef89`、mutation request `673160a0-0734-4291-aa71-4becab130d4f`。自身合法caller及Run发送前再次实时核实不变，原Task／Dispatch、完整29e83df基线及整单锁保持；未新派或换模型。本次仅解除该方法等待、授权原任务继续，不证明实现／测试已通过，07真实证据阻塞和14依赖不放宽。
- 2026-12-09 04:35 +08:00：原Task／Dispatch报告完整交付 `082280baa061fc1f7a0ea811de23423d122e3aeb`，Sol独立核远端可取、唯一直接父29e83df、tree b624fcb77afb0112e9613bb2178b1a5bbd2dc350及20文件+612/-118允许范围一致。本机准确Orca隔离树完整验收进行中，首组248 passed（128.89s），其他原完整组未结束，尚未签收。另20项禁网独立探针通过（30.20s），验证S06与S03／S04开关隔离、冻结、版本0／配置异常无回退、原作者重入／变员工后停止艾特；首次TEMP探针形状和结果名误写产生18 failed／2 passed，修正探针后20 passed，生产未改、不追改首轮事实、不重复累计。两轴只读无确证P1/P2；echo测试仅扩S06参数及断言，无期限或旧安全断言变化。源push48153709869仍进行中，不代算本机完整通过或未来集成CI；08锁保持，10未开工。
- 2026-12-09 05:00 +08:00：Sol在准确082280b的Orca隔离树、Python3.12.13／本机Node24.15.0完成原派单全部三组：248 passed（128.89s）、428 passed（1020.12s）、479 passed（675.33s），各0 failed／0 skipped／0 cancelled。原进程正常exit0且有完整收尾标记，双JS、29e83df→082差量及最终准确HEAD／干净状态均通过；没有重复启动第三组或以Worker自报代算。20项禁网探针、两轴无确证P1/P2及初轮TEMP探针错误原样保留，交叉范围不累计。
- 准确082源push [48153709869](https://github.com/reterwang/12081208/actions/runs/48153709869)已由Sol独立读回run／四job及完整ZIP：completed/success，Ubuntu workbench `967/0/0/0`（147787303124）、Ubuntu core `1395/0/1/0`（147787303051）、Windows workbench `967/0/0/0`（147787302557）、Windows core `1395/0/1/0`（147787303069），计数为passed／failed／skipped／cancelled。每片准确082、完整四根和原矩阵／互补-k保持；core skip按准确源码及环境归因为未配置AUTOLOOP_TEST_REPO真实队列条件，-q只给汇总，不冒充逐条理由或已执行。此源证据不代算待产生的集成head CI。
- 本单S06分类、原检查提前执行与三类暴露、零新增普通回复、独立配置冻结、native及实际Local→SCRM→SQLite→UI纵向按离线范围签收为accepted-offline，不等于真实收件可见。唯一Sol将精确保全当前七项协调Markdown并保留原082提交历史接回唯一PR #13；双方Comments必须完整保留，其余生产／测试／适配器／CI须与已验082模式和blob完全一致。08整单写锁继续保持到新准确集成完整CI及asus16自身对象可取性分别独立签收；10未开工，07及14依赖、原Desktop脏目录与所有真实业务禁区不变。

- 2026-12-09：Worker 在 asus16（`ZZ-20241028SWYS\Administrator`）的独立工作树实施，Run `run_e9a05746c0a5`、Task `task_230ff31847f1`、Dispatch `ctx_391d740f0610`。干净基线 `29e83dfd7067dbc7bed9b880a382c7db2544ee27`，双父与 tree 与派单一致；原 `origin` 不变，正式仓库 `reterwang/12081208` 的后台读取与独立目标分支 dry-run push 通过。无名单旧巡检按 Sol 在本 Run 的裁定提前执行同一入站已登记检查，只向业务暴露三个本单精确判定；再次确认无名单 S06 无外发资格。
- S06 普通 native 贯通 `WeComGroupOutbound` 的逐段 SQLite 账本；Local 贯通配置 API、合成原生回调、实际本地装配与 `WeComTestPostingCorrectionExecutor`、SCRM SQLite、state／详情及 Node UI，仅底层原生命令以禁网替身执行。覆盖四种配置组合、非法来源、入站冻结、缺值互斥、未知引用停止艾特和精确回传；保持提交、本机回传和收件可见的区分。启用普通发送和回复规划的首轮回归覆盖有名单／无名单、正常交流和旧桶新事件、逐意图转人工、纠正及重启、混批独立求购和独立广告不进入货源；没有 waiting 澄清或假成功审计。
- 最终验收使用固定 Python 3.12.13、Node 24.22.3，`pip check` 通过；Node PATH 只向测试进程临时前置。以下命令中的 `python`、`node` 均由固定工具绝对路径调用：

```text
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_workbench_wecom_group_replies.py tests/test_configured_patrol_outbound.py tests/test_workbench_posting_counts_ui.py tests/test_workbench_remote.py --tb=short -ra
python -m pytest -q tests/test_group_posting_compliance.py tests/test_trade_group_patrol.py tests/test_posting_publication.py tests/test_wecom_workbench_ingress.py tests/test_wecom_patrol_native_contract.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_purchase_quote_mention.py tests/test_trade_business.py --tb=short -ra
python -m pytest -q tests/test_group_message_supplies.py tests/test_workbench_group_product_evidence.py tests/test_workbench_group_product_posts.py tests/test_workbench_group_csv_inventory.py tests/test_workbench_wecom_new_seller.py .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

- 最终结果按命令顺序为 248 passed（50.79 秒）、428 passed（410.12 秒）、479 passed（258.18 秒）；三组均 0 failed、0 skipped、0 cancelled。两个 Node 语法检查和 `git diff --check` 通过。
- Worker 交付目标仅为 `codex/group-reply-08-advertisement`，完整提交 SHA 随 `worker_done` 回报；未合并、未部署、未启动受管工作台／SCRM、未触及真实数据／群／凭据或历史补发。独立验收、唯一 PR #13 的集成和准确 head CI、真实收件验证均不由本单离线结果代替。
- 2026-12-09 05:05 +08:00：七协调Markdown保全为完整cd0c9b5后保留原082历史接回唯一PR，准确集成head `ff68ba4d3e05fe1e922dbe31b9df85ef25c16df2`、直接父cd0c及082、tree49a39c5。双方Comments原文完整保留，相对082仅原七协调Markdown，其余全部mode／blob一致，Sol及额外只读复核分别通过，未混main。非force推送后本机／远端总分支／PR head／PR API一致，PR摘要GET逐字核原文及增量完整；PR open／未merged／dirty，main仍完整8f33868。准确总分支push48160881648已实际in_progress、四job均in_progress，不代算源成功；[原链只读CI及可取性跟进](../dispatches/08-integrated-ci-verification.md)准备发送，新Task／Dispatch待实际回执，08锁不释放、不开始10。当前状态记录只留未提交、不推动在验head；07／14及真实业务边界保持。
- 2026-12-09 05:07 +08:00：上述原链只读跟进已实际Task `task_49b034c66d53`／Dispatch `ctx_9d513aea4f6c`，followUpOf ctx_391d740f0610，本机Run run_d892ced028a8及Worker实际Run run_e9a05746c0a5不变。发送request299ea771-32be-4c7c-b65c-a3875ca630e7、mutation ed4c3d0c-9631-4432-ab91-4f48c09e85f8；ready／turnStart observed及input_accepted／turn_started，asus16自身worker-show确认ready／live／working。复用原树、setup不适用、默认codex和model／effort null，无需重派／草稿恢复；只读指定ff68ba4对象及准确CI，待Sol按Orca唤醒独立核后释放锁，10未开工。合法sender发送前已重核，不借Desktop或其他终端；状态记录留本机未提交、不推动在验head，全部禁止边界保持。
- 2026-12-09 05:24 +08:00：原只读Task／Dispatch已succeeded，Sol独立核总分支／PR API完整ff68ba4、准确总分支push48160881648 attempt1的run／四job及完整ZIP，completed/success。Ubuntu workbench `967/0/0/0`（147812741001）、Ubuntu core `1395/0/1/0`（147812741916）、Windows workbench `967/0/0/0`（147812741654）、Windows core `1395/0/1/0`（147812741735），计数为passed／failed／skipped／cancelled，四片准确SHA／完整四根／原矩阵保持。core skip按准确源码及环境归因为未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总，不算已执行。准确head无pull_request run，PR open／未merged／dirty／merge_commit_sha=null，实时main完整8f33868与API旧base分开，冲突不处理、不代算旧对象。
- asus16原origin按完整ff68ba4无交互仅取对象成功，父链／tree／七文档差量及其余mode／blob与Sol一致，原HEAD082／干净树／全部引用不变。本地实际分支group-reply-08-advertisement、codex/为远端交付分支名，修正派单预期而不改原分支。08本单离线、唯一PR集成、准确完整push CI及自身可取性现分别签收，释放整单锁给待启动10；真实收件可见／上线仍未验，07及14依赖不放宽。当前协调记录未提交、不推动已验head，全部真实业务禁区保持。
