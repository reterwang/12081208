04 测试返工接回唯一PR后的准确 head 只读CI核验

这是原04跟进链的只读后续，不是05开工。只有Sol已独立验收返工并将总PR分支快进到下述准确对象后才发送本单；你不再写任何源码或Git引用。保持默认Codex和原模型／effort／provider，不派其他Worker。

## 准确对象与上下文

- 正式仓库 `reterwang/12081208`，保留原origin `https://github.com/reterwang/automated-group-operations.git`，唯一PR <https://github.com/reterwang/12081208/pull/13>，总分支 `codex/group-reply-configuration-01-03`。
- 本单唯一准确head为 `2aebaac5dd6105eae9b7b732c87fda9a559ad932`，直接父提交 `d17ab3159c3dafeb1777edf5cf2b0a0a06259243`，仅测试文件 `tests/test_scrm_quote_echo_sequence.py` 的两个局部时钟函数改变（+10/-2）；生产、工作流和四个测试根未变。main仍为 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`，不合入、不换基线。
- 本机协调Run `run_d892ced028a8`；本次接续返工Dispatch `ctx_2cc9d947018e`，新Task／Dispatch按Orca实际回执。Worker端server Run如果为 `run_2e917e7d019c` 则分开记，不把两个Run混为一体。
- 旧d17的push run `48083715198` 是failure：Ubuntu workbench 921/0/0/0，Ubuntu core 1328/1/1/0，Windows workbench 921/0/0/0，Windows core 1329/0/1/0（passed/failed/skipped/cancelled）。旧本机协议338 passed/1 failed和旧CI失败均保留，不能反写为通过。新返工只稳定测试时钟，不能以其定向回归代替完整CI。

## 只读任务与停止条件

1. 在你现有laptop32独立工作树 `C:/Users/admin/orca/workspaces/automated-group-operations/moonjelly` 核实真实机器、自己的身份、HEAD为准确2aeb且干净，原源分支仍为 `codex/system-fields-variables-s03`。不checkout／switch／reset／clean、改用户配置、创建分支或推送。
2. 用机器自己的合法后台Git凭据无交互核实总分支和 `refs/pull/13/head` 均为完整2aeb；允许 `fetch --no-tags --no-write-fetch-head origin 2aebaac5dd6105eae9b7b732c87fda9a559ad932`。核实d17直接父关系与单测试文件差量，确认生产、CI和其他文件无改。对象／脏状态／身份不符即停止回报，不改身份或用未提交内容补齐。
3. 通过已有合法只读GitHub工具或将本机Git凭据仅放内存调用GitHub REST，禁止输出凭据／token／headers。核实PR open、未merged、head准确，记录与main冲突但不处理。当前head如无pull_request工作流，明确写未产生，不使用旧merge ref、旧CI或另一个SHA代算。
4. Sol已独立读回准确2aeb、`head_branch=codex/group-reply-configuration-01-03` 的 `Offline tests` push [48095153778](https://github.com/reterwang/12081208/actions/runs/48095153778) 为in_progress；等待该次集成push的四片全部结束。同SHA源分支push `48092264660`也已存在且仍in_progress，可单列辅助证据，不能漏报任何已观察到的失败或用辅助run掩盖总分支run的失败。若远端回执不同如实报告，不能自行触发。只对GitHub作有界只读查询，间隔至少60秒，总上限35分钟，完成／失败立即回报；不能重跑或取消工作流，不轮询消费Orca check／inbox，不操作终端、桌面或服务。
5. 读实际job日志（必要时run ZIP日志放本机临时目录），确认Ubuntu／Windows × workbench／core四片均检出准确2aeb，完整四根 `tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data` 均执行；每片报告passed／failed／skipped／cancelled及run／job URL。skip按实际日志或准确源码给出原因及证据限制，不能把workflow success写成0 skip。发现失败给准确测试／错误，不扩大修改或重跑；到时仍在运行只报实际状态。

本单不需要重复本地慢测试，不写仓库文件、分支、PR、运行配置或真实业务数据；不开始05，不合main、不部署、不重启、不真群外发或历史补发，不碰运行中的工作台／SCRM／调度器。日志只放机器自身临时目录，不提交原始日志或Orca mail。

最后按本次实际Task／Dispatch报告worker_done：真实机器、Run对照、准确head可取性、PR状态、总分支run四片真实结果／URL和skip缺口。即使核验工作完成且Task succeeded，CI失败或未完成也不得描述为验收成功；Sol收到后独立读回，准确门槛通过才释放05。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
