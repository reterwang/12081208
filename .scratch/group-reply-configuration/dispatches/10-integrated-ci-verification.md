10：准确2b87fdf集成head只读CI与asus16自身可取性核验

这是原10最小返工后的只读跟进，不是09开发。复用原asus16独立工作树和默认Codex，不改model／effort／provider，不运行setup。唯一Sol实际本机Run为 `run_d892ced028a8`；Worker实际Run此前为 `run_e9a05746c0a5`，本次以worker-show实际值记录，不改写为协调Run。

## 已独立签收及唯一准确对象

- 正式仓库 `reterwang/12081208`，保留原origin `https://github.com/reterwang/automated-group-operations.git` 和repo登记。唯一PR <https://github.com/reterwang/12081208/pull/13>，总分支 `codex/group-reply-configuration-01-03`。
- Sol已独立签收准确源 **`5757319e6d778b7a1d546a89f2ec37e0c7ae918c`**，唯一直接父 `85fe25872b707a8e03b5a78026aa4703fae9ebd7`，源tree `ee8289bfe057b793e4dce1ca7bec9e53e23d1e66`。Sol准确Orca干净快照、Python3.12.13／本机Node24.15.0完整原三组277／214／689 passed，另相同3项禁网资格探针通过，各0 failed／skipped／cancelled；双JS／准确差量／最终HEAD与干净树通过。两轴独立确认最终拒绝仍qualified=True的P2已消除，无其他确证P1/P2。旧85fe三组与失败探针、Worker返工基线7 passed／14 failed保留，不追改、不累计；不要重复本地慢测试。
- Sol先以 `a4aadf0cf6b44d3602aa436336ce80498af2bffd` 按精确八路径保全协调修改，再保留85fe及5757319原历史整合。**本次唯一准确集成head为 `2b87fdfc67752798737bd97185b816ec7e08d2c7`**，直接父依次为上述a4及5757319，tree **`0b1b9384eaeddc8f0eacb0ef081df720831d453c`**。相对575仅以下八协调Markdown差量，均位于 `.scratch/group-reply-configuration/`：
  1. `continuation-plan.md`
  2. `execution-record.md`
  3. `issues/08-advertisement-reminder.md`
  4. `issues/10-new-seller-reply.md`
  5. `dispatches/08-integrated-ci-verification.md`
  6. `dispatches/09-arrival-method-preparation.md`
  7. `dispatches/10-new-seller-reply.md`
  8. `dispatches/10-qualified-state-rework.md`
- 其他320个路径的mode／type／对象全同，包括生产／测试／适配器／合同／CI。除10工单外，另外七保全文档对a4模式／blob全同；10工单完整文件按原始字节等于a4完整内容加源575除共享Comments前缀后的新增内容，共享及双方新增段各恰好保留一次。Sol验证器及额外独立只读审查均通过，不混main。
- 非force推送后本机／正式远端总分支／refs/pull/13/head／PR API均完整2b87fdf。唯一PR原正文完整保留，追加签收摘要后GET逐字核实，open／未merged／mergeable=false／dirty；实时main仍 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`，不修冲突或换基线。当前head的首次查询只有push，不用旧合成merge ref代算。
- 准确总分支 [Offline tests 48187312556](https://github.com/reterwang/12081208/actions/runs/48187312556) 已实际产生，attempt1首次为in_progress／conclusion=null。四job为Ubuntu workbench147905681136、Ubuntu core147905681108、Windows workbench147905680606、Windows core147905681223；四片首次均in_progress，不是成功。

## 只读工作与验收

1. 自己核实实际机器／用户／Run／本次Task／Dispatch。原源树为 `C:/Users/Administrator/orca/workspaces/automated-group-operations/group-reply-10-new-seller`，应仍完整5757319且干净；记录实际分支名，独立远端交付名是 `codex/group-reply-10-new-seller`，不要因本地可能无codex前缀而改名。先记录HEAD／分支／全部本地引用，不换分支、快进、修整环境或改配置；不明活跃写入、脏内容、HEAD不符或合法身份缺项立即停报，不借其他身份或终端。
2. 用asus16自身合法无交互后台权限，以 `git ls-remote` 读总分支、PR head和main；只按完整对象执行 `git -c credential.interactive=never fetch --no-tags --no-write-fetch-head origin 2b87fdfc67752798737bd97185b816ec7e08d2c7`，不更新引用。核完整提交／父链／tree和相对575的精确八Markdown差量，递归raw tree确认其余全部模式／blob一致，双方Comments完整；结束证明原HEAD／工作树／全部引用不变。不复制凭据、控制树未提交文件或源码目录。
3. 仅GET读PR及上述准确GitHub run／jobs；可有界等待该GitHub run，最长25分钟、查询间隔不少于90秒，到时未结束报告实际status及run／job URL，不能说成功。不轮询Orca或消费check，不手动重跑、取消或触发工作流，不跟随新head，不使用旧合成对象；对象不符立即报告。
4. 读实际job日志，必要时完整ZIP，仅放自己机器TEMP。逐片核 **Ubuntu／Windows × workbench／core** 实际检出完整2b87fdf，运行完整四根 `tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data`，原互补-k和矩阵保持，不缩覆盖。报告各片passed／failed／skipped／cancelled、job URL与已知skip原因；success不等于零skip。若-q只汇总，skip原因按准确源码及环境归因，明确不是逐条日志理由；失败保留精确用例、断言和未完成片。
5. 核准确head是否有pull_request工作流，读PR状态、实时main并区分API旧base.sha。若main冲突导致没有准确head的pull_request run，原样单列，不修冲突、不代算旧base或合成对象。准确575源push [48179033011](https://github.com/reterwang/12081208/actions/runs/48179033011) 已由Sol独立读四片ZIP成功：Ubuntu／Windows workbench各999 passed、core各1401 passed／1 skipped，均0 failed／cancelled；core skip按准确源码及原环境归因为未设AUTOLOOP_TEST_REPO的真实队列条件，-q仅汇总。它仅是源辅助证据，不能代算此次计数或当skip已执行。

严禁写仓库文件、分支、PR、持久配置、真实聊天／货盘；不部署、重启、启用场景、真实外发或补发，不开始09／其他工单、不派其他Worker。07真实未引用认领语境及确无引用方法仍blocked-before-start，14依赖不放宽，不能顺带修或把待核当完成。最后按本次跟进Task／Dispatch发worker_done，给完整head、asus16实际可取性、父链／源码一致性、run／job URL、四片真实计数、PR状态与缺口。Sol收到后另行独立读回，所有门槛通过才释放10整单锁并派laptop32工单09；只读核验Task完成不等于CI通过。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
