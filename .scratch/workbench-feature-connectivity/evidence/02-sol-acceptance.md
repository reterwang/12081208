# 02：Sol独立验收与返工记录

日期：2026-12-04，Asia/Shanghai。阶段：首个交付版本存在一个已复现的P2，未验收、未集成、未释放整票锁；另有GitHub Actions外部计费阻塞。本文件不以Worker succeeded关闭工单。

## 固定版本与范围

- Run `run_9a35a14b3d78`；原Task `task_f3d369c223f7` / Dispatch `ctx_3434badd8a4c`；asus16，原分支`refs/heads/connectivity-02-pause-resume`。
- 正式远端读回及fetch均为`018499969cdaf89576f946d5c26b6204262502a0`；固定已验收产品基线`1f8d9d0a22f6d799051d645954b4d6351c1de90f`为祖先，完整11文件差异均在原整票锁和21:24单测试扩锁内，`git diff --check`通过。
- Worker自报最终扩围矩阵519 passed、0 failed、1按需SCRM浏览器skipped、0 cancelled；样本86 passed、Node语法/diff通过及隔离connected四层浏览器。自报与Sol独立结果分开，不以工作台浏览器冒充SCRM浏览器。
- Sol所有验证从0184999的`git archive`隔离快照执行，未使用Worker变动中的工作树或原脏目录。快照及机器私有输出仅留Git忽略的`runtime/connectivity-acceptance/`。

## Standards轴

完整固定差异按AGENTS、接入边界、GLOSSARY及派单/扩锁审查：0明确标准违规、0可操作异味发现。控制写入的业务库→管理库锁序、最终提交前状态/租约/控制复核、原生事务守卫和仅queued清理均未发现确定安全退化；未重排unknown/executing/submitted/confirmed或改动作键。未新增standalone脚本、内联注释或单字母变量。这是静态审查，不代表规格或行为全通过。

## Spec轴与Sol独立反例

发现1项P2：同群多账号时，暂停账号仍执行巡检分类并产生违规记录。依据02派单的精确账号作用域及已批准扩锁要求保留的“暂停时零分类、零记录、零发送”不变量。

根因：`workbench_runtime.py`的`_scope_controls`在未传账号时退回`_account(group)`；bridge对多账号群返回空字符串。`posting_check`在bridge的`action_allowed`中直接放行，posting自身`_group_allowed`又只传群，导致暂停账号没有被复核。

独立规格轴与Sol各自在固定快照、临时目录及socket/urllib全阻断下执行：

1. `PostingHarness.start()`，登记原账号和`other-account`在同一群的员工入站；
2. 既有HTTP控制暂停原账号；
3. 原账号新合法入站的合成违规事件，经正式`/internal/run`执行；
4. 实际读回新增一次classification、一条account_id为被暂停账号的violation记录、posting_check confirmed；message实际提交为零。

规格轴另用原生商品整改fixture复现分类和`publication_link_missing`记录；native守卫False、提交零。一般消息路径反例未复现穿透：暂停账号batch保持waiting，活动账号batch processed，唯一发送载荷对应活动账号。因此这是原暂停不变量/作用域回归，不虚称外发穿透，也不是20/21新巡检需求。

决定：交原Worker最小返工，仅为02作用域接缝增加`middle_platform/posting_compliance.py`产品锁；新反例放原已授02专项测试文件，原巡检测试锁不无限扩大。完整指令见`../dispatch/02-rework-account-patrol.md`。Sol不在集成分支代写功能补丁。

## 独立命令与真实结果

- 独立Python3.12.13在固定0184999快照运行三套main-switch样本回归：86 passed、0 failed/skipped/cancelled。测试环境清除真实业务覆盖，独立SCRM目录、DB和合成数据。
- Sol最初照搬asus16所需的`NODE_OPTIONS=--experimental-default-type=module`，但本机Node24.15.0已拒绝该环境选项，初次语法命令在解析源码前失败。清除此选项后，同一SHA的app.js/admin.js两份`node --check`均通过；不改产品或测试掩盖工具差异。
- 519项扩围矩阵已启动；确定P2后仅停止经过PID/命令行/解释器归属核验的本次矩阵进程，避免继续对需返工版本作无意义全量复验。该次没有最终统计，不声称519通过或把过程点数计作完成；记一次主动停止的命令运行，不伪造逐用例取消计数。修复版改用先专项再适用相邻回归。
- 本次未另启动旧交付版浏览器实例：已有确定P2需改产品SHA，不能沿用旧SHA浏览器关闭修复版。Worker的浏览器证据仍单列为自测。

## CI外部阻塞

精确0184999的push工作流`47345173687`（Offline tests）为completed/failure；Ubuntu/Windows × workbench/core四job均failure且无执行步骤。Windows workbench job `145082856154`的annotation明确job未启动，原因是账户近期付款失败或spending limit不足，需账户侧检查Billing & plans；日志对象不存在返回404。没有证据把这四个job记为产品断言失败，也不能记CI通过。

Sol只使用本机既有Git身份读取该仓库注释，凭据仅在进程内使用、未打印、写文件或跨机复制。Orca浏览器未登录GitHub而返回私库404，未触发新登录/权限；仅本次创建的浏览器tab已关闭。

不修改workflow、不禁用检查、不盲重跑受计费阻止的job、不处理付费设置。离线修复继续；CI门禁保留真实外部缺项，不能以本机通过替代。01/23此前已完成的CI结果不受此条混用。

## 当前结论

02原Worker返工已通过向原Dispatch发handoff唤醒，Orca返回delivery=reopened、followUpOf=`ctx_3434badd8a4c`；本次返工Task `task_16b5b8564b55` / Dispatch `ctx_d6a50445b603`，复用原asus16工作树和分支，state=ready。产品未集成，全部写锁保留。01–24仅01、23已验收集成；后续03/04等仍按完整图和共享整票锁等待。本票修复后再独立复核最终SHA、适用行为、浏览器和CI，main合并、受管部署及真实业务均未执行，25继续待另授权。
