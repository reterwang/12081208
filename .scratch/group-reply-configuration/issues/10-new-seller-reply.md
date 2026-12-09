# 10：新卖家曝光消费配置并可选艾特卖家

Status: ready-for-agent
Execution status: accepted-offline
Type: task
Blocked by: 03（共享配置与发送接缝验收通过）
确认承担：asus16；08功能、准确集成完整push CI及自身对象可取性签收后接棒，整单共享写锁仅授予本单。07真实方法暂挂，本单无其硬依赖，不放宽14依赖。自足派单见 [10派单](../dispatches/10-new-seller-reply.md)。
规模／难度：中／中。

**What to build:** 满足既有扶持条件的新卖家发布新商品帖后，S08 按独立配置曝光，默认只引用本次新帖；运营人员可开启独立艾特段，目标为卖家本人。配置、资格、实际消费者、两段证据和工作台读回贯通。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 通用渲染与四组合可用，预先取得配置 UI／轮询装配写锁；复用入群与首帖完整历史、首单证据、首帖日期窗口、推荐资格和一次机会，不重新设计规则。
- 默认第 4–14 天从首帖日期起算，不改成入群日起算；已配置参数保留。

## 允许范围及停止条件

允许 S08 独立配置及原 mention=False 的消费扩展、实际装配、回执和 UI。不得默认开启新卖家触达或额外取得名单／首单数据权限；既有证据缺失仍待核。

## Acceptance criteria

- [x] S08 可独立配置两段正文、开关、来源并预览；启用后的默认组合为只引用、艾特关闭，备用艾特正文保留。
- [x] 引用本次可推荐新商品帖；若开启艾特，原生目标由该帖确定为卖家本人，名称变量不能改变身份。
- [x] 既有历史完整性、首单证据、首帖日起窗口、时窗与一次机会保持，已成交或证据不足不误曝光。
- [x] 四组合符合公共合同；关闭群消息不删除资格判断／台账，不借配置修改补发旧扶持机会。
- [x] 实际消费者装配通过现有两步能力和协议替身，配置不是只在预览生效；不再把离线 provider 当真实通道。
- [x] 逐段结果与未发原因可读，未知不重试，刷新／并发／重启不重复占用或提交同一次机会。
- [x] P-SELLER、P-CONFIG、P-SEND、受影响 P-ADAPTER 及 UI 回归通过。

## 交付与验收边界

覆盖 S08，T01–T04、T07、T11、T13、T14、T17。交付准确 SHA 和扶持资格／消息组合证据；真实验收前再核首帖与首单事实，本工单不靠造真实历史或改库制造资格。

## Comments

- 2026-12-08：拆分已批准，正式发布；未启动。机器占用仍为上一轮快照，后续按实际预检和已验收 PR 准确 head 接棒。
- 2026-12-09：08全部接棒门槛已由唯一Sol分别独立签收并释放锁，10仅取得待启动写锁，唯一基线完整 `ff68ba4d3e05fe1e922dbe31b9df85ef25c16df2`。Sol独立读准确总分支push48160881648 attempt1及完整四片ZIP：Ubuntu／Windows workbench各967 passed，core各1395 passed／1 skipped，均0 failed／cancelled，四片准确完整SHA／四根／原互补矩阵保持。core skip按准确源码及环境归因为未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总；准确head无pull_request run，PR open／未merged／dirty，实时main完整8f33868不混入。asus16自身合法后台按完整SHA无引用获取、原树／全部引用不变已核实。
- Sol自足派单明确S08 new_seller_exposure、旧值／有效来源兼容、accepted后同入站事务冻结、native两段与Local显式默认False专用门禁／实际runner装配、真实reader默认None／不新增权限、同父一次机会与调用起点保守消耗、原帖工作窗绝对截止／请求TTL一次冻结、SCRM新purpose／默认关开关及精确send／inspect分派、旧指纹／隐私与资格守卫保持。两轴只读派单审查均无确证阻断，21个既有测试文件和2个完整目录均存在；审查不代替实现验收。
- 此刻仍not-started，无Task／Dispatch；按用户持续授权即将通过Orca派指定asus16，不另问开始。当前控制树协调改动与自足派单仅本机未提交，不复制给Worker源码、不推动已验head；默认Codex不改，07及14门槛、原Desktop脏目录及合main／部署／重启／真群／补发禁区不变。
- 2026-12-09 05:36 +08:00：10已在指定asus16通过Orca实际开工。本机Run `run_d892ced028a8`，Task `task_40c53ced0d51`，Dispatch `ctx_96a483c7a3ad`；asus16自身worker-show读回实际Run `run_e9a05746c0a5`、ready／live／working。启动request `2f496c98-2df4-44f6-9f02-af8bfca729d2`、mutation／prompt request `44b28827-9899-4042-aca3-a2c72a347b03`，回执turnStart observed并含input_accepted／turn_started；Orca新建独立顶层树 `C:/Users/Administrator/orca/workspaces/automated-group-operations/group-reply-10-new-seller`，setup skip，默认codex及requested／effective model／effort均null。准确固定基线仍为完整ff68ba4，Worker写前自行重核完整HEAD、干净树、后台Git读／独立分支dry-run push及固定工具链；启动回执不冒充这些自身预检通过、交付或验收。仅本单取得共享整单写锁，07仍暂挂，09／11–14未开始；Sol后续按原Dispatch和Orca唤醒独立验收，不操作Worker终端、不改模型、不另派重叠写入。
- 05:40 +08:00：Worker报告实际asus16 Administrator、干净准确HEAD／父链／tree、原origin非交互读取、独立分支dry-run push、固定Python／Node和requirements-dev通过，仅缺Git作者／提交者元数据，按门禁未写源码／Git配置。Sol独立读取06／08原提交，均为 `Orca Worker asus16 <orca-worker-asus16@users.noreply.invalid>`，故仅授权本次10单次commit进程以两个-c选项沿用透明机器Worker标识，不换远端认证／自然人身份或写持久配置。原消息msg_57f77e6497b1的reply返回terminal_not_found、effectsApplied=false，未投递；未重试该reply、换sender或触碰终端。按CLI send帮助向已核实live的原Dispatch下达执行决定，message `msg_c423991885d1`、request `dd726055-8ddf-4d6d-ba82-9b54b2fb9cfa`、mutation `ee2ab62c-9c56-4e78-ab2d-95cbb96eb5b8`，current_delivery已受理，delivered_at仍null，不把受理当Worker已读／复工。原Task／Dispatch及整单锁不变，等待Orca实际唤醒；没有创建新Task／Worker。
- 2026-12-09 06:18 +08:00：原Task／Dispatch已由Worker回报succeeded，asus16自身worker-show核实settled；此前单次作者决定已实际消费，交付Author／Committer均为获准透明机器标识。Sol独立核实原origin交付分支为完整 `85fe25872b707a8e03b5a78026aa4703fae9ebd7`、按完整SHA无引用fetch成功、唯一直接父为完整ff68ba4、tree `7bf30cbcfbc0fb46963d094e68cb3b49214fc6a2`，15文件+773/-76在允许范围。Worker完整三组274／214／687 passed及早期替身失败是其自测记录，暂不算Sol签收。Orca已创建准确干净隔离验收树，Sol完整三组正在运行、两轴只读与隐私／权限独立审查并行；本机Python3.12.13／Node24.15.0，首次TEMP脚本中文默认路径在Windows PowerShell编码解析失败、未进入测试，已改用当前验收目录而未改源码。10整单锁仍保持，总分支／唯一PR仍完整ff68ba4，未接回源交付、不开始09。
- 06:24 +08:00：Spec轴确证1项P2：初次资格通过写qualified=True后，最终prepare业务拒绝未显式清除，snapshot／state／UI残留正向资格提示；发送本身已正确拦截。Sol准确85fe禁网探针三例（首单已发货、订单覆盖不全、商品off_shelf）均复现：reason正确、0发送，但qualified仍True，3 failed／0 passed，20.21秒。首次TEMP探针未推进受控时钟，首单／off_shelf被同秒证据缓存先归为覆盖待核，属于探针时机错误；修正只推进本地合成时钟后，三例全在目标资格断言失败，未改生产。标准／安全轴与独立隐私／权限轴未见其他确证P1/P2，重复正文校验仅非阻断smell。
- 已沿原Dispatch发送[资格事实最小返工](../dispatches/10-qualified-state-rework.md)，request `c51a1319-5455-4e54-ae90-1192e1a27c0c`、mutation `dfe3f18f-6a6e-4817-ae75-21f2df62101d`；新Task `task_bfb57e396ad6`／Dispatch `ctx_cae86261f52e`、followUpOf ctx_96a483c7a3ad。回执ready／turnStart observed、input_accepted／turn_started；asus16自身核实同一跟进live／working、实际Run run_e9a05746c0a5。仅原85fe直接后继、同原独立分支／树，生产限wecom_new_seller.py资格事实，native／Local行为回归和10 Comments，完整三组重跑，其他守卫／期限／合同不变。原完整三组Sol验收仍在不变85fe树运行，不代算返工结果；10整单锁保持、不接PR或开始09。
- 2026-12-09 06:53 +08:00：原返工Task／Dispatch已succeeded。Sol自行ls-remote与完整SHA无引用fetch核得完整 `5757319e6d778b7a1d546a89f2ec37e0c7ae918c`，唯一直接父85fe、tree `ee8289bfe057b793e4dce1ca7bec9e53e23d1e66`，精确4文件+72/-16、获准Worker元数据与差量检查通过；两轴独立只读确认原资格P2消除且未扩范围／削弱原守卫。Worker基线7 passed／14 failed、最终三组277／214／689的自测事实保留，尚不代算Sol验收。
- 原85fe完整Sol回归已正常收尾，274 passed／472.01s、214 passed／71.13s、687 passed／1553.85s，各0 failed／skipped／cancelled，双JS／diff／最终准确干净树通过；该旧快照独立3探针失败仍保留，不追写成功。Orca新建准确5757319隔离树后，完全相同三探针3 passed／34.08s；新完整三组正在运行，不与旧结果混算。准确源push48179033011仍in_progress，不当集成CI；唯一PR及总分支仍完整ff68ba4，10未签收、锁不释放，09仅只读方法准备、尚未实施。
- 2026-12-09 07:23 +08:00：Sol准确完整5757319原三组已正常全部收尾，277 passed／462.22s、214 passed／71.49s、689 passed／1582.60s，各0 failed／skipped／cancelled；双JS、准确差量、最终HEAD／干净树及进程exit0通过。原3禁网探针3 passed／34.08s、两轴无确证P1/P2，资格读回P2已消除；旧快照失败和Worker基线定向失败原样保留、重复覆盖不累计。本单功能accepted-offline，准备保全协调文档后保留85fe／5757319原历史接回唯一PR。
- 源push48179033011 attempt1现已completed/success，Sol独立读run／四job及完整ZIP：Ubuntu／Windows workbench各999 passed、core各1401 passed／1 skipped，均0 failed／cancelled，四片准确SHA／四根／原矩阵保持。core skip按准确源码和环境归因为未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总；源CI不代算待产生的新集成CI。10仍持整单锁，须新准确集成完整CI及asus16自身可取性分别签收才释放09；默认真实reader／能力关闭，真实收件／已读／上线仍未验。
- 2026-12-09：asus16（`ZZ-20241028SWYS`，`zz-20241028swys\administrator`）在 Run `run_e9a05746c0a5`、Task `task_40c53ced0d51`、Dispatch `ctx_96a483c7a3ad` 上核对了干净基线 `ff68ba4d3e05fe1e922dbe31b9df85ef25c16df2`、双父和 tree `49a39c51daa4e221cb7555a2e012c6444d21b501`。原 origin 后台无交互读取及独立分支 dry-run push 成功；固定 Python 3.12.13、Node 24.22.3、`pip check` 和 `requirements-dev.txt` 无网只读预检通过。最初缺 Git 作者／提交者身份，先停报；Sol 只授权该次提交进程使用既有的透明机器 Worker 元数据，无持久 Git 配置写入。
- 本单只实现 S08：同次入站冻结；授权规则和 state 读回；原生逐段及实际 `create_app → FreshPurchaseRunner → WeComNewSeller → SCRM` 离线闭环。最初 Local 四组合测试先后暴露合成测试会话过期、模型替身错误提供空价格、证据替身漏 `original_status`；负例初轮发现替身把覆盖变旧与出货事实注入得比最后复核迟。修正替身及测试后重跑，未放宽识别、覆盖、成员、工作窗、机器授权或旧 echo 的安全断言。默认无真实历史／首单读方、Local 和 SCRM 专用开关默认关闭，真实收件、已读、部署或上线未验。

最终源码修改后，运行以下完整验收（`python`、`node` 为已核对的固定版本），三组分别 **274、214、687 passed**，各组均是 **0 failed、0 skipped、0 cancelled**，两次 Node 语法检查和 `git diff --check` 都通过。不把前期定向检查计入总计。

```text
python -m pytest -q tests/test_workbench_wecom_new_seller.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_group_product_evidence.py tests/test_workbench_group_product_posts.py tests/test_trade_business.py tests/test_group_posting_compliance.py --tb=short -ra
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_configured_patrol_outbound.py tests/test_workbench_posting_counts_ui.py tests/test_workbench_remote.py --tb=short -ra
python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_purchase_quote_mention.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_scrm_local_test_quote.py .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

- 2026-12-09 返工：asus16（`ZZ-20241028SWYS`、`zz-20241028swys\administrator`）沿用实际 Worker Run `run_e9a05746c0a5`，新 Task `task_bfb57e396ad6`／Dispatch `ctx_cae86261f52e`，与 Sol 协调 Run `run_d892ced028a8` 分开。预检工作树干净，准确 HEAD `85fe25872b707a8e03b5a78026aa4703fae9ebd7`、唯一父 `ff68ba4d3e05fe1e922dbe31b9df85ef25c16df2`、tree `7bf30cbcfbc0fb46963d094e68cb3b49214fc6a2`；原 origin 非交互独立分支读取和 dry-run push、提交进程透明身份、固定 Python 3.12.13／Node 24.22.3、`pip check` 均核对。
- 最终复核读到拒绝事实时，旧 `qualified=True` 被字典合并错误继承，发送虽已拦截，工作台却仍报告通过。本机先在未修生产代码上运行当次新增断言，结果 7 passed／14 failed（其中 13 例继承旧 True，另 1 例尚未核过为 null），21.48 秒。资格事实现在显式默认 False，历史缺快照及受支持的证据异常也明确 False；完整业务资格通过而仅配置全关或无效仍为 True。27 项修后定向检查通过（31.39 秒）；测试通过 native 和实际 Local runner 证实先完成资格、占位，再在末次复核引入拒绝事实，保持零发送及如实状态／授权规则读回。
- 最终源码修改后，以固定 Python／Node 顺序重新运行上方代码块中三条完整 `python -m pytest` 命令、两条 `node --check` 及 `git diff --check`；三组结果分别为 **277 passed**（222.73 秒）、**214 passed**（31.31 秒）、**689 passed**（575.71 秒），均 0 failed／0 skipped／0 cancelled，两项语法检查和 diff 检查通过；返工提交另核对 `git diff HEAD^ HEAD --check`。不累计原交付或定向回归；真实历史／首单读方默认仍无，Local／SCRM 专用能力默认关闭，真实收件、已读和上线未验，待 Sol 独立签收。
- 2026-12-09：Sol已以保全a4aadf0及源5757319为双父，接回唯一PR #13，准确完整head **`2b87fdfc67752798737bd97185b816ec7e08d2c7`**、tree `0b1b9384eaeddc8f0eacb0ef081df720831d453c`。相对源仅8协调Markdown不同，其余320路径模式／类型／对象全同；本工单双方Comments逐字完整保留且共享内容只一份，独立原始字节重构复核通过。非force推送后本机／远端总分支／PR head一致，PR原正文保留并追加签收摘要后GET核实，仍open／未merged／dirty；main未混入。首次API尚未观察到准确push run，新集成完整CI及asus16自身对象可取性未签收，写锁保持，不以源success代算或开始09；原失败及全部真实业务禁区保持。
- 2026-12-09 07:34 +08:00：准确总分支push48187312556已实际产生，首次四片均in_progress、无最终结论。沿原返工Dispatch发送[只读核验](../dispatches/10-integrated-ci-verification.md)，新Task task_86e444821459／Dispatch ctx_c675a17344cf，followUpOf ctx_cae86261f52e；ready／turnStart observed，asus16自身核live／working，实际Worker Run run_e9a05746c0a5与Sol Run run_d892ced028a8分开。默认Codex、原树复用、不运行setup，不改model／effort／provider。只核准确完整2b87fdf的完整四片日志和asus16自身无引用对象获取／原HEAD及全部引用不变，不重复慢测试、不写仓库或PR、不开始09；10整单锁待Sol另独立签收才释放。
- 2026-12-09：原只读Task／Dispatch已succeeded，asus16自身核liveness=exited、实际Run仍run_e9a05746c0a5。完整2b87fdf从原origin按SHA无交互／无引用fetch成功，双父／tree／八协调Markdown及其余320对象一致，Comments按字节保全一次，原HEAD575／全部26引用／干净树不变。Sol另独立GET准确总分支push [48187312556](https://github.com/reterwang/12081208/actions/runs/48187312556) attempt1 run／四job及完整ZIP，completed/success：Ubuntu workbench999／0／0／0（147905681136）、Ubuntu core1401／0／1／0（147905681108）、Windows workbench999／0／0／0（147905680606）、Windows core1401／0／1／0（147905681223），顺序passed／failed／skipped／cancelled。全部实际完整2b87fdf、完整四根及原互补矩阵保持；core各一skip按准确源码与环境归因未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总，不当逐条理由或已执行。唯一PR／总分支／本机／API head仍一致，准确head无pull_request run，PR open／未merged／dirty，实时main8f33868不混入、不处理冲突。10功能、资格读回返工、唯一PR集成、准确完整push CI及自身可取性现分别独立签收，释放整单写锁给待启动laptop32 09；旧失败不追改，真实reader／能力默认关闭及真实收件／已读／上线未验不变。
