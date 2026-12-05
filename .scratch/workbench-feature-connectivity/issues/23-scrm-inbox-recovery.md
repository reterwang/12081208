# 23: SCRM 人工图文与断连恢复

**What to build:** 业务人员在企微 SCRM 原会话查看并人工回复图文，工作台断连仍可本地处理，恢复只补同步合规入站。

**Blocked by:** None (can start immediately).

Status: ready-for-agent

CI: 本轮经用户明确豁免，未执行/未通过不阻塞且不计通过；后续提交适用时加`[skip ci]`，必要独立审查和测试不减少。见[当前决定](../decision-ci-waiver-2026-12-04.md)。

Execution: 已验收集成（本次开发整票）；asus16 / task_6967578bb7ad / ctx_48dfd84a3a07；交付ad58e82a26ca8ac7237d01841a2d1cf920ce07db，集成9209516203de019dd4c0819e92e19aafcb017c58已复验/push读回，整票锁释放。25真实验收另计。

**规格覆盖：** US09、US39–40、US47–49；T03、T15–16、T18。

以下完成标记仅对应本次获准的正常SCRM代码/HTTP/UI及隔离依赖开发验收；生产通道、生产原生媒体及独立收件人未验证，不代表已在受管实例启用。

- [x] 复用已有正式会话/消息页，原文、图片、发言者、时间和可核实同群引用可查，按群草稿及企微/工作台双连接状态可用。
- [x] 正常页面人工发送文字和图片，后端校验当前会话、账号/绑定及授权，目标和实际提交结果可读；部分成功和不明不盲目重发。
- [x] 工作台断连期间 SCRM 本地收件和人工处理继续运行，原消息与待同步记录持久保存，组件保留独立运行和发布边界。
- [x] 恢复后以稳定事件标识、原时间和合规作用域交接入站，重投和重启去重；不补发人工回复，不续跑旧自动接待、主动运营或历史排队任务。
- [x] 隔离验证合成回调→原文/待同步保存→正常工作台持久入站→页面读回，构造断连/恢复并观察零恢复外发；仅向工作台直接注入不能替代交接验收。
- [x] 原会话人工文字/图片使用 SCRM 自己的界面验收，不复制工作台业务配置；发送能力及媒体真实契约缺失时明确相应功能未就绪。

## Comments

### 2026-12-04 Sol认领记录

- Run `run_9a35a14b3d78`；固定开工基线`582912bc620f471688fa1adbfbab32ab2487c848`，已在正式远端可拉取。
- asus16上原Worker：Task `task_6967578bb7ad` / Dispatch `ctx_48dfd84a3a07`；工作树`C:/Users/Administrator/orca/workspaces/automated-group-operations/connectivity-23-scrm`，分支待明确交付，不推断。
- launch为ready、turnStart=observed、setup=skip，沿用默认Codex，无model/effort覆盖；实际Worker已执行工具。27 passed仅为Worker当前基线输出，不是Sol整票验收，交付提交待完成。
- 完整允许写入集合见`../dispatch/23-scrm-inbox-recovery.md`；与01扩锁后仍互不相交，锁保留至Sol独立验收、集成、复验和push成功。

### 2026-12-04 Sol回复提交身份问题

- 原问题`msg_d83df1c3cee8`：首次commit因该Worker未配置Git作者被拒；本票暂存改动和原Worker继续保留，未重派。
- 实时读取本机既有Git身份及本程序历史，批准只在本次提交命令使用同一身份的`git -c`，不修改全局/系统配置。完整边界见`../dispatch/23-git-author-reply.md`。
- Worker报告最终浏览器/传输失败专项3 passed，暂记为自测，等待完整远端SHA、diff和独立验收；不勾选验收项。

### 2026-12-04 Sol独立交付验收

- 正式远端交付`refs/heads/connectivity-23-scrm@ad58e82a26ca8ac7237d01841a2d1cf920ce07db`已读回；实际分支已核实，完整diff/祖先/授锁范围通过。
- 标准/安全实现轴与规格轴分别审查无阻断；Sol同版独立覆盖168用例，初次1浏览器工具路由调用失败纠正后1 passed，无未闭环失败/跳过/取消；交付SHA适用CI四任务成功。完整证据见`../evidence/23-sol-acceptance.md`。
- 待Sol串行集成、产品树核对、相邻复验和push成功后再勾选本次开发验收。真实生产通道/原生媒体及独立收件人未验收，不把本票隔离结果当25完成。

### 2026-12-04 19:38 Sol集成复验并解锁

- 串行merge为`9209516203de019dd4c0819e92e19aafcb017c58`，产品树与独立验证SHA一致；相邻行为4 passed、25 deselected，JS/diff检查通过，正式开发分支push/远端精确读回成功。
- 本次开发整票已验收集成，写锁全部释放；唯一draft总PR #10持续承载01–24，未合main。剩余真实验证边界如上，不把“提交”当“送达”。
