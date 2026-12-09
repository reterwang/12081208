# 群回复配置：Orca 分配、前置和验收边界

Status: ready-for-agent
最新授权与确定分配已由用户确认：laptop32 04→05；asus16 06→07→08→10；laptop32 09→11→12→13；本机 14。按整单写锁逐单签收，继续接回 PR #13。准确 head、主控接棒、刷新预检与执行边界见 [持续执行安排](continuation-plan.md)；下列候选分配和发布前状态仅保留历史时点。

当前执行（2026-12-08 22:33 +08:00）：唯一新主控 caller `orca_session_id:6d208fd2-07a4-4023-af74-a78e6241c7e5` 绑定本机 Run `run_d892ced028a8`。laptop32 的04已交付 `374f87abe471bf1adae864f7b39e1514f1e82171` 并由Sol离线签收，Task `task_2945215c173b`、Dispatch `ctx_df422e0f2a6d`；独立测试的既有50ms时序失败如实保留，交付SHA完整四片CI通过，集成后head／CI待重核。共享文件整单写锁仍归04，05–14未开工，asus16未获本批写入任务。旧主控只读，不合main、不部署、不重启、不真实外发或补发；接棒门槛通过后自动接力。

更新日期：2026-12-08；机器及 Orca 事实仍为 15:47–15:55 +08:00 的上一轮只读预检，非本次新现场。
对应：[14 张正式工单](ticket-plan.md)、[正式规格](spec.md)、[实施执行记录](execution-record.md)。

## 1. 当前授权范围与默认规则例外

用户已批准拆分并明确：“先在本机执行1、2、3，验收后提pr，然后后续工单以pr为基线接棒”。因此 01→02→03 在本机干净隔离工作树串行实施，每张单由 Sol 验收后释放下一单，三单完成并验收后提交、推送并创建同一 PR。后续工单按该 PR 已验收、远端实际可取得的准确 head SHA 接棒，不再要求本计划前置必须先合入 main。

这是本计划的明确授权例外，不改写其他项目的共享基线规则，也不自动授权合并、部署、重启、真实群消息或历史补发。最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取。首批现已离线签收，PR 尚未创建、CI 尚未运行；本轮不创建或绑定 Run、不派 Worker 或 04+，不干预其他任务。

Orca 项目身份为 `github:reterwang/automated-group-operations`，正式远端沿用仓库 `origin` 的私有项目登记。Sol 负责需求、公共合同、基线、分流和最终验收；Terra 是按明确边界执行的职责，后续远端候选使用已发现的 `codex` Agent，不在本次变更模型或默认路由。

## 2. 起始基线与复用来源

以下 Git 比对是上一轮已核实事实；本次实施固定选择该准确远端对象为起点，不自动跟随 `origin/main` 移动。

| 对象 | 已核实值 | 说明 |
| --- | --- | --- |
| 原仓库已提交检出 | `08bfc6eb401d4974860505299298caef36576667` | 原工作区另有既有未提交工作，保留；不切换、重置或复制 |
| 本次准确远端起点 | `ecaabd2dd9bb18712d1f2544b09989631227795d` | 上一轮已 `git ls-remote` 并 `git fetch --no-tags origin main` 核对；本机隔离实施从该对象开始 |
| 共同祖先 | `0abb8671d355bef731d2a7fbc6d7c6c9beddefb5` | 原本机和远端分叉，不能当成只差一次快进 |
| 原受管实例来源 | `e2d1b2494f8fdeff1706121b2cb864defbcfc69c` | 来自既有发布核实；本次未部署或重查最新运行状态 |

该远端起点尚不包含本机已提交的顺序引用／艾特 helper、quote echo 增强、结构化货源及认领结束等关键能力。原规格附件对这些能力的“已实现”判断基于原本机检出，并不代表远端执行者已拥有它们。01 专门消除这项差异；不得把既有功能重新派成从零开发。

本机已有能力的复用来源包括以下固定 Git 对象，01 必须逐项筛选实际差量，不整体搬入本地历史或未提交目录：

- `095b1df9603179f192a11f5244bc62ee160deccd`：识别、结构化货源及引用后艾特基础。
- `088e47c76d9dcb1c2807995a85e52045753423b5`：认领后货源生命周期。
- `13ac23a0cf4afbbe11979564eecfed2542d91ba6`：授权测试群巡检及两类商品整改专用装配。
- `e2d1b2494f8fdeff1706121b2cb864defbcfc69c`：引用 echo 核实后再艾特。
- 远端现有 `cf2c23965e95f470480289ac27da1857c053edd9` 的本机工作台／SCRM 样本适配和 `ab8546faa7854d576ab0043be6ef05be4fe853a3` 的完整覆盖分片 CI 同样保留，不能用旧本机分支覆盖。

02 再复用三个功能提交：`232fad0c6fbc3071bdee25d5723c1f803ff738ce`、`0676fd32ffc2551e39a7f4eda9ba283fb5d1ab25`、`54040591369e0581781d218b94c4bda6ba66902e`。上一轮已核实它们均未包含在选定远端起点；本机存在对应引用，后续 Worker 获取能力仍须在实际执行身份下核验。前两提交带 `[skip ci]`，不能继承未经验证的 CI 结论。

01 阶段已提交为 `176914700eb99b2f9c054dc64de00a4fd294887d`，02／03 源码阶段已提交为 `db89305ef056799dbd8cf0bc00d5c628ef8edbaa`，三单已签收为 `accepted-offline`。本机以准确提交／差量接续，不人为增加 main 合并或先建 PR 的前置。同一 PR 的最终完整 head 才是后续远端接棒候选；PR 尚未创建，完整 head、远端 ref 与 CI 以交付回执为准，不在本提交中自引用。04–14 均为 `not-started`，本轮不派 Orca；离线签收没有自动满足远端身份可取或 CI 门槛。

## 3. Orca 上一轮预检快照

以下全部为 2026-12-08 15:47–15:55 +08:00 只读快照，本次发布未运行 Orca 重新核实。版本、身份、占用和可用性均须实际派工前刷新；它们不阻塞本机 01／02／03。

当时 Orca CLI／本机 runtime 版本均为 `1.4.295`，已读取内置 orchestration 及远端放置指引。

| 项目 | laptop32 | asus16 |
| --- | --- | --- |
| 配对类型 | `kind=environment` | `kind=environment` |
| environment ID | `125b28b5-44c1-402d-a8b1-90fc79ae363a` | `0f09929b-c61d-46a6-aaac-4068bf64518a` |
| 本机项目 repoId | `50442dbd-a55f-4999-978b-ed3bb769c1a2` | `e085d02f-93c7-4f19-9a1f-d49b1c727ac7` |
| 项目目录 | 当时登记为独立 Orca 项目检出；派工前重查 | 当时登记为独立 Orca 项目检出；派工前重查 |
| 项目登记 | Git，`hostId=local`，`setupState=ready` | Git，`hostId=local`，`setupState=ready` |
| Agent 发现结果 | codex、claude | codex、claude |
| 当时 active Worker 查询 | 另一项在途工作：`group-onboarding-global-members` | 当次 active 查询为空 |
| 历史可用判断 | 当时被占用，不得据此抢占、复用其工作树或派本批任务 | 当时为候选空闲，不等于登录、Git 和全部依赖已验证 |

同名 SSH 行不是派工目标。机器上的 `hostId=local` 指应答机器本身，不是协调机。后续不得用显示名称替代当次核实的 environment／repo ID。

上一轮发起端 `orca status --environment local --json` 没有 `caller`；`orca orchestration run-current --environment local --json` 返回 `no_active_sender_terminal`，缺少会话自己的 `ORCA_TERMINAL_HANDLE`。这只是历史快照。后续派工须由实际 Orca 管理的 Sol 会话取得自己的身份；不借别的终端句柄、不伪造 `--from`。本机实施无须先修复 Orca 发起身份。

仍待实际开工核实：两机 Codex 登录、各机实际后台身份的私库读取／获准写入能力、接棒准确 head 可获取性、Python／Node／依赖版本和实际目标工作树状态。安装发现、setup ready、旧成功或旧空闲记录均不能代替当次检查。

## 4. 本机首批与后续候选分配

01／02／03 的执行位置已由用户固定为本机；后续为候选分配，不是已派发承诺。每机默认一个 Worker。laptop32 只有在原任务独立确认结束、无未知存活状态且资源已释放后才成为第二条执行线；不得为了本批加速而中断、恢复或接管旧任务。

| 工单 | 承担者／候选 | 排程说明 |
| --- | --- | --- |
| 01 | 本机 Sol | `accepted-offline`；阶段提交 `1769147…` |
| 02 | 本机 Sol | `accepted-offline`；源码阶段提交 `db89305…`；new_seller 消费留 10，Excel 统一消费留 05 |
| 03 | 本机 Sol | `accepted-offline`；同一源码阶段提交 `db89305…`；PR、CI、实际 Worker 身份可取性仍分别待核 |
| 04、05 | 候选 asus16，同一公共配置执行线 | 固定已验收 PR head；变量与首查分单，按 UI／解析模块写锁串行 |
| 06、07、08 | 候选 laptop32 释放后的同一巡检执行线 | 引流、多违规、认领、独立广告共享分类器，连续分单；未释放则排队 |
| 09、11、12 | 候选 asus16 同一货源变化执行线 | 到货、跟进、裁决依次交付；12 起点必须包含 09／11 验收成果 |
| 10 | 候选 laptop32 释放后错峰执行 | 独立业务可准备；配置页及运行装配须取得写锁 |
| 13 | 候选 asus16 公共配置／发送执行线 | 与其他改共享发送合同的任务错峰，不等待无关业务场景 |
| 14 | Sol 本机串行集成验收，可委托隔离回归 | 从包含全部前置的已验收准确 head 审查、集成；未验项和真实前置卡由 Sol 签收 |

若第二执行线长时间不可用，Sol 可在尚未派发前将待排工单改排到空闲获准目标并更新计划；存活不明的已派任务不得自动换机重派。空闲机器也只有在相同项目热点未被其他程序占用时才可写入。

实际并行窗口：03 合同验收、首批 PR 接棒门槛通过后，巡检的独立业务模块与货源变化的独立业务模块可分机推进；公共 UI／API／发送协调／轮询入口保留一个写入所有者。每单允许范围仍包含必要的端到端接入，不把公共接入留给一个无工单的“以后再接”；同文件步骤错峰后，整单完成前仍须验收该接入。

## 5. 写入所有权，不能当作伪依赖

| 共享位置 | 所有权规则 |
| --- | --- |
| 群规则、模板和有效正文解析 | 本机 02→03 定公共接缝；04／05 轮流修改，其余消费者调用接缝 |
| 工作台配置 API／权限与配置页 | 公共配置线唯一写入；其他场景接入错峰，13 的补艾特入口也须取得写锁 |
| SCRM 两步 helper、专用合同与中台回执 | 本机 02→03 后，09 的跨身份扩展、13 续办等按实际接缝锁定；不各自造发送器 |
| 商品巡检判定、计数、多违规和提醒 | 06／07／08 建议同一 Worker 连续执行；可准备独立模块，不并行改同一判定或计数路径 |
| 到货、群普通跟进与变化裁决 | 09／11／12 同一执行线；12 是业务硬依赖，不能用文件锁代替 |
| 本机运行轮询／装配 | 一个集成写入者；每场景交付自己的可验证装配，14 在共享成果中核总装配 |

准确代码位置、历史证据及分支行号沿用实现盘点附件。派单正文须按具体工单补齐实际允许路径和禁止范围、取得锁；本计划的模块所有权不能替代路径清单。

## 6. 接棒及派工前置 G0–G7

| 门槛 | 通过证据 | 未通过时处理 |
| --- | --- | --- |
| G0 拆分及实施范围 | 已批准拆分；已授权本机 01→02→03、验收后同一 PR 及后续按 PR 准确 head 接棒 | 不扩大为合并、部署、真实群外发授权；其他工单保持实际执行状态 |
| G1 受管发起端 | 远端派工时有本会话自己的 Orca caller，可非消费式读回绑定 Run | 不借其他会话，不隐式派工；本机首批不受此门槛阻塞 |
| G2 唯一执行环境 | 远端开工当次 environment、该机 repoId、占用和热点锁均核实 | 旧 ready／空闲不足以派工，不抢占其他线程 |
| G3 准确共享基线 | 本机串行：前单验收且准确阶段差量可读；后续：PR 已验收准确完整 head 包含全部必需前置，实际执行身份能从远端获取并解析到该 SHA | 不要求先合入 main；仅 PR 号、移动 branch、未提交目录或 worker_done 不算通过；PR 更新即重核 |
| G4 实际执行身份与依赖 | Codex 登录、后台 Git 权限、Python 3.12、Node 24、依赖和干净目标可证实 | 先只读核查；实际登录门槛交回交互步骤，不复制凭据 |
| G5 自足派单 | 目标、确认需求、准确 SHA、允许路径、依赖证据、命令、预期、交付和停止条件齐全 | 不引用仅协调机可读的路径或真实数据补前置 |
| G6 隔离与用途 | 独立工作树、数据和临时库，禁用真实外发；Orca 初始化 setup skip | 不操作受管端口、在用 SCRM／回调、真群或正式货盘 |
| G7 下游释放 | Sol 独立核对准确 head 的 diff、测试／日志、必要 CI、前置可达关系和远端可获取性后签收 | 接收回执不等于释放下游；保留未验与 CI 缺口，PR 变动先重核再派新下游 |

本次按用户指定进行 PR 接棒，明确覆盖原默认“先合入 origin/main”门槛。01／02／03 同一 PR 的 base 是准确起点 `ecaabd2…`；后续每单都固定已验收 head，不能让工具自动解析“最新 PR”或移动分支。PR 更新后由 Sol 核对新完整 SHA、原前置与新增差量、必要回归／CI以及执行身份可取性，更新记录后才能作为新接棒起点；已在途工单仍使用自己的原固定基线，不自动换基线。若需集成多个前置，先在接棒 PR 中形成包含全部成果的已验收准确 head；业务依赖本身不增减。

后续派单命令仅在适用 G0–G6 通过后生成并运行：Run 留协调机，目标使用当次 environment 和 repoId，独立 `new-top-level` 工作树、`setup skip`，`--base-branch` 采用实际完整 SHA，执行机开工再解析核对。Run／Task／Dispatch 只在真实创建后记录，当前不虚构 ID、不恢复其他目标旧 Run。

## 7. 测试配置档：命令集中维护，工单引用档名

命令在隔离仓库根执行，使用合成事件、临时 SQLite 和协议替身。默认不启动工作台、SCRM、定时器或真实外发。初始文档发布时未运行业务测试；本机实施阶段的实际结果见执行记录。测试文件须对应复用成果恢复／整合后再运行，缺文件不能静默删用例当通过。

| 档名 | 命令／范围 |
| --- | --- |
| P-CONFIG | `python -m pytest -q tests/test_workbench_wecom_reply.py tests/test_workbench_wecom_group_rules.py`；02 整合后加 `tests/test_workbench_connectivity_reply_text.py` 与 `tests/test_wecom_purchase_quote_mention.py` |
| P-SEND | `python -m pytest -q tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_wecom_test_purchase_quote.py`；首两文件先由 01 核对恢复 |
| P-PATROL | `python -m pytest -q tests/test_group_posting_compliance.py tests/test_trade_group_patrol.py tests/test_workbench_posting_counts_ui.py` |
| P-ARRIVAL | `python -m pytest -q tests/test_workbench_wecom_group_arrival_push.py` |
| P-SELLER | `python -m pytest -q tests/test_workbench_wecom_new_seller.py` |
| P-FOLLOWUP | `python -m pytest -q tests/test_trade_followup_clock.py`；增补群规则求购与重叠裁决行为 |
| P-INGRESS | `python -m pytest -q tests/test_wecom_workbench_ingress.py`；合成回调，禁用真实网络／在用 SCRM 环境 |
| P-ADAPTER | `python -m pytest -q .scratch/workbench-main-switch .scratch/local-excel-mock-data`；01 已恢复 Excel 合成回归，仍须独立覆盖，不能只测另一入口；05 的统一配置消费仍待实现 |
| P-ALL | `python -m pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data --durations=10`；可按 `-k workbench` 与 `-k "not workbench"` 分片，四个测试根均保留 |

上一轮读取的远端 CI 已采用 Ubuntu／Windows × workbench／core 四个分片，分别为 `-k workbench` 与 `-k "not workbench"`，测试根含 `tests`、`deploy/test_prepare.py`、`.scratch/workbench-main-switch`。01 在保留这些分片和测试根的基础上补入 `.scratch/local-excel-mock-data`，与本机 P-ALL 四根一致，见[当前 CI 定义](../../.github/workflows/tests.yml)。这是源码核对，不是本批远端 CI 已运行或通过。保留完整用例集，不退回旧单 job、不因超时／取消减少覆盖。前端冒烟已有 pytest 调用 Node 模式，无须另建前端构建链路。

每单先跑最相关档位并补必要行为回归，14 负责集成完整覆盖。历史测试结果、skip-ci、取消的 CI、HTTP 200／202、模拟回执均不能作为本次正式通过证据。首批三单在创建 PR 前完成各自离线验收，创建后记录必要 CI 状态；CI 仍未执行／有缺口时不能把它写成已通过并释放依赖该结果的下游。

## 8. 分层完成边界和真实验收前置

| 层次 | 完成条件 | 谁能签收 |
| --- | --- | --- |
| 工单离线实现 | 对应端到端行为、隔离协议替身、持久化和 UI 读回通过；准确 SHA／diff／命令结果与缺项齐全 | 执行者报告，Sol 独立验收 |
| 可供下游接力 | 本机首批前单验收；远端后续使用包含必需成果的已验收 PR 准确 head，实际执行身份远端可取，必要回归／CI无未解释缺口 | Sol；无需先合入 main |
| 主线合入 | 后续另有合并授权且核对实际合入对象 | 单独授权；本次未合入 |
| 受管实例更新 | 另获授权，固定端口／原库核对、备份、干净来源串行更新，页面和旧数据可读，无历史重放 | Sol 本机；Worker 不执行 |
| 真实群场景通过 | 新原消息、正确判定、正确引用和目标、预期正文、独立收件人可见、后台逐段证据一致 | Sol 与真人商户逐项核对 |

真实群开测前共用清单：准确路由、成员和原生艾特权限、原帖存在、有效配置无缺值、当前授权与暂停状态、业务时窗／额度、已发布来源及实际消费者、原库可读、测试未被其他线程占用。保存成功或 true 开关不能替代消费者接通。

场景额外前置：S03／S04／S06 有明确判据；S05 有确认认领语境和投票／接龙对照；S07 有有效原求购、此前无货和可核实新匹配帖，分别核验卖家原帖作者与求购者；S08 有首帖日窗口、完整历史和首单证据；S09 有既有推荐、明确降价／增库存和可对齐变化身份；S07 与 S09 同时启用先通过 12。

13 不自动放开历史 M01／M02 或其他 unknown。引用已核实成功且艾特明确未发才可人工只补；超时、500 或未知先核实。补发用原计划快照、同一目标与单段幂等，成功引用不得重发。

真实部署／外发未获授权或前置不足时，保留“待部署／待真实验收／具体阻塞”，继续独立且具备前置的离线工单或已获准真实场景。离线替身验证代码，不冒充用户要求的真实测试群验收。

## 9. 交付与停止条件

回执至少含工单号、执行机、实际 Run／Task／Dispatch（本机未使用 Orca 时如实写未创建）、基线和交付完整 SHA、范围内差量、测试通过／失败／跳过／取消、未接入／未验项及运行环境触碰情况。Sol 核验后更新完成层次与接棒 PR 记录。

基线不符、PR head 未重新验收、远端不可获取、目录／端口不明、真实数据用作前置、需要改变资格／扩大授权、共享文件锁冲突或回执身份不符时，停止该工单并回报 Sol；其他独立工单继续。`start-unconfirmed`／超时／存活未知按原 Dispatch 指引核对，不换 ID／换机盲派，不以久未回复推定退出。
