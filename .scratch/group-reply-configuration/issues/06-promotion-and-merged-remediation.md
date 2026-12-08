# 06：夹带引流独立配置并合并同帖多违规

Status: ready-for-agent
Execution status: accepted-offline
Type: task
Blocked by: 03（共享配置和两段提醒接缝验收通过）
确认承担：asus16；按用户最新两机分配从05准确完整CI已签收的PR head接棒，与07／08串行持有巡检及配置／UI／协议整单写锁。自足派单见 [06派单](../dispatches/06-promotion-and-merged-remediation.md)。
规模／难度：中／中高。

**What to build:** S04 商品帖夹带引流与 S03 缺链接有各自两段正文和开关。同一商品帖同时命中多个明确问题时，后台留全部判据，按各类启用段合并为一组提醒，同人只艾特一次且违规次数只加一次。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 通用渲染与四组合可用，巡检判定／台账／配置接入写锁无冲突。复用既有引流识别、合规链接判据、原消息提醒身份和台账；将单 reason 提前返回扩为多命中，不重建计数体系。
- 04 的变量接缝不是硬依赖；合并始终调用通用渲染器，最终组合由 14 验证。

## 允许范围及停止条件

允许 S04 配置与消费者、多违规证据结构、两段合并、计数和 UI 读回。范围仅为已确认类型；不能把未知链接或字段不全直接作确定违规，不能重放 M01／M02。

## Acceptance criteria

- [x] S04 引用／艾特正文、开关及作用范围与 S03 分开保存、预览和实际消费；改一类不改另一类。
- [x] 同帖缺链接及夹带引流时保留两类明确判据；不因先命中引流跳过其余检查。
- [x] 各段按稳定顺序合并该类已开启正文，引用只一次、同人原生艾特一次，关闭段不额外提交。
- [x] 同一原消息仍只登记一次有效违规计数；刷新、重复入站、补艾特均不再计；新原消息另计。
- [x] 全关仍记录后台；多类中任一已开启正文运行校验失败整组不发，原因可读；渲染始终调用共享接缝。
- [x] 提醒状态不改变商品收录及待核判据；不会将明确违规帖送入正常货源／推荐流程。
- [x] P-PATROL、P-SEND、P-CONFIG 及计数／巡检 UI 回归通过，展示各类证据、组合正文及两段结果。

## 交付与验收边界

覆盖 S04，T01、T04、T06、T07、T09、T11、T14、T17。交付完整纵向行为、准确 SHA 和回归结果。尚未接入其他违规类型时不能声称所有整改已完成；后续类型复用本合并身份，不各自再发送一轮。

## Comments

- 2026-12-08：拆分已批准，正式发布；未启动。机器占用仍为上一轮快照，后续按实际预检和已验收 PR 准确 head 接棒。
- 2026-12-09 02:17 +08:00：用户确认本单由asus16接棒，原候选机器说明仅为历史。唯一Sol已独立签收05功能及最小返工，并读取准确完整 `b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce` 总分支push48122956906四片完整日志：Ubuntu／Windows workbench各949 passed、core各1356 passed／1 skipped，0 failed／cancelled；准确四根和矩阵保持，core skip为未设AUTOLOOP_TEST_REPO真实队列条件，不作已执行。PR open／未merged／main冲突且准确head无pull_request run，不跟随main或代算旧merge ref。本单只补S03／S04已确认命中，保留05库存声明门禁及旧协议／unknown边界。
- asus16自身纯后台预检已核实 `ZZ-20241028SWYS/administrator`、登记目录干净／引用不变、完整b4fbeba无交互可取、独立分支dry-run push、Python3.12.13／固定依赖／pip check、Node24.22.3及默认Codex实际只读调用通过；未拷贝凭据、改模型或用户配置。05整单写锁已释放，仅授予待启动本单；13个独立测试文件及两个完整测试目录已核实存在。此刻尚无本单Task／Dispatch、未派发，实际开工以随后Orca回执为准；原脏目录／未提交协调内容保留，禁止合main、部署、重启、真群外发或历史补发。
- 2026-12-09 02:23 +08:00：两轴只读派单审查通过后，本单已在指定asus16实际开工。本机Run `run_d892ced028a8`，执行机实际Run `run_e9a05746c0a5`，Task `task_1903b6814367`／Dispatch `ctx_baef831e8733`；派发request `4d3df85a-8fea-43ce-9cc0-aac6bada40a3`、mutation／prompt request `6c2e5db9-f268-4e66-a867-ba31d641c462`。回执ready、turnStart observed，包含input_accepted／turn_started；随后asus16 worker-show读回同一Task／Dispatch为ready、live、working，并报告自身执行机、准确基线及干净状态已核对。
- Orca独立顶层工作树为 `C:/Users/Administrator/orca/workspaces/automated-group-operations/group-reply-06-promotion`；worktree-show核实完整HEAD及baseRef均为 `b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce`，机器repoId及项目登记一致。setup requested／effective均skip，默认codex、model／effort requested／effective均null，不改provider或用户配置。06现在独占整单共享写锁，07–14未启动；开工回执不等于交付或Sol签收，后续仅按原Dispatch及Orca唤醒推进。未推动新Git head或触碰真实业务边界。
- 2026-12-09 02:51 +08:00：原Task／Dispatch已报告交付完整 `752b4671bb1fe569a3b19c8405a810be4364f810`；Sol自行核对独立远端分支、无引用写入的完整SHA获取、直接父b4fbeba及14文件+423/-67均符合允许范围。Worker自报三组129／316／324 passed仅作交付记录，不当Sol结果。两轴只读审查无可证实P1/P2；准确隔离验收树由Orca创建、setup skip，Python3.12.13／本机Node24.15.0正在完整执行原三组，另做native跨场景16组合及真实Local→SCRM边界独立探针，尚未签收。首次临时验收脚本因PowerShell读取无BOM的中文路径失败，未进入pytest；已改以准确隔离CWD解析后启动，不改仓库或用户配置。源交付push48133523425仍in_progress，不代算未来集成CI；06写锁保持，07未授权实现。
- 2026-12-09：Sol在准确完整752b的Orca隔离树独立完成原派单全部三组：配置／UI组129 passed（110.72s）、巡检／SCRM协议组316 passed（906.92s）、两个scratch完整目录组324 passed（382.28s），各0 failed／0 skipped／0 cancelled；双JS语法、完整b4fbeba→752b差量检查及最终准确HEAD／干净状态均通过。另22项禁网独立探针通过（67.23s），覆盖native跨S03／S04全部16种开关组合、入站后热保存旧快照不变、一次原帖目标／计数，以及真实Local→真实SCRM的仅引用／仅艾特／全关／运行缺值／合并2001字／关闭段缺值，核实实际离线原生命令与SQLite，不与完整组重复累计。
- 两轴只读审查及Sol独立行为探针未发现确证P1/P2，本单功能离线签收为accepted-offline；07／08／13及真实接收可见性不在此签收内。Sol另读准确752b源分支push [48133523425](https://github.com/reterwang/12081208/actions/runs/48133523425)四片完整ZIP：Ubuntu／Windows workbench各955 passed、core各1368 passed／1 skipped，0 failed／cancelled，准确SHA及完整四根／矩阵保持。core skip按源码及环境归因为未设AUTOLOOP_TEST_REPO，-q只给汇总；源CI不能代算新集成head。唯一Sol将保全协调文件、保留Worker历史接回PR #13，再核新准确完整CI及asus16自身可取性，门槛通过前06整单写锁不释放、08不派发。07因真实语境／确无引用方法缺项开工前暂挂，14依赖不放宽；未合main、部署、重启、真实外发或历史补发。
- 2026-12-09：Terra 在 `asus16`（`ZZ-20241028SWYS\Administrator`）按基线 `b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce` 执行；Worker Run `run_e9a05746c0a5`，Task `task_1903b6814367`，Dispatch `ctx_baef831e8733`。交付分支 `codex/group-reply-06-promotion`，准确交付 SHA 与远端核对见同一 Dispatch 的完成回执；Sol 独立审阅、PR #13 集成和准确 head CI 待验。
- 使用固定 Python 3.12.13、Node 24.22.3 按派单原样运行配置／工作台组 129 passed，巡检／SCRM 协议组 316 passed，两 scratch 测试目录组 324 passed（各组均 0 failed、0 skipped、0 cancelled）；`admin.js`、`app.js` 的 `node --check` 和 `git diff --check` 通过。合成资料贯通工作台配置 API、原生入站、Local 装配、真实 SCRM 执行器、SQLite、state／详情及 Node UI，原生命令替身禁网；普通原生分段账本独立回归。未操作运行实例、真实数据或真群，未验证接收端可见，不含 07／08／13 或部署。
- 2026-12-09 03:19 +08:00：原7项协调修改已精确保全为25d0f7bc35ac835a54facbd7813712b672a397c8，再保留Worker原历史接回唯一PR #13，准确完整集成head为 `29e83dfd7067dbc7bed9b880a382c7db2544ee27`，tree为4af7a6557d11945836b3207d57de77c85798ff6c。仅06 Comments冲突且双方原文完整，其余6个保全文档不变；相对752b仅7协调Markdown差量，其余源码／测试／适配器／CI模式及blob一致，额外只读一致性审查通过。非force推送后远端／PR head／本机一致，PR正文原文保留且增量GET核对通过，PR仍open／未merged／dirty，main8f33868未混入。
- 新准确总分支push [48140115703](https://github.com/reterwang/12081208/actions/runs/48140115703)首次run queued、四job in_progress，未签收CI。原链[只读跟进](../dispatches/06-integrated-ci-verification.md)实际开工：Task `task_ad7f982f9308`／Dispatch `ctx_986a2c85d08c`、followUpOf ctx_baef831e8733，request46737ae9-f019-4899-bc53-a8ad625d080c／mutation7604ef03-2fb9-4fa1-976d-1a803c4c9136；ready／turnStart observed，asus16自身worker-show复核live／working，实际Worker Run仍run_e9a05746c0a5、本机Run仍run_d892ced028a8。原树复用、setup不适用、默认Codex和model／effort null，无恢复或重复派发。06锁保持，08不提前派；当前仅本机状态记录不再推动head，等Orca唤醒后Sol独立读回准确四片及可取性门槛。
- 2026-12-09 03:43 +08:00：上述只读Task／Dispatch已succeeded；Sol另自行核实远端总分支／PR API head仍为准确完整29e83df，独立读取push48140115703 attempt1的run、四job及完整ZIP，completed/success。Ubuntu workbench `955/0/0/0`（job147739117693）、Ubuntu core `1368/0/1/0`（job147739116970）、Windows workbench `955/0/0/0`（job147739117564）、Windows core `1368/0/1/0`（job147739117223），顺序为passed／failed／skipped／cancelled；四片实际检出完整29e83df、完整四根及原互补-k／矩阵保持。两个core skip按准确源码及工作流环境归因为未设AUTOLOOP_TEST_REPO真实队列条件，不是-q逐条日志理由，不算已执行。准确head的pull_request run数为0，PR open／未merged／dirty／merge_commit_sha=null，实时main完整8f33868，PR API旧base与旧合成对象不代算。
- asus16自身仅取准确完整29e83df成功、父链／tree／七协调文档差量及源码一致性与Sol记录相符；原源HEAD752b／分支／全部本地引用／干净树未变。06本单功能、准确集成完整push CI及实际执行身份可取性现已分别独立签收，释放06整单共享写锁，仅授予待启动asus16工单08。07真实方法缺项及14依赖保持；08派发前须完成自足派单审查和实际开工回执，不将ready或预研当开工。旧失败／返工历史与所有真实业务禁区保留。
