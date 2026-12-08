05：准确集成head只读CI与远端可取性核验

这是原05最小返工后的只读跟进，不是06开发。复用原laptop32独立工作树和默认Codex，不改model／effort／provider。唯一Sol实际Run仍为 `run_d892ced028a8`；Worker实际Run可能沿用原 `run_2e917e7d019c`，按worker-show记录真实值，不改写成协调Run。

## 已独立签收及准确对象

- 正式仓库 `reterwang/12081208`，保留原origin `https://github.com/reterwang/automated-group-operations.git`。唯一PR <https://github.com/reterwang/12081208/pull/13>，总分支 `codex/group-reply-configuration-01-03`。
- Sol已独立签收你的最终完整交付 `5171ada6ab0ec7b7d5413731a70a2c5c0b3d974a`，其直接父为原05交付 `be27a65fa514997fb02493e89ab96d92a800a545`。准确隔离快照完整三组191／269／318 passed，追加remote／群货源／到货／新卖家252 passed，各0 failed／skipped／cancelled；双JS及diff检查通过，两轴只读审查及Sol禁网纵向探针确认原两项P2消除。不重复这些本地慢测试，不改原结果或旧be27问题历史。
- Sol先以 `c9633c43af58db98cfb2869bcac734462f0420c9` 精确保存控制树协调修改，再保留Worker原提交历史整合。**本次唯一准确集成head为 `b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce`**，直接父为上述c9633及5171，树为 `09217f8bb1d186d55a69b7f1d629b718c97ddc1a`。相对5171仅11个协调文档差量，生产／测试／适配器／CI完全一致。唯一文档冲突保留双方Comments，不接移动main。
- Sol已非force推送并独立读回总分支、`refs/pull/13/head`及PR API head均为完整b4fbeba，PR open、未merged、mergeable=false／dirty，实时main为 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`。准确集成head的总分支push [48122956906](https://github.com/reterwang/12081208/actions/runs/48122956906) 已实际产生，发送本单前为in_progress。不能将此状态写成通过，不能用源交付成功run代算。

## 只读工作与验收

1. 在自己的实际执行上下文核对机器、用户、Run／Task／Dispatch；原源工作树应仍为完整5171且干净。先记HEAD、分支和本地引用，不换分支、不快进、不写配置。若有不明活跃写入、脏内容或HEAD不符，停止并报告，不修整环境。
2. 用laptop32自身合法无交互后台权限，`git ls-remote`读取总分支、PR head和main；按完整b4fbeba执行仅对象获取 `git -c credential.interactive=never fetch --no-tags --no-write-fetch-head origin b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce`，不更新本地引用。核对完整提交、父链、tree及相对5171的精确文档差量；结束时证明原工作树和引用未变。不拷贝凭据或控制机未提交文档。
3. 仅GET读取PR与GitHub Actions准确run／jobs；可对上述GitHub run有界等待，最长25分钟、查询间隔不少于90秒，到时未结束就报告实际status及run／job URL，不能说成功。不轮询Orca或消费check，不手动重跑、取消或触发工作流。不跟随新head，不代算旧合成merge ref；若对象与本单不符立即报告。
4. 读取实际job日志，必要时整个run的ZIP，仅存自己机器临时目录。逐片核实 **Ubuntu／Windows × workbench／core** 四片均检出完整b4fbeba，均运行完整四根 `tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data`，无削减矩阵／覆盖。报告每片passed／failed／skipped／cancelled、job URL及已知skip原因；工作流success不等于无skip。若-q只给汇总，skip原因只能以准确源码／环境归因，明确不是逐条日志理由。
5. 核查准确head是否有pull_request工作流。若main冲突导致没有，原样记录，准确push矩阵单列；不修冲突、不计算或使用旧合成对象代算。源码5171成功辅助run [48115948093](https://github.com/reterwang/12081208/actions/runs/48115948093) 已由Sol核实Ubuntu／Windows workbench各949 passed、core各1356 passed／1 skipped，0 failed／cancelled，只属于原源交付。其core skip为未设置AUTOLOOP_TEST_REPO真实队列条件，不冒充本次计数或已执行。

严禁写仓库文件、分支、PR、持久配置、真实聊天／货盘；不部署、重启、启用场景、外发或补发，不开始06、不派其他Worker。收尾按本次跟进Task／Dispatch回报worker_done，附完整head、实际可取性、父链／源码一致性、run／job URL、四片真实计数、PR状态及缺口；Sol收到后独立读回，再决定释放05写锁和派asus16工单06。只读核验Task完成不等于CI必然通过。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
