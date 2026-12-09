09：准确782f5ad集成head只读CI与laptop32自身可取性核验

这是原09交付后的只读跟进，不是11开发。复用原laptop32独立工作树和默认Codex，不改model／effort／provider，不运行setup。唯一Sol本机Run为 `run_d892ced028a8`；Worker此前实际Run为 `run_2e917e7d019c`，本次以worker-show真实值记录，不写成协调Run。

## 唯一准确对象与已签收证据

- 正式仓库 `reterwang/12081208`，保留原origin `https://github.com/reterwang/automated-group-operations.git` 与repo登记；唯一PR <https://github.com/reterwang/12081208/pull/13>，总分支 `codex/group-reply-configuration-01-03`。
- 源完整 **`eb8bcf275eac0d617d1836bc86065a0b0a825566`**，唯一父 `2b87fdfc67752798737bd97185b816ec7e08d2c7`，tree `09510860c3eaff4b0bfcbc03f5293320c5128439`，21文件+1020/-186。Sol已在Orca准确干净快照、Python3.12.13／Node24.15.0独立跑原三组 **422／275／744 passed**，各0 failed／skipped／cancelled，双JS／diff／准确HEAD与干净树通过；6独立禁网探针通过，三轴无确证P1/P2。首次TEMP探针rootdir错误收集失败0行为执行、Worker旧271／4失败均保留，不追改、不累计，不重复慢测试。
- 先精确保全七协调Markdown为 **`c0c68754ffa4c145d1e0f29998e49e736ac247f9`**，再保留eb8历史形成准确集成 **`782f5ad60c1ff509d46617d9da7e9788ed3bc863`**；直接父按顺序为c0与eb8，tree **`aafe3e4208169e3670ccf904c22282a1843f1009`**。相对eb8恰以下七Markdown差量（位于`.scratch/group-reply-configuration/`）：`continuation-plan.md`、`execution-record.md`、`issues/09-arrival-reply.md`、`issues/10-new-seller-reply.md`、`dispatches/09-arrival-reply.md`、`dispatches/09-connectivity-test-decision.md`、`dispatches/10-integrated-ci-verification.md`。其余325路径的mode／type／blob全同，无删除；其他六协调文档同c0，09工单按原始bytes等于c0完整文件加源eb8相对旧base新增Comments，共享／双方新增段各一次、Sol header全同。Sol验证器及额外独立原始bytes审查均通过，无main混入。
- 非force推送后本机／正式总分支／refs/pull/13/head均完整782f5ad；实时main仍 **`8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`**。本次准确push [Offline tests 48213648498](https://github.com/reterwang/12081208/actions/runs/48213648498) 已实际产生，attempt1首次queued／conclusion=null，随后四job in_progress：Ubuntu workbench147995890751、Ubuntu core147995890709、Windows workbench147995890332、Windows core147995890820，不把运行中当成功。
- Sol已独立核准确源push [48206174128](https://github.com/reterwang/12081208/actions/runs/48206174128)完整ZIP成功：Ubuntu／Windows workbench各1014 passed、core各1427 passed／1 skipped，0 failed／cancelled，准确SHA／完整四根／原矩阵保持。core skip按准确源码和环境归因未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总，非逐条理由、不算执行。源CI只辅助，不能代算本次集成CI。

## 只读执行与验收

1. 核实际机器／用户／Run及本次Task／Dispatch；原源树 `C:/Users/admin/orca/workspaces/automated-group-operations/group-reply-09-arrival` 应仍完整eb8且干净。记录HEAD、实际分支、全部本地引用与origin；不换分支、快进、整理环境、改Git配置。不明活跃写入、脏内容、HEAD不符或合法身份缺项立即停报，不借其他身份／终端。
2. 用laptop32自身合法后台权限，`git ls-remote`读正式总分支／PR head／main；只按完整对象执行 `git -c credential.interactive=never fetch --no-tags --no-write-fetch-head origin 782f5ad60c1ff509d46617d9da7e9788ed3bc863`，不更新任何引用。核完整父链／tree、七Markdown差量及其余325路径mode／type／blob，09双方Comments原始bytes保全；结束证明原HEAD／干净树／全部引用／origin未变。不复制凭据、控制树未提交内容或源码目录。
3. 仅GET读准确run／jobs／PR，可有界等待上述GitHub run最长25分钟、查询间隔不少于90秒；到时仍未结就给实际status及run／job URL，不说成功。不轮询Orca或消费check，不手动重跑／取消／触发CI，不跟随新head、不使用旧合成对象。
4. 读取实际job日志，必要时完整ZIP，仅存自己TEMP。逐片核Ubuntu／Windows × workbench／core都检出完整782f5ad、运行完整四根 `tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data` 与原互补-k／矩阵；不删根／缩覆盖。给每片passed／failed／skipped／cancelled、job URL和已知skip原因。-q若只汇总，按准确源码／环境归因并明确不是逐条日志理由。失败保留精确测试／断言和未结片。
5. 核准确head是否有pull_request run、PR open／merged／mergeable／state，实时main与API旧base.sha分开。若冲突没有准确PR工作流如实记录，不代算旧merge ref或旧源run，不修冲突。本单只读完成不等于CI成功。

用户刚新增授权：Sol在本次09全部门槛完成后，将本批01–06／08／09／10通过唯一PR13正常合main，可处理必要main冲突并重验最终准确完整CI；未来11–14不在自动合main范围。**这不授予Worker任何写入、冲突处理或合并权限**，也不能跳过本次准确782f5ad门槛。09锁由Sol另独立读回后决策，11此刻未开始。

严禁写仓库文件／分支／PR／持久配置，严禁合main、部署、重启、启用真实能力、读真实货盘／聊天、真群外发或历史补发，不开始11或派其他Worker。实际Excel多帖仍仅合成收尾边界，生产隔离不改；07事实缺口及14依赖不放宽。最后按本次Task／Dispatch发送worker_done，给完整head、目标自身可取性、父／tree／源码一致性、四片实际计数与URL、PR状态／缺口、原树和引用不变证据；Sol另独立复核。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
