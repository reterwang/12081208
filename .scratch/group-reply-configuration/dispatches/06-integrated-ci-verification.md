06：准确29e83df集成head只读CI与asus16自身可取性核验

这是原06交付后的只读跟进，不是08开发。复用原asus16独立工作树和默认Codex，不改model／effort／provider，不启动setup。唯一Sol实际本机Run仍为 `run_d892ced028a8`；Worker实际Run此前为 `run_e9a05746c0a5`，以本次worker-show实际值记录，不改写成协调Run。

## 已独立签收及唯一准确对象

- 正式仓库 `reterwang/12081208`，保留原origin `https://github.com/reterwang/automated-group-operations.git`，不改repo登记。唯一PR <https://github.com/reterwang/12081208/pull/13>，总分支 `codex/group-reply-configuration-01-03`。
- Sol已独立签收你的完整06源交付 `752b4671bb1fe569a3b19c8405a810be4364f810`，直接父为完整 `b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce`。准确Orca隔离树、Python3.12.13／本机Node24.15.0完整原三组129／316／324 passed，另22项禁网独立探针通过，各0 failed／skipped／cancelled；双JS、差量及最终准确干净状态检查通过，两轴只读无确证P1/P2。不要重复本地慢测试，不改原04失败／05返工历史。
- Sol先以 `25d0f7bc35ac835a54facbd7813712b672a397c8` 按精确路径保全7项协调修改，再保留你的原提交历史整合。**本次唯一准确集成head为 `29e83dfd7067dbc7bed9b880a382c7db2544ee27`**，直接父依次为上述25d0及752b，tree为 `4af7a6557d11945836b3207d57de77c85798ff6c`。相对752b仅7个协调Markdown差量：`continuation-plan.md`、`execution-record.md`、`issues/05-purchase-configuration-consumption.md`、`issues/06-promotion-and-merged-remediation.md`、`issues/07-claim-context-reminder.md`、`dispatches/05-integrated-ci-verification.md`、`dispatches/06-promotion-and-merged-remediation.md`，均位于 `.scratch/group-reply-configuration/`。生产／测试／适配器／CI全部文件模式及blob完全一致，06 Comments双方原文完整保留，未混main。
- Sol已非force推送，自己读回总分支和 `refs/pull/13/head` 均为完整29e83df，实时main仍为 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`。准确总分支push [48140115703](https://github.com/reterwang/12081208/actions/runs/48140115703) 已实际产生；首次run快照queued、四job已in_progress，不是成功。job为Ubuntu core147739116970、Windows core147739117223、Windows workbench147739117564、Ubuntu workbench147739117693。

## 只读工作与验收

1. 在自己的实际执行上下文核实机器、用户、Run／Task／Dispatch。原源工作树为 `C:/Users/Administrator/orca/workspaces/automated-group-operations/group-reply-06-promotion`，应仍是完整752b且干净。先记录HEAD、分支和全部本地引用；不换分支、不快进、不改配置。如有不明活跃写入、脏内容、HEAD不符或身份缺项，停止并报告，不修整环境、不借别的身份。
2. 用asus16自身合法无交互后台权限，`git ls-remote`读取总分支、PR head及main；只按完整对象执行 `git -c credential.interactive=never fetch --no-tags --no-write-fetch-head origin 29e83dfd7067dbc7bed9b880a382c7db2544ee27`，不更新引用。核实完整提交／父链／tree／相对752b的精确文档差量，证明源码／测试／适配器／CI一致；结束时证明原HEAD、工作树和全部本地引用未变。不复制凭据、未提交文档或源码目录。
3. 仅GET读取PR及上述准确GitHub Actions run／jobs，可对这一GitHub run有界等待，最长25分钟、查询间隔不少于90秒；到时未结束就报告实际status及run／job URL，不声称通过。不轮询Orca或消费check，不手动重跑、取消或触发工作流，不跟随新head，不使用旧合成merge ref；对象不符立即报告。
4. 读取实际job日志，必要时完整ZIP，仅存自己机器临时目录。核实 **Ubuntu／Windows × workbench／core** 四片均检出完整29e83df，均运行完整四根 `tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data`，原互补-k与矩阵不缩减。逐片报告passed／failed／skipped／cancelled及job URL和已知skip原因；success不等于全无skip。若-q只给汇总，skip只能按准确源码及环境归因，明确不是逐条日志理由；失败须保留精确用例、实际断言及未完成片。
5. 核查准确head是否有pull_request工作流，读取PR open／merged／mergeable及实时main，并区分PR API旧base.sha。若main冲突导致无pull_request run，原样单列，不修冲突、不算或引用旧合成对象代证。源交付752b的push [48133523425](https://github.com/reterwang/12081208/actions/runs/48133523425)已由Sol独立核实：Ubuntu／Windows workbench各955 passed、core各1368 passed／1 skipped，0 failed／cancelled；core skip按准确源码及环境归因为未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总。它只是源证据，不能代算本次计数。

严禁写仓库文件、分支、PR、持久配置、真实聊天／货盘；不部署、重启、启用场景、外发或补发，不开始07／08或其他工单，不派其他Worker。07真实认领语境／确无引用方法缺项已开工前暂挂，不能顺带修或把待核当完成。收尾按本次跟进Task／Dispatch回报worker_done，附完整head、asus16实际可取性、父链／源码一致性、run／job URL、四片真实计数、PR状态及缺口。Sol收到后再独立读回，门槛通过才释放06写锁、继续asus16工单08；核验Task完成本身不等于CI通过。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
