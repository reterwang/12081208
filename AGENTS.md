# Project Instructions

## Script Configuration

When creating or updating standalone scripts, especially batch/data-processing scripts, expose the main runtime parameters in a clearly named editable config block near the top of the file, such as `USER_CONFIG`. Include paths, model/API settings, concurrency, limits, filtering options, and dry-run/force flags when relevant. Command-line arguments should still be supported and should override the editable defaults.

## Codex Model Roles

- Sol owns requirements understanding, architecture and method design, task routing, and final acceptance, and remains accountable for the result.
- Terra executes tasks whose scope has been defined by Sol. If execution requires changing the approach or expanding scope, return the decision to Sol.
- Sol decides whether to use Terra based on task complexity: handle simple tasks directly and automatically delegate only suitable execution work to Terra.
- Prefer the smallest implementation that satisfies the request. Avoid over-design and over-development simply because a more capable model is in use; Sol must validate Luna's work before treating it as complete.

## Orca 分布式协作

仓库基线为公开 GitHub 主仓库 `https://github.com/reterwang/12081208.git`（旧名 `automated-group-operations`）。严禁向公开仓库提交凭据、真实群/商户数据、正式货盘、部署配置及本地回放等私密运行材料；`.scratch/`、数据库和运行快照默认保留在本机，提交前复核完整 Git 差异和跟踪文件。

- **分流**：用户明确指定的执行位置优先。Sol 在本机做轻量查询、文档、小修复，以及依赖本机桌面、未提交改动或不能共享的数据的任务；能独立验收并减轻本机负载的模块开发、长时间构建或回归，条件齐备时优先通过 Orca 派给 Terra。单个重任务可只派一台；每台默认一个 Worker，写入范围不重叠才并行。
- **共享基线**：只使用 `https://github.com/reterwang/12081208.git` 的 `origin/main`，每次派单固定一个实际存在的提交 SHA。各机独立检出，开发使用独立分支、工作树、端口和数据目录；不共享源码工作目录，也不把旧仓库历史或本地未提交改动同步到远端。验证默认用离线测试与合成数据；真群、正式货盘、凭据和运行中 SCRM 不交给 Worker，真实业务操作和部署须另行授权。

1. 从本机 Orca 管理的 Sol 会话派单，首次或版本变更先读 `orca skills get orchestration`。用 `orca host list --json` 选择 `laptop32` 或 `asus16` 的 `kind=environment` 配对项，而非同名 SSH 项。用 `orca project setups --environment <ID> --project github:reterwang/12081208 --json` 确认目标机有 `setupState=ready`、`hostId=local` 的 Git 登记和自己的 `repoId`，核对 Agent 登录及所需依赖。各机可用同一个 GitHub 账号，但须为各机实际执行 Git／`gh` 的后台身份单独授权。需要联网时，在实际 Worker 会话中验证所需权限；桌面浏览器已登录不能替代后台授权。条件不齐时能安全在本机完成就继续，否则报缺项；不复制凭据补齐。
2. 用 `orca orchestration run-current --environment local --json` 查 Run，同一目标复用，新目标用 `orca orchestration run-create --environment local --objective <目标> --json`。任务文件写明目标、基准 SHA、允许改动范围、验收命令、交付物和停止条件，仅引用执行机可访问且获准的资料。需要 GitHub 跟踪时，由 Sol 创建或复用已授权的 Issue 并把链接随任务派发；Issue 不触发自动认领。
3. 获准创建开发分支时，核对目标机上的 `<BASE_REF>` 解析到指定 SHA，再按下例派单。`--on` 只选工作机，Run 留在本机；`--spec-file` 由本机读取。Worker 开工前再次核对 SHA。

   ```text
   orca orchestration worker-start --environment local --run <RUN_ID> --on <ENV_ID> --worktree new-top-level --repo id:<REMOTE_REPO_ID> --base-branch <BASE_REF> --agent codex --setup skip --spec-file <LOCAL_SPEC_FILE> --json --full
   ```

   只读离线验证可将工作树参数改为 `--worktree path:<目标机独立检出路径>`，省略 `--repo`、`--base-branch` 和 `--setup`；先核对基准 SHA 和干净状态，不创建分支。默认不拉取；若任务明确验收拉取能力，只拉取指定 SHA，不更新本地引用。

4. 在对应 `.scratch/` 工单记录执行机和 Run／Task／Dispatch ID。回执不明时先核对 Orca 返回的恢复提示，有 Dispatch ID 时用 `orca orchestration worker-show --environment local --dispatch <DISPATCH_ID>` 核实，不盲目重派。获准交付 GitHub 的开发任务由 Worker 自测后推送独立分支、提交关联 Issue 的 PR；按 Orca 指引回报 `worker_done`，附 PR／补丁、提交 SHA、测试结果和阻塞。收到读信提示时用 `orca orchestration check --environment local --run <RUN_ID> --json`。Sol 核对实际改动和 CI，返工交回原 Worker 更新同一 PR；回写结果与下一步，合并和部署分别授权。

## 协调机与受管工作台

- **开发交付**：从远端 `main` 的已核对提交开发，经授权推送独立分支并通过 PR 交付。Sol 核对实际改动和 CI；合并、部署和真实链路验收各自授权。Orca Worker 不合入主线、不更新受管实例；创建工作树时跳过会启动工作台的初始化步骤。
- **联调验收**：协调机仅保留一套受管 `connected` 工作台。另获准更新时，Sol 从 `main` 的干净提交快照串行更新原实例，沿用已核对的固定端口和既有测试库；本机中台以绝对路径显式设置 `TRADE_DATA_DIR`。验收健康状态、关键页面和原有测试数据可读性；端口归属不明、库不存在或验收失败时停止，不换端口、不建空库。
- **隔离边界**：开发工作树和 Orca Worker 默认做离线检查；采用 README 的隔离演练时使用独立数据和端口，不视为受管联调。在用 SCRM／回调、生产数据和真实群不属于上述操作范围，须另行授权。涉及接入、登录或外发边界时，先读 [接入与数据边界](docs/integrations.md)。

## Agent skills

### Issue tracker

Track issues and specs as local Markdown files under `.scratch/<feature-slug>/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Use the five default canonical triage labels. See `docs/agents/triage-labels.md`.

### Domain docs

Use a single-context layout with root `GLOSSARY.md` and `docs/adr/`, read only when present. See `docs/agents/domain.md`.
