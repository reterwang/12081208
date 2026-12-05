# 首派脱敏证据：01与23

日期：2026-12-04 Asia/Shanghai。原始机器回执仅留本机，不提交仓库；本摘要不包含凭据、业务数据或完整会话正文。

- Sol：`orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`，实时`caller.live=true`；Orca `1.4.287`。
- 唯一Run：`run_9a35a14b3d78`；目标为工作台功能全量接通01–24，不是仅首批；25另授权。
- 唯一集成分支：`codex/workbench-feature-connectivity`；正式远端`https://github.com/reterwang/automated-group-operations.git`。
- 两票固定开工SHA：`582912bc620f471688fa1adbfbab32ab2487c848`，已push并`ls-remote`读回。主线基于`ecaabd2dd9bb18712d1f2544b09989631227795d`，原脏目录未复制或改动。

| 票 | environment / repoId | Task / Dispatch | 工作树 |
| --- | --- | --- | --- |
| 01 | laptop32 / `125b28b5-44c1-402d-a8b1-90fc79ae363a` / `50442dbd-a55f-4999-978b-ed3bb769c1a2` | `task_65d1f932e136` / `ctx_0887d0f6282d` | `C:/Users/admin/orca/workspaces/automated-group-operations/connectivity-01-runtime` |
| 23 | asus16 / `0f09929b-c61d-46a6-aaac-4068bf64518a` / `e085d02f-93c7-4f19-9a1f-d49b1c727ac7` | `task_6967578bb7ad` / `ctx_48dfd84a3a07` | `C:/Users/Administrator/orca/workspaces/automated-group-operations/connectivity-23-scrm` |

## 预检和启动

- 两机均重新核对environment配对项、setupState=ready、kind=git、hostId=local、后台身份、干净登记检出、精确SHA可fetch解析、隔离开发Python导入与Node版本、Git私库读取及获准开发分支dry-run push。没有实际创建预检分支，没有接触真实SCRM环境。
- 使用本机Run、对应`--on`环境、各机repoId、固定SHA、`--worktree new-top-level`、`--agent codex`、`--setup skip`、本机自足`--spec-file`。未传model/effort，未切换既有默认模型/provider。
- 两份启动命令均exit=0，返回ok=true、state=ready、stage=input_accepted、turnStart=observed、无residualResources。setup.requested/effective均skip；launch.requested/effective均codex，model/effort均null。
- 非消费式worker-show/read确认原Dispatch为live/working，实际Worker已执行工具。01已核对分支`connectivity-01-runtime`；23分支待明确交付。
- next均为Orca收到报告后自动唤醒，主控完成账本后结束当前回合；不建poll/watch，不消费式轮询check。

## 验收边界

当前仅完成启动和预检：01、23均执行中，尚无worker_done、Sol验收通过、功能集成或总PR。23当前27 passed只属于Worker基线输出。整票写锁保留；后续必须核对真实远端提交、完整diff/范围、行为与适用CI、串行集成复验及push，才可解锁接力。
