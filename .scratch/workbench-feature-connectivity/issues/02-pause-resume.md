# 02: 全层暂停与恢复

**What to build:** 运营从正常页面暂停和恢复事项、群、账号及全局，明确看到真正生效的控制层级和原因，紧急暂停后可以正常恢复。

**Blocked by:** None (can start immediately).

Status: ready-for-agent

Execution: 执行中；asus16 / task_f3d369c223f7 / ctx_3434badd8a4c；精确基线1f8d9d0a22f6d799051d645954b4d6351c1de90f预检通过，launch ready/turnStart observed，整票锁保留。派发及验收以 ../program-status.md 为准。

**规格覆盖：** US05、US08、US41–42、US48–49；T02、T04、T18。

- [ ] connected 页面提供全局恢复及其他既有层级的暂停/恢复，动作经桥接到后端并持久保存；读回当前原因、生效层级和可操作范围。
- [ ] 下级恢复、规则开启及策略保存不能解除上级暂停、部署禁用或既有范围限制；复用现有权限、版本冲突、CSRF和审计。
- [ ] 控制动作只改变适用的未来执行条件，不因恢复、重启或重新启用补发历史任务，也不恢复旧 SCRM 自动运营。
- [ ] 隔离测试从正常 UI/公开接口执行全部层级、嵌套约束和重启读回，并在实际动作边界观察阻止与恢复结果。
- [ ] 自动无回应暂停的直接恢复另由16交付，不能只用人工暂停/恢复按钮代替该业务状态。

## Comments

### 2026-12-04 Sol准备接力

- 01与23均独立验收集成、复验及push读回完成；02无业务前置，原01锁已释放。固定接力基线`1f8d9d0a22f6d799051d645954b4d6351c1de90f`已在实际asus16后台身份fetch解析，Git读/dry-run写、依赖、登记检出clean和默认provider预检通过。
- 完整UI/API/bridge/执行/测试写锁一次列于`../dispatch/02-pause-resume.md`，不拆前后端半票；Task/Dispatch和实际工作树在launch后记录。04/05/07是共享文件调度等待，不新增业务Blocked by。

### 2026-12-04 20:09 实际派发

- 原Run `run_9a35a14b3d78`，新本票Task `task_f3d369c223f7` / Dispatch `ctx_3434badd8a4c`，Orca创建工作树`C:/Users/Administrator/orca/workspaces/automated-group-operations/connectivity-02-pause-resume`。
- 精确开工基线1f8d9d0a…，launch ready/turnStart=observed、setup=skip、默认Codex且无model/effort覆盖。Git实际分支及HEAD由Worker开工读回，不能由工作树名推断。
- 本票全锁保持到Sol独立验收、串行集成、复验及push读回；Worker自报完成不关闭票或解锁。
