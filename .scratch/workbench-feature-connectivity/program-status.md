# 工作台功能全量接通 01–24：程序状态

Updated: 2026-12-04 Asia/Shanghai

## 恢复入口与授权

- Sol caller: `orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`，`caller.live=true`，Orca `1.4.287`。
- 本目标唯一 Run: `run_9a35a14b3d78`。从本 Run / 原 Dispatch / 原 Worker 继续；不复用历史发送 Run，不重复派发。
- 唯一协调/集成工作树: `C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`。
- 唯一集成分支: `codex/workbench-feature-connectivity`；总 PR 尚未创建，首个实际功能集成后建立唯一 draft PR。
- 唯一正式远端: `https://github.com/reterwang/automated-group-operations.git`。
- 初始 HEAD / origin/main / 实际远端 main: `0abb8671d355bef731d2a7fbc6d7c6c9beddefb5`，已用 `git ls-remote origin refs/heads/main` 核对。
- 首派前远端main变化：PR#9已于18:45合入`ecaabd2dd9bb18712d1f2544b09989631227795d`；Sol fetch核实并仅合入本开发集成分支，合并提交`55710404d19940e6af5390014a8b94527ae7d49b`，正重锁首派共享SHA。main未由本程序修改。
- 原工作树保持只读：`C:/Users/admin/Desktop/AI项目/自动化群运营系统`；禁止 reset/clean/switch、覆盖、批量 stage 或复制脏目录。
- 已授权：01–24 全部实施、整票派发/返工、离线合成数据验收、开发分支提交推送及唯一总 PR。
- 未授权：25、main 合并、受管部署、真实模型/通知/平台写入/真实群外发、真实收件人验收。新增能力不自动开启。

## 当前准备与派发

| 项目 | 实际状态 |
| --- | --- |
| 交接 brief | 已完整读取；完整任务图和自动唤醒推进合同生效 |
| 项目规则与 skills | 已完整读取本机/原目录根AGENTS、tracker、triage、domain、接入边界、GLOSSARY、implement-spec、to-tickets、tdd及当前Orca指引 |
| 正式工单 | 已完整审阅父规格、评审及25张草案；已发布issues/01–25，01–24 ready-for-agent、25 needs-info；历史草案原样保留 |
| 可共享基线 | 首次文档提交43de100055d73f34becb6fa303411b67b731d5e2已推送并读回；发现main前进后已合入正式main，正提交预检/来源更正后重锁首派SHA |
| laptop32 / asus16 | 实时environment配对可达，各自setup=ready/kind=git/hostId=local/repoId已核实，Codex已安装；后台身份/登录/精确SHA及Git权限待预检 |
| 01 / 23 | 尚未派发；无 Task / Dispatch，尚无实际写锁 |
| 验收结果 | 通过 0，失败 0，跳过 0，取消 0；尚无票完成 |

## 完整任务图与执行账本

只有“已验收集成”才满足下游依赖；Worker 自报 succeeded 不等于验收。锁等待仅为调度等待，不伪造业务依赖。每台机器默认一个活跃 Worker。

| 票 | 名称 | 业务前置 | 执行机 | 阶段 | Task / Dispatch / 提交 |
| --- | --- | --- | --- | --- | --- |
| 01 | runtime-readiness | 无 | laptop32 | 未开始，首批 | — |
| 02 | pause-resume | 无 | asus16 | 未开始 | — |
| 03 | effective-reply-text | 无 | asus16 | 未开始 | — |
| 04 | demand-lifecycle | 无 | laptop32 | 未开始，先审查原工作树可复用成果 | — |
| 05 | seller-intake | 无 | laptop32 | 未开始，先审查原工作树可复用成果 | — |
| 06 | image-recognition | 04,05 | laptop32 | 未开始，等前置验收 | — |
| 07 | platform-queries | 无 | laptop32 | 未开始 | — |
| 08 | group-product-evidence | 07 | laptop32 | 未开始，等前置验收 | — |
| 09 | membership-sync | 07 | laptop32 | 未开始，等前置验收 | — |
| 10 | sold-reconciliation | 05,08 | laptop32 | 未开始，等前置验收 | — |
| 11 | buyer-access | 07 | laptop32 | 未开始，等前置验收 | — |
| 12 | manual-group-notice | 无 | asus16 | 未开始 | — |
| 13 | manual-targeted-message | 07,12 | asus16 | 未开始，等前置验收 | — |
| 14 | first-lookup-quote | 01,03,04,08 | asus16 | 未开始，等前置验收 | — |
| 15 | matched-native-reply | 13,14 | asus16 | 未开始，等前置验收 | — |
| 16 | followup-auto-pause | 01,02,04,08,12 | laptop32 | 未开始，等前置验收 | — |
| 17 | cross-day-suggestions | 04,08 | laptop32 | 未开始，等前置验收 | — |
| 18 | same-day-arrivals | 15 | asus16 | 未开始，等前置验收 | — |
| 19 | new-seller-reminder | 03,05,08,14 | asus16 | 未开始，等前置验收 | — |
| 20 | patrol-counts | 无 | asus16 | 未开始 | — |
| 21 | native-correction | 15,20 | asus16 | 未开始，等前置验收 | — |
| 22 | issue-notifications | 无 | asus16 | 未开始 | — |
| 23 | scrm-inbox-recovery | 无 | asus16 | 未开始，首批 | — |
| 24 | full-regression-release | 01–23 | laptop32 唯一可写 Owner；asus16 只读证据协助 | 未开始，等全部前置验收 | — |
| 25 | managed-live-acceptance | 24 及独立授权 | local Sol | needs-info，未授权不执行 | — |

## 整票锁与调度合同

- 当前锁：无；01 / 23 的整票文件清单须预检后一次性获取。
- 01：工作台/中台运行、启动、状态及测试；不得改 SCRM 或交接结构/来源身份/recovery/原时间语义。
- 23：SCRM 组件及交接专项测试；不得写 01 的 workbench/backend/runner/UI。缺口交回 Sol，等锁释放及新 SHA 后继续同一票。
- 每票一次性取得完整 UI/API/bridge/执行/测试文件锁；新增文件先交 Sol 决定。
- Worker 完成仍保留锁，Sol 独立审查、集成、复验、推送之后才释放；正常返工交原 Worker。
- 每次回执/验收/集成/恢复先读本账本、处理整批回执、重算 01–24 全图 frontier 与锁，立即接力。
- 首批之后的无业务前置候选：02/03/04/05/07/12/20/22；依资源与全票锁选择，不能把 01+23 当整体完成。
- 派工后按 Orca 指引结束当前回合等待自动唤醒；不创建 poll/watch 脚本或消耗 check 信箱。等待不是停止程序。

## 外部阻塞与验收记录

目前尚未把任何能力判定为“正式依赖已就绪”。平台、图片、飞书、原生引用加 @ 的正式成功证据待各票核验；不能凭替身或未就绪显示关闭成功验收项。

### 2026-12-04 启动

- `orca status --environment local --json`：真实 caller 且 live。
- `orca orchestration run-current --environment local --json`：原为 null。
- `orca orchestration run-create --environment local --objective ... --json`：成功建立上述新 Run。
- `git status --short`：启动时干净；`git ls-remote origin refs/heads/main` 与 HEAD 一致。
- 下一步：完成 25 张票/父规格审阅与发布，选择性准备并推送干净基线，核实目标机后台身份及精确 SHA，首派 01 到 laptop32、23 到 asus16。

### 2026-12-04 正式票发布与原脏隔离

- 25张草案和父规格已逐票完整读完并发布；正式票删除过时的未授权草案阶段，25明确待授权。没有新建25个GitHub Issue。
- 现有集成分支启动时即为`codex/workbench-feature-connectivity`，无需切换/新建重复分支。
- 两机`host list`/`project setups`/`agent installed`成功，均选environment而非SSH；现有历史Worker会话仅done，未复用或触碰历史批次。
- 原脏改动只读审阅已识别卖货/多机型共享文件混改、旧专项脚手架隐藏依赖及SCRM本机只读模式风险。首批只提交授权文档和干净正式基线，不把任何旧实现或历史测试声明冒充已验收。
- 本机`gh`不在PATH，后续创建唯一PR时使用已授权可用的GitHub能力/已安装CLI；不影响当前Git基线推送和Worker派发。

### 2026-12-04 18:48 预检与主线漂移处理

- 两机均已从正式远端fetch精确文档基线43de100…并验证read/dry-run push；`git ls-remote origin refs/heads/codex/connectivity-preflight-*`为空，未实际创建预检分支。
- 原登记main检出较旧，不能在不checkout的预检中用工作树requirements路径；未切换/覆盖它。两机隔离开发venv缺cryptography，正按已提交依赖版本补齐cryptography==46.0.3、PyMySQL==1.1.1、openpyxl==3.1.5，不改真实SCRM环境。
- 实际main在首派前前进至ecaabd2…，已fetch审阅完整diff文件和docs/integrations、SCRM README的新增边界。与本程序文档无冲突，Sol决定纳入最新正式main；原脏目录不动，seller/model-options仍留待后续单票审阅复用。
- 首派前重新执行完整后台身份/Codex登录/依赖/精确SHA/权限预检，不用旧PREFLIGHT_OK冒充新证据。
