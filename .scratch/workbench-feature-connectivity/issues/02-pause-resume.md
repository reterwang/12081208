# 02: 全层暂停与恢复

**What to build:** 运营从正常页面暂停和恢复事项、群、账号及全局，明确看到真正生效的控制层级和原因，紧急暂停后可以正常恢复。

**Blocked by:** None (can start immediately).

Status: ready-for-agent

CI: 本轮经用户明确豁免，未执行/未通过不阻塞且不计通过；后续提交适用时加`[skip ci]`，必要独立审查和测试不减少。见[当前决定](../decision-ci-waiver-2026-12-04.md)。

Execution: 原Worker返工6af5b2c33051fa3fa50269fe9e949900948b2c1f已通过独立审查/反例、481项测试及同版四层浏览器，进入Sol串行集成和接缝复验；asus16 / task_16b5b8564b55 / ctx_d6a50445b603（followUpOf原ctx_3434badd8a4c）；push读回前整票锁保留。CI本轮经用户豁免，不等待计费；历史首交付P2和CI失败保留。派发及验收以 ../program-status.md 为准。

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

### 2026-12-04 21:24 最小测试扩锁

- 原Dispatch请求仅扩`tests/test_group_posting_compliance.py`。Sol核对基线用例确实期待恢复后立即发送暂停期旧提醒，与本票不补发硬约束冲突，批准仅更新同一activation的global/group/account参数化用例及必要命名；不改巡检产品，不接管20/21。
- 旧提醒实际提交零增量；恢复后新合法事件一次提交，重复入站/运行不再发送；保留暂停期原断言和重启不重放反例，精确路由、权限、计数和去重不弱化。决定正文见`../dispatch/02-scope-reply-posting-test.md`。
- Worker自报额外巡检回归25 passed、3 failed（同一旧预期的三个参数），规定矩阵491 passed、1按需浏览器跳过、样本86 passed及工作台浏览器通过；均未独立验收，未提交推送。须保留首次失败和修正后整文件及相邻回归结果。
- 原问题已一次回复成功，回复消息`msg_b99c1bd996c4`；继续原Task/Dispatch/Worker，未重派。只读独立审查同意最小扩锁，强调阳性载荷必须确指新事件，不能仅靠发送总数判断。

### 2026-12-04 21:47 首交付独立审查与最小返工

- 正式远端读回0184999完整SHA和固定基线祖先、完整11文件diff/范围及diff检查通过；Worker自报519 passed、1个SCRM按需浏览器skipped，样本86 passed。Sol独立样本86 passed；Node选项不兼容纠正后两份语法通过，所有初次结果分报。
- Standards轴0阻断，Spec轴1个确定P2且Sol已独立复现：同群多账号时，暂停账号仍新增巡检分类与违规记录。最终普通/原生提交仍为零，不虚称外发穿透；一般消息的跨账号隔离阳性正确。证据见`../evidence/02-sol-acceptance.md`。
- 不接纳、不集成、不解锁。交原Dispatch最小返工，批准仅增加`middle_platform/posting_compliance.py`产品锁来修复02作用域传递/复核；新回归放原已授02专项，旧巡检测试仍仅原批准用例。不改20/21规则。完整指令`../dispatch/02-rework-account-patrol.md`。
- 精确交付SHA的CI run47345173687四job均failure且无步骤；已核实一项annotation为账户付款/spending limit导致job未启动，属于真实外部验证阻塞，非已执行产品测试失败。不改workflow或付费设置，修复与离线验证继续。
- 21:47向原`ctx_3434badd8a4c`发送handoff一次成功，Orca返回delivery=reopened、followUpOf原Dispatch；当前返工Task `task_16b5b8564b55` / Dispatch `ctx_d6a50445b603`，复用原asus16工作树/Worker/分支，state=ready。不是新票、替代机器或重复Run；后续问题按当前返工attempt处理。
