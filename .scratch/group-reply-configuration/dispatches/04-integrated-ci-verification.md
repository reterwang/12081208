04 接回唯一 PR 后的只读 CI 与可取性核验

本单是原04的只读后续，不是05开工，不授予任何源码、Git分支或PR写入权限。Sol已独立签收你的交付 `374f87abe471bf1adae864f7b39e1514f1e82171` 并保留原历史接回同一PR，当前唯一集成head为 `d17ab3159c3dafeb1777edf5cf2b0a0a06259243`。原本机Run `run_d892ced028a8` 不变，后续Task／Dispatch按Orca回执记录，不伪造原Task仍在运行。

仓库 `reterwang/12081208`，保留原origin URL；唯一PR <https://github.com/reterwang/12081208/pull/13>，分支 `codex/group-reply-configuration-01-03`。main为 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`，本批不合入、不换基线。PR与main存在冲突，不能擅自修主线或生成新PR。

在你已有的laptop32独立工作树中只读核验：

1. 确认自身身份、HEAD仍为原交付且干净；用机器自己的合法后台Git凭据无交互ls-remote，PR分支与refs/pull/13/head必须都为完整 `d17ab3159c3dafeb1777edf5cf2b0a0a06259243`。可 `fetch --no-tags --no-write-fetch-head origin <该完整SHA>`，不得checkout/switch/reset/clean、改本地引用、用户配置或推送。验证包含原04交付，原交付与集成head差量仅协调文档，无生产／测试／CI源码改变。若不同就停止回报。
2. 用已有合法只读GitHub工具或本机Git凭据在内存中查GitHub REST，禁止输出token/headers/凭据。核验PR open且未merged，准确head，记录main冲突但不改变。CI只接受该准确head或明确核实树一致的合成对象，禁止把原04源分支旧CI代算当前head。
3. 等待该head触发的 `Offline tests` 工作流完整结束；仅对GitHub作有界只读状态查询，间隔至少60秒、总上限35分钟。不要运行或循环消费Orca check/inbox，不操作任何终端、桌面或业务服务。完成或失败即回报；到时仍未结束就报告实际状态和run/job ID，不能说成功。不能重跑或取消GitHub工作流。
4. 核验 Ubuntu／Windows × workbench／core 四片及四个测试根 `tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data` 均保持，不削减覆盖。读实际job日志（必要时整个run的ZIP日志），报告每个平台两片passed／failed／skipped／cancelled和已知skip原因；工作流成功不等于全无skip。若因PR冲突未产生pull_request工作流，只读报告这一事实，准确head的完整push矩阵单列，不编造合成对象或PR检查。
5. 不需要重复本地慢测试。Sol独立配置100 passed、UI/local_patrol34 passed，协议组338 passed/1 failed；该失败是既有echo租约变化测试50ms真实单调时钟依赖，精确旧基线也复现，临时受控时钟诊断通过，未改生产期限或测试。此事实保留，不能反写成独立339 passed。你的原交付push run `48078391309` 四片全success，属于原交付证据，不代替本次集成head。

严禁写任何仓库文件、分支、PR、运行配置、真实聊天／货盘；不部署、重启、外发或补发，不开始05，不派其他Worker，不改模型/provider/effort。只允许将所需日志放机器自己的临时目录；不要把原始日志、Orca mail或机器敏感材料提交仓库。最后按本次跟进Task／Dispatch发送worker_done，给完整head、remote可取性、run/job URL与实际计数和缺口；Sol收到后再独立读回决定释放05。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
