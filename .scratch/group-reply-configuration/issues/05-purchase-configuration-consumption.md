# 05：求购首查消费统一作用范围与消息组合

Status: ready-for-agent
Execution status: accepted-offline
Type: task
Blocked by: 03（共享配置和四组合合同验收通过）
确认承担：laptop32；按用户最新两机分配在04独立签收及准确完整CI通过后执行，独占共享配置／UI／装配／协议整单写锁。原候选asus16安排仅为历史。自足派单见 [05 派单](../dispatches/05-purchase-configuration-consumption.md)。
规模／难度：中／中。

**What to build:** 现有求购首查有货／无货在实际业务和当前样本／Excel 消费路径使用统一有效配置与四种组合；配置来源、预览和实际正文一致。继续保留既有查货语义和兼容文案，不在此单设计新的首查文案或模板改版。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 复用 02 的首查继承、可选艾特和只读核实，以及现有等待、真人回复跳过、生效条件、货源覆盖、原求购及身份核验、启用代际与时间门槛。
- 当前 Excel 专用正文不能继续绕过有效配置；不同样本消费者不能互相代替验收。

## 允许范围及停止条件

允许 S01／S02 的统一作用范围、消息段开关、已有正文的兼容映射、预览／实际消费者、回执和配置 UI 接入。不得将首查 unknown 变成无货，不新增文案承诺、跨群查货、主动追问或新首查专属模板规则。

## Acceptance criteria

- [x] 首查两个结果各自的全局／本群来源和消息组合可配置、可读回，保持旧设置不重置。
- [x] 有货／无货预览与实际计划使用同一有效配置，实际 Excel 消费者也接通，不只改另一个样本入口。
- [x] 四组合提交预期段；引用原求购、艾特该求购者；仅艾特不要求先提交引用，全关仍完成匹配和后台事项。
- [x] 当前条件、匹配证据、真人已回复、取消／暂停、过期及 unknown 各门禁保持；unknown 不套无货文案。
- [x] 保存无需重启，新触发用新值；旧消息、旧单引用、已预留动作不迟补艾特或改写正文。
- [x] 首查正文新鲜度不误阻其他场景；借用历史正文不被当成新文案已确认。
- [x] P-CONFIG、P-SEND、P-ADAPTER 和相关首查回归通过，覆盖当前实际消费路径与前端读回。

## 交付与验收边界

覆盖 S01／S02，T02–T04、T07、T11、T13、T16、T17。04 若已包含在本次选定已验收 head 中，同时检验变量；尚未包含不构成固定正文验收的阻塞，14 负责最终组合。未进行真实群验收时明确记为待验，不重发历史求购。

## Comments

- 2026-12-08：拆分已批准，正式发布；本单 `not-started`，本轮不派 04+。最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取。
### Sol调度与独立验收记录

- 2026-12-08 23:53 +08:00：用户最新授权由laptop32执行本单；04功能、最小echo测试返工和准确head总分支完整CI已由Sol分别独立签收，旧失败证据保留。唯一PR #13固定起点 `2aebaac5dd6105eae9b7b732c87fda9a559ad932`，总分支push run `48095153778`四片success，Ubuntu／Windows各2250 passed／1 skipped，0 failed／0 cancelled；core skip为未设AUTOLOOP_TEST_REPO的外部真实队列条件，不作已执行。laptop32自身合法后台已按完整SHA无交互fetch，正式setup ready且默认工具链就绪。
- 2026-12-08 23:53 +08:00：本单已由唯一受管Sol实际派发，本机Run `run_d892ced028a8`、远端server Run `run_2e917e7d019c`、Task `task_4da5a74eb045`、Dispatch `ctx_67a479e3f178`。Orca创建独立顶层工作树 `group-reply-05-purchase`，HEAD及baseRef均为上述完整SHA、setup skip、默认codex，回执ready／turnStart observed并从laptop32 worker-show核实；不改model／effort／provider。整单共享写锁只授予本单，06–14未开工；回执只证明开工，不证明交付或验收。通用非test、CSV／群货源、LocalSampleRules／FreshPurchaseRunner、真实Excel和真实SCRM合同均须各自验收，unknown与旧快照不可续发。未合main、部署、重启、真群外发或历史补发。
- 2026-12-08 23:57 +08:00：Worker自身准确HEAD／干净状态、合法后台Git读及独立分支dry-run push、Python／Node／pip check预检通过。原Dispatch询问的两个既有目标／多商品时机测试与已批准S01／S02冲突，Sol独立读源码后已按[最小测试调整决定](../dispatches/05-existing-test-adjustment-decision.md)答复：保留匹配证据和真实入站引发的最后真人回复复核、各逐段门禁与unknown保护，只替换已失效目标／动作数／时机断言，不改生产期限、echo既有测试或CI。仍为原Task实施中，尚未交付或验收。
- 2026-12-09 00:37 +08:00：原Dispatch报告21文件已暂存、提交因缺少作者元数据未完成；自报各验收组通过尚未经Sol独立验收。Sol实时复核本机caller仍为 `orca_session_id:6d208fd2-07a4-4023-af74-a78e6241c7e5`、live=true，绑定Run仍为 `run_d892ced028a8`；独立读取原04两提交Author／Committer后，按[本次单命令作者决定](../dispatches/05-single-command-author-decision.md)答复问题 `msg_6028bea63d50`，回执 `msg_4a47241af392`、question=answered。只允许单次命令使用透明 `Orca Worker laptop32` 元数据，不持久改Git配置或远端认证；原Task／Dispatch继续，不新派、不换身份。05仍持有整单写锁，尚未签收或释放06。
- 2026-12-09：原Task交付完整 `be27a65fa514997fb02493e89ab96d92a800a545`，直接父2aeb，独立分支 `codex/group-reply-05-purchase`；Sol自行ls-remote及按完整SHA fetch核对一致，21文件+829/-196在允许范围，未接移动main。Orca已创建准确be27的本机隔离验收工作树、setup skip；配置／UI／首查组184 passed，0 failed／skipped／cancelled，协议组及两个scratch根仍在执行，尚不签收。两轴只读审查确认实际各消费者接线及旧协议保护，同时发现首查库存声明安全约束被绕过、旧群货源测试零非法调用断言移位。Sol禁网独立复现字面文字和自定义变量两种输入均在empty判定下通过新API并向离线通道提交虚假有货／数量／下单承诺，旧校验拒绝；因此05未验收，按[最小安全返工](../dispatches/05-inventory-copy-safety-rework.md)交原Worker处理。整单共享写锁仍归05，不释放06；真实群未操作。
- 2026-12-09 00:55 +08:00：原05链返工已实际开工，Task `task_6ddb74c34d63`／Dispatch `ctx_e533287e9795`，followUpOf原Dispatch；ready／turnStart observed，laptop32 worker-show已独立读回ready，默认codex且model／effort null。复用原独立工作树和分支，固定准确be27，不触碰控制树未提交内容；交付须保留be27历史并报告最终调整后的三组完整复跑。05仍in-progress，不因原Task succeeded或首组测试通过提前签收。
- 2026-12-09：Sol准确be27独立隔离验收三组最终分别184 passed（134.61s）、269 passed（764.40s）、317 passed（338.11s），各组0 failed／0 skipped／0 cancelled；命令与原05派单三组完整命令一致，使用本机Python3.12.13和Node24.15.0。双JS语法与准确2aeb→be27差量检查均通过，验收工作树HEAD仍be27且干净。此结果只证明既有测试在原交付对象通过，不撤销禁网独立探针确证的库存声明绕过或旧测试断言移位，不代算正在返工的新对象、源分支CI或最终集成CI；05仍未签收，06未释放。
- 2026-12-09 01:23 +08:00：原返工Task `task_6ddb74c34d63`／Dispatch `ctx_e533287e9795`交付完整 `5171ada6ab0ec7b7d5413731a70a2c5c0b3d974a`，直接父be27；Sol已独立核对远端可取性、父链、14文件+216/-18及范围。两轴只读审查未发现可证实P1/P2，原断言已回原场景，S01/S02库存声明限制覆盖有效启用运营文字和实际变量，保留可信系统值、普通@／非递归花括号及S03。Sol禁网完整API／runner探针对字面及变量虚假承诺均返回400；后续empty和安全旧默认正文保留，未提交被拒的新正文。准确5171本机隔离完整验收首组191 passed，其他原组及remote／群货源／到货／新卖家边界仍在执行，不以Worker自报191／269／318提前签收。唯一PR仍2aeb，5171源分支push `48115948093`当前in_progress，不代算新集成CI；05写锁保持，06–14未开工。
- 2026-12-09 Sol独立离线签收：准确5171隔离验收树完整运行原派单三组，分别191 passed／170.27s、269 passed／826.86s、318 passed／362.06s；新增完整 `tests/test_workbench_remote.py tests/test_group_message_supplies.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py --tb=short -ra` 为252 passed／249.31s。四组均0 failed／0 skipped／0 cancelled，范围有交叉不累加为新增覆盖；双JS语法及完整2aeb→5171差量检查全部exit0，准确验收树最终干净。原两项P2经双轴只读审查及禁网API→真实runner→离线通道探针确认消除，原be27历史不追改。本单配置、通用／CSV／群货源、LocalSampleRules／FreshPurchaseRunner、真实Excel装配和SCRM协议离线范围记为accepted-offline；真实收件及全场景组合仍待验。
- 2026-12-09 源交付CI辅助证据：Sol独立读取准确5171源分支push [48115948093](https://github.com/reterwang/12081208/actions/runs/48115948093) 的run、四job及ZIP日志，四片均检出完整5171并运行完整四根；Ubuntu／Windows workbench各949 passed、core各1356 passed／1 skipped，均0 failed／0 cancelled。core各一skip按准确源码及工作流判断为未设置AUTOLOOP_TEST_REPO的真实队列条件，-q只报汇总，不冒充已执行。此CI仅属于源交付，接回唯一PR后新准确head仍须完整CI和目标机自身可取性；05整单写锁暂不释放，06未开工，禁止边界不变。
### Worker原交付及最小返工说明（历史）

- 2026-12-09：laptop32 `ZZ-20260807WMKK/admin`，执行机 Run `run_2e917e7d019c`、Task `task_4da5a74eb045`、Dispatch `ctx_67a479e3f178`。从干净的 `2aebaac5dd6105eae9b7b732c87fda9a559ad932` 执行，后台原 origin 可读、独立分支 dry-run 可推；交付 `codex/group-reply-05-purchase`，完整提交 SHA 见 Worker 回执。唯一 PR #13 的分支未修改，本条不代表已合入或由 Sol 签收。
- 通用首查、CSV／群货源、LocalSampleRules／FreshPurchaseRunner 和 Excel 各自消费同一计划。有货／无货各四组合，原消息与原作者保持独立于正文；配置按场景及精确路由继承，角色、CSRF、审计、双版本与本群备用值保留。配置全关或缺可信字段无需外发，后台查货和事项保留。协议兼容原 `mention_author` 指纹，新配置逐段提交；已存快照与 unknown 不重放，inspect 不续发。合成 Excel 测试经真实装配及 SCRM 执行器的禁网协议替身验证，并回读 state／事项详情与 SKU／版本／哈希。两条多商品引用旧断言仅按 Sol 授权替换为原求购引用与提交前真实入站复核。
- 指定 Python 3.12.13／Node 24.22.3：派单三组完整 `pytest -q … --tb=short -ra` 分别 184 passed（配置／UI／首查）、269 passed（协议／echo／巡检）、317 passed（两个 `.scratch` 测试根），均 0 failed／skipped／cancelled。追加群货源和热保存 unknown 专项 9 passed；最后的无改动预览兼容校对后再跑配置/API/UI 与 Excel 相关用例 14 passed。两项 `node --check` 和 `git diff --check` 通过。先前中间运行发现旧全局文案读取接缝、Excel 兼容商品证据、旧 UI 标题三个差异，已修正后复跑；没有放宽 echo 期限或修改既有 echo 测试。
- 所有业务验证只使用合成数据、临时 CSV／XLSX／SQLite 和禁网的发件替身；未读真实货盘或聊天，未启动、部署、重启、接管在用实例，未真群发送或补发历史。收件可见、受管环境和 14 全场景验收仍待另行授权。
- 补充回归：`pytest -q tests/test_group_message_supplies.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py --tb=short -ra`，147 passed，0 failed／skipped／cancelled。
- 2026-12-09 最小返工：laptop32 `ZZ-20260807WMKK/admin`，Run `run_2e917e7d019c`、Task `task_6ddb74c34d63`、Dispatch `ctx_e533287e9795`。从干净的 `be27a65fa514997fb02493e89ab96d92a800a545` 恢复 S01／S02 对运营文字中未经核实的数字、链接和可售承诺的保护，覆盖保存、预览和实际冻结计划；错误通过连接桥及 UI 读回，旧非法有效配置仅阻止外发，不改变查货结果。恢复原已核验群货源协议用例末尾的 `forbidden.assert_not_called()`，未调整协议、期限或 echo 测试。
- 返工定向回归：`pytest -q tests/test_workbench_wecom_group_replies.py tests/test_workbench_reply_configuration.py .scratch/local-excel-mock-data/test_excel_connection.py tests/test_wecom_test_purchase_quote.py -k 'rejects_operator_stock_claims or allows_verified_evidence or structured_purchase_validation_error or linked_post_enters_supply' --tb=short -ra`，9 passed／190 deselected，0 failed／skipped／cancelled，定向与完整组不累计。全程仅用合成事件、临时文件和禁网替身；没更新总分支或 PR、没部署、没重启、没真群外发或补发。
- 最终代码按原派单使用绝对路径 Python 3.12.13（测试进程前置 Node 24.22.3）完整复跑三组 `python -m pytest -q … --tb=short -ra`：配置／UI／首查 191 passed，协议／echo／巡检 269 passed，`.scratch/workbench-main-switch .scratch/local-excel-mock-data` 318 passed；三组均 0 failed／skipped／cancelled。`node --check middle_platform/web/workbench/admin.js`、`node --check middle_platform/web/workbench/app.js` 与 `git diff --check` 均通过。返工提交保留 `be27a65fa514997fb02493e89ab96d92a800a545` 为直接父提交，离线全绿不代表真实收件或 Sol 签收。

### Sol集成及后续CI门槛

- 2026-12-09 01:54 +08:00：准确集成head **`b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce`** 已保留原be27及5171全部历史，父提交为协调保全c9633与5171；相对5171只多11项协调文档，生产／测试／适配器／CI一致。唯一文档冲突保留双方Comments，原协调修改按精确路径保存、不覆盖，未混main或force推送。当前总分支、refs/pull/13/head、本机与PR API均一致；PR #13已追加05独立签收和CI待核边界并保留原正文，open／未merged／main冲突未处理。
- 准确集成总分支push [48122956906](https://github.com/reterwang/12081208/actions/runs/48122956906)当前in_progress，不以源CI代算。原返工Dispatch通过[只读后续](../dispatches/05-integrated-ci-verification.md)重开Task `task_a2c81e550940`／Dispatch `ctx_0838c4b43633`，本机Run仍为 `run_d892ced028a8`，默认codex不改模型。首次未观察turn-start，按Orca明确提示核实原草稿后仅补一次Enter，随后同一Dispatch从laptop32读回ready；没有重复派工或借用sender。仅核精确对象可取性、PR和四片完整日志，05写锁尚未释放，06未开工；由Orca唤醒Sol独立复核后继续，禁止边界保持。
- 2026-12-09 02:17 +08:00：本单准确集成门槛已由Sol独立签收。只读Task `task_a2c81e550940`／Dispatch `ctx_0838c4b43633`已succeeded；Sol自行核实b4fbeba总分支／PR／本机一致，并读准确push48122956906 attempt1的run、四job及完整ZIP。Ubuntu workbench949／0／0／0（job147678234625），Ubuntu core1356／0／1／0（job147678234319），Windows workbench949／0／0／0（job147678234783），Windows core1356／0／1／0（job147678234692），顺序均为passed／failed／skipped／cancelled；四片准确检出完整b4fbeba且完整四根／矩阵未缩减。core skip由源码及环境归因为未设AUTOLOOP_TEST_REPO的真实队列门槛，-q未逐条给理由，不作已执行。laptop32自身精确对象可取、源树5171干净且全部引用不变，父链／tree／11文档差量均一致。准确head无pull_request run，PR仍open／未merged／main冲突，不代算旧合成对象。05功能、最小返工和准确完整CI现分别签收，释放写锁给已通过自身预检、待启动的asus16工单06；真群收件及14仍待验，其他禁止边界保持。
