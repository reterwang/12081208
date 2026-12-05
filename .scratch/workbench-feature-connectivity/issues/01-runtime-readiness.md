# 01: 完整运行入口与真实能力状态

**What to build:** 从可复现的拟交付入口运行完整业务流程，让运营在正常页面看清实际执行版本、可用依赖、启用范围、暂停和最近执行，而不是只看到样本求购或配置布尔值。

**Blocked by:** None (can start immediately).

Status: ready-for-agent

CI: 本轮经用户明确豁免，未执行/未通过不阻塞且不计通过；后续提交适用时加`[skip ci]`，必要独立审查和测试不减少。见[当前决定](../decision-ci-waiver-2026-12-04.md)。

Execution: 已验收集成（本次开发整票）；laptop32 / task_65d1f932e136 / ctx_0887d0f6282d；交付741356a378009c89cc7f3fc7f65ddcb1a5fd67c5，集成1f8d9d0a22f6d799051d645954b4d6351c1de90f已复验/push读回，整票锁释放。25真实验收另计。详见 ../program-status.md。

**规格覆盖：** US01–08、US47–49；T01、T03、T18。

以下标记仅对应本次获准开发与合成数据验收；正式依赖、规则启用、受管部署和真实收件人验收分别记录，不以完整入口接线宣称全部功能已就绪。

- [x] 实施前核对基线、运行快照和未提交工作；将依赖本机私有覆盖脚本的必要启动语义纳入可复现交付，显式区分样本专项和完整业务模式。
- [x] 从正常启动和 connected 入站处理一条新求购及一项维护工作，实际执行批次、维护、刷新、跟进、派发、巡检、首查、到货、新卖家和通知中已具备条件的模块；单项缺依赖有原因且不吞掉其他模块。
- [x] 页面按模块读回配置存在、依赖可用、启用范围、实际运行/心跳和验证记录；显示版本、时间、合成/真实来源，样本专项不宣称全业务运行。
- [x] 启动不会重置已有等待、窗口、名单或暂停；新增能力默认不替用户开启；未生效业务字段隐藏或明确说明限制及部署归属。
- [x] 复用既有租约、事务和动作键，以重复入站、轮询与编排并发、重启验证同一动作不重复提交；历史、未知和中断任务不自动恢复发送。
- [x] 在隔离环境用正常入口、持久账本和受控依赖验证成功及缺项；各后续票提供的适配器接入同一入口，整体验收由24完成。

## Comments

### 2026-12-04 Sol认领记录

- Run `run_9a35a14b3d78`；固定开工基线`582912bc620f471688fa1adbfbab32ab2487c848`，已在正式远端可拉取。
- laptop32上原Worker：Task `task_65d1f932e136` / Dispatch `ctx_0887d0f6282d`；工作树`C:/Users/admin/orca/workspaces/automated-group-operations/connectivity-01-runtime`，实际分支`connectivity-01-runtime`。
- launch为ready、turnStart=observed、setup=skip，沿用默认Codex，无model/effort覆盖；实际Worker已执行工具，交付提交及Sol验收均待完成。
- 完整允许写入集合见`../dispatch/01-runtime-readiness.md`；锁持有至Sol独立验收、集成、复验和push成功，不因Worker自报完成释放。
- 19:09按原问题`msg_2e966a58a346`批准增加`middle_platform/wecom_group_outbound.py`单文件锁，仅full mode可选事务内门禁；默认/旧模式及全部既有安全校验保持。边界和行为测试见`../dispatch/01-scope-reply-outbound.md`。

### 2026-12-04 Sol回复提交身份问题

- 原问题`msg_728e8ee6884a`：01实际Worker缺Git author/committer，批准本次commit及必要merge仅命令级`git -c`沿用已核实Sol身份，不写任何Git配置。完整回复见`../dispatch/01-git-author-reply.md`。
- 当前集成文档tip为48adb626…；23产品正在独立验收，不以未集成分支作接力基线。若01交付前已有新产品集成SHA，按原合同同步并复验。

### 2026-12-04 Sol独立验收

- 正式远端精确交付741356a…已核对首派及23集成祖先、完整15文件diff和授锁范围；产品与Worker浏览器版b9954958…一致。
- 独立同版pytest297 passed、0 failed/skipped/cancelled；正常connected工作台浏览器读回版本/资产/真心跳及缺项；通知并发疑点经正式claim guard确定性反例撤销。适用CI四任务success。详见`../evidence/01-sol-acceptance.md`。
- 待串行集成、相邻复验和push读回后再勾选开发验收并释放整票锁；真实依赖/通道及25不在本票通过声明内。

### 2026-12-04 Sol集成复验并解锁

- 串行merge为`1f8d9d0a22f6d799051d645954b4d6351c1de90f`，无冲突；产品树与独立验证741356a…一致。相邻完整入口/SCRM恢复5 passed、29 deselected、0 failed/skipped/cancelled，正式开发分支push/精确读回成功。
- 至此开发整票验收通过、写锁释放；02从此固定已验收SHA接力，唯一draft总PR #10仍未合并。新集成CI单独跟踪。
