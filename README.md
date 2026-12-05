# 自动化群运营系统

商户使用企微群沟通；运营使用一套商户运营工作台查看求购、核对查货结果及处理待办。SCRM 负责消息收发和技术回执；工作台后端负责识别、匹配、规则、状态及授权。这个仓库提供工作台前后端、对接契约、调度及部署模板，不打包 SCRM 运行时。

## 从干净检出启动

安装 Python 3.12。Windows PowerShell 下，在仓库根目录运行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe scripts/init_dev_credentials.py
.\.venv\Scripts\python.exe -m middle_platform.workbench --mode simulation
```

Linux / macOS 使用 `python3.12 -m venv .venv`，其余命令将解释器换为 `.venv/bin/python`。打开 `http://127.0.0.1:19480/`。用户名为 `admin` 和 `operator`，密码分别在本机 `runtime/secrets/workbench-admin.key` 和 `runtime/secrets/workbench-operator.key`，未预设密码，也不会覆盖现有文件。

本地演练使用内置样本，不连接企微、模型或正式货盘，不发送群消息。前端无需安装 Node 或构建；Node 24 仅供浏览器脚本测试和可选的 Autoloop 集成。

### 完整业务入口（独立 connected 进程）

在获准的隔离实例上，先用三个彼此独立的私有文件设置 `TRADE_API_KEY_FILE`（来源）、`TRADE_INTERNAL_KEY_FILE`（Worker）、`TRADE_OPERATOR_KEY_FILE`（connected 上游登录），并配置 `TRADE_SCOPE`。以下路径和端口均为独立实例示例，不能用来更新受管实例：

```powershell
python -m middle_platform.run_business --data-dir C:/isolated/trade-01 --port 19584 --version <commit>
python -m middle_platform.workbench --mode connected --data-dir C:/isolated/ui-01 --port 19583 --remote-url http://127.0.0.1:19584 --remote-username pilot-operator --remote-password-file C:/isolated/keys/trade-operator.key --admin-password-file C:/isolated/keys/ui-admin.key --operator-password-file C:/isolated/keys/ui-operator.key
```

- 只启动一个后端进程。未配置 Autoloop 时本进程轮询同一业务执行器；已配置则由现有 Autoloop 驱动 `/internal/run`，不再启动业务轮询。`TRADE_BACKGROUND_ENABLED=false` 时没有本地轮询、编排转发或通知线程；内部执行接口仍需专用凭据。部署封装也可使用 `TRADE_RUNTIME_MODE=full` 和 `TRADE_RUNTIME_VERSION`；默认 `legacy` 不改既有调度。
- 默认不发消息、不启动飞书或巡检提醒；保留已保存的策略、白名单、规则窗口与暂停。只有获准的 `TRADE_WECOM_GROUP_ROUTES_FILE` 可提供候选群；在 connected 页面确认白名单和所需规则。恢复与旧账本可读，但进程启动前的业务触发不会自动外发；新业务仍可引用经原门禁核实的旧原帖。不要把 SCRM 的本机只读专项入口接入完整模式。
- 「基础设置 → 实际执行状态」区分进程、适配器装载、配置开关、执行观测和回执；适配器存在不代表已验证权限或真实原生效果。隔离夹具使用 `TRADE_RUNTIME_SOURCE=synthetic`。样本求购、仅验收收件、历史运行保留均在各自原入口，不继承完整业务轮询。
- 部署侧通过已有环境配置接入经批准的平台、模型、普通消息、通知与 Autoloop；群名单、群货盘/原帖、卖家证据、原生通道等通过 `create_app(..., trade_adapters=...)` 装载既有业务契约。标准工厂已接 `ScrmWeComGroupChannel`，首查引用、匹配组合、同日到货、新卖家和商品帖整改分别核对独立用途、目标与持久回执；双端开关及对应提供方槽位默认关闭或未配置，缺项准确显示。合成受理不证明正式合同、用途权限或收件人可见，正式运输仍须独立核验。

## 并行开发

- 从远端 `main` 建立独立分支，例如 `git switch -c codex/your-topic`，通过 PR 合并。每个分支只做一个方向的改动。
- 并行启动时给每个检出单独的 `--port` 和 `--data-dir`；不要共享 SQLite、凭据或真实群接入配置。
- 前端资产在 `middle_platform/web/workbench/`，业务流程在 `middle_platform/business.py`，外部契约在 `middle_platform/contracts.py`，开发任务记在 `.scratch/`，统一术语见 [领域词汇](GLOSSARY.md)。
- 从仓库根目录运行 `python -m pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch`。GitHub Actions 对推送与 PR 自动运行 Linux、Windows 的离线测试；每个平台按 `-k workbench` 和 `-k "not workbench"` 拆成互补的两组，完整覆盖同一套测试并记录慢测耗时，每组限时 15 分钟。企微入站回归默认使用同仓的 [SCRM 组件](integrations/scrm106/README.md) 和合成回调；其他需外部源码的用例仍按需启用。离线测试不代表真实渠道验收。

## 接入与部署

- [接入与数据边界](docs/integrations.md)：connected 模式、企微入站、目录和库存样本、外部测试依赖。
- [本机工作台适配工具](.scratch/workbench-main-switch/README.md)：既有实例的管理员入口、群成员读取、样本求购引用、备份及预检，均须显式提供私有部署参数。
- [容器构建](deploy/README.md)：通过固定版本的外部 Autoloop 源码构建，仓库不包含其源码归档、密钥或镜像。
- `deploy/prepare.py` 的构建清单覆盖中台、工作台静态资源及构建文件，不包含 `integrations/scrm106/` 的源码、schema或资源。现有 Compose 仅编排 hub/trade，不能据此证明独立 connected 与SCRM已同版部署；完整业务入口、各用途配置和SCRM组件须分别核对实际版本与启动方式。
- [同版能力矩阵](.scratch/workbench-feature-connectivity/evidence/24-capability-matrix.md) 分别记录仓库接线、隔离配置/启用、本版执行结果及正式缺项；06图片业务仍阻塞，24结果以实际证据为准。[25真实验收模板](.scratch/workbench-feature-connectivity/evidence/25-live-acceptance-template.md) 只准备证据记录，不构成部署或真实操作授权。
- 真群原文、真实商户与账号标识、运行账本、完整业务货盘及模型凭据应存放在获准环境，不能随代码提交。本仓库的机型目录和库存文件都是合成样本，不能当作正式库存或授权证明。
