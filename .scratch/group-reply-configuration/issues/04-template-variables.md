# 04：系统字段与自定义文字变量贯通编辑和发送

Status: ready-for-agent
Execution status: accepted-offline
Type: task
Blocked by: 03（共享有效配置／渲染接缝验收通过）
确认承担：laptop32；用户已确认本轮两机分配，实际派工前核对环境和准确基线，取得整单 UI／解析器写锁后执行。自足派单见 [04 派单](../dispatches/04-template-variables.md)。
规模／难度：中／中。

**What to build:** 运营人员在 S03 两段正文中点击插入系统字段或新增的文字变量，分别管理全局和本群值，预览实际文本；运行时从相同解析器替换。变量缺值时整次不发，后台继续且可看到原因。其他场景复用同一能力，最终由 14 验证组合。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 沿用统一配置、继承、预览、冲突与审计；系统字段只用规格最小目录及可信档案／事件，不另建外部查询，字段按场景展示，名称不与自定义变量冲突。
- 此单不阻塞其他场景用固定文字独立实现；禁止各场景另写变量替换器。

## 允许范围及停止条件

允许场景字段目录、文字变量存储／继承、编辑插入、统一渲染、预览和未发送原因；变量只作为文字，不执行表达式／脚本或递归扩展。需要新的外部数据或首查专属模板设计时回报 Sol，不扩大一期。

## Acceptance criteria

- [x] 两段各有一个编辑框，固定文字无需选择额外模式；点击当前场景可用字段插入，预览显示渲染结果和对象。
- [x] 可新增自定义文字变量名称和值；变量值全局／单群生效，本群优先、沿用可恢复且保留备用值。
- [x] 修改文字变量只影响后续新触发，所有使用它的模板跟随更新；历史动作仍保留原快照。
- [x] 保存识别无效名称、语法及已知缺值，并指出场景／字段；没有当前预览事件不被误当作系统字段永久缺失。
- [x] 运行时任一已开启段缺值、空渲染或长度不合要求，则整次引用和艾特均不发；关闭段缺值不误阻其他段。
- [x] 先解析继承再判断缺值，后台识别／台账继续，原因包含具体缺项；不凭 ID 回退伪装取得名称。
- [x] 原生艾特仍用已核验稳定身份，正文内名称或普通 @ 文字不能改变目标。
- [x] 在 S03 经 API／UI 保存到协议替身／账本读回的完整行为通过；交付提交四片完整 CI 通过，本机时序用例失败及诊断边界如实保留于 Comments。

## 交付与验收边界

覆盖 T02、T03、T05、T06、T07、T17。交付通用字段／变量接缝、S03 完整行为、准确 SHA 和测试证据。最终跨所有场景、与多违规合并的组合由 14 验收；不把本单完成写成所有场景已真实发送通过。

## Comments

- 2026-12-08：拆分已批准，正式发布；本单 `not-started`，本轮不派 04+。最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取。
- 2026-12-08 后续确认：用户已授权 laptop32 执行本单，唯一 PR #13 准确基线 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2` 已通过完整跨平台 CI；旧 Comments 为历史。实际 Worker 未创建前仍保持 `not-started`，不虚构 Run／Dispatch。SCRM 最终正文的普通花括号校验纳入最小允许范围，避免变量已渲染却被旧通道校验误拒。
- 2026-12-08 21:41 +08:00：唯一受管 Sol 已以自身合法 caller 接棒，laptop32 后台 Git／精确对象／Python 3.12.13／Node 24.22.3／固定依赖及默认 Codex 实际调用均通过预检。已从上述完整 SHA 启动 Orca 独立顶层工作树，setup skip；Run `run_d892ced028a8`、Task `task_2945215c173b`、Dispatch `ctx_df422e0f2a6d`，回执 ready、turnStart observed，worker-show 复核 ready。本单独占共享文件整单写锁，尚未交付或签收；完整身份及证据见[接棒记录](../continuation-plan.md)。只读辅助审查已确认15个测试文件齐备，实际双消费者分支须分别验收，不能互相代证。
- 2026-12-08：按最新授权由 laptop32 的独立工作树实施；Run `run_2e917e7d019c`，Task `task_2945215c173b`，Dispatch `ctx_df422e0f2a6d`，基线 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2`，交付分支 `codex/system-fields-variables-s03`。涉及模板变量、两段编辑及预览、S03 入站冻结、现有发送消费者和动作／台账读回；其他场景的行为、多违规合并及真实群送达不在本单验收内。未部署、未打开新场景、未改运行实例。完整交付 SHA 与测试结果见本次 Orca 回执。
- 2026-12-08 22:33 +08:00：Sol 独立签收交付 `374f87abe471bf1adae864f7b39e1514f1e82171` 的本单离线功能，准确远端分支、基线祖先及17文件范围均已核对；三轴只读复核无可证实 P1/P2。独立配置／流程组100 passed，UI／local_patrol组34 passed，协议／巡检组338 passed、1 failed、0 skipped；不把失败写成339通过。失败为既有 `test_authorization_change_during_echo_wait_prevents_the_mention[lease]` 的50ms真实墙钟期限：只读计时探针在交付提交记录61.096ms，旧准确基线也记录53.029ms并同样失败；旧基线普通单项另有1 passed，说明该用例时序敏感。仅在临时诊断进程控制单调时钟后，本单同一断言1 passed；它不是未修改测试的正式复跑，不替换失败记录。未修改生产期限、unknown语义或该旧测试。交付 SHA 的完整 Ubuntu／Windows × workbench／core CI run `48078391309` 四片全 success；双 JS 静态检查及提交 diff 检查通过。集成到唯一PR后的新准确head／CI仍待重新核实，暂不释放05；所有真实群及跨场景未验范围保持不变。
- 2026-12-08 23:12 +08:00：Sol独立读回当前唯一PR head `d17ab3159c3dafeb1777edf5cf2b0a0a06259243` 的push CI [48083715198](https://github.com/reterwang/12081208/actions/runs/48083715198)，Ubuntu core唯一失败复现上述lease用例，四片实际计数及PR主线冲突见[持续记录](../continuation-plan.md)；当前head无pull_request工作流，不代算旧merge ref。已由原04跟进链在laptop32启动最小测试返工：本机Run `run_d892ced028a8`、Task `task_7fb29119738b`、Dispatch `ctx_2cc9d947018e`，ready／turnStart observed并worker-show核实。仅授权[单文件两个函数的局部受控时钟](../dispatches/04-echo-wait-test-stabilization.md)，保留三实例、原断言和独立期限／unknown保护，不改生产或CI。04离线功能签收不变，返工和新准确head完整CI尚待验收，05未释放；旧失败证据原样保留。
- 2026-12-08 23:34 +08:00：Sol独立签收返工完整SHA `2aebaac5dd6105eae9b7b732c87fda9a559ad932`，直接父提交d17，单测试文件+10/-2，保留原断言和实际echo写库，不改生产／CI。Orca创建准确快照、setup skip，Sol独立echo组63 passed、目标三例五个进程每轮3 passed／60 deselected、真实SCRM修正与首查契约组132 passed，各组0 failed／0 skipped／0 cancelled；只读差量复核无可证实P1/P2。总PR分支常规快进至同一完整2aeb，实际远端及PR API一致；7个未提交协调文件快进前后哈希一致。新总分支完整CI [48095153778](https://github.com/reterwang/12081208/actions/runs/48095153778) 已产生但仍in_progress，05未释放；旧338／1及旧d17失败保留，不用新定向结果代算完整CI。
- 2026-12-08 23:50 +08:00：Sol已独立读取准确2aeb总分支完整push CI [48095153778](https://github.com/reterwang/12081208/actions/runs/48095153778) 的run／jobs与ZIP日志，四片completed/success；Ubuntu／Windows workbench各921 passed，core各1329 passed／1 skipped，均0 failed／0 cancelled；完整四根及准确检出SHA已核实。core各一skip为未设置AUTOLOOP_TEST_REPO的真实外部队列条件（源码／工作流判定，-q日志仅汇总），不作已执行。原04链只读Task `task_c24eb4e39d23`／Dispatch `ctx_fe98d65cabc4`已完成且laptop32自身按SHA无交互fetch成功，当前head无pull_request工作流、main冲突未处理。04功能／返工／准确CI／身份可取性门槛已独立签收，释放整单写锁给05；旧失败记录与真群未验边界不变。
