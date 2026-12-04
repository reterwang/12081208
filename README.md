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

## 并行开发

- 从远端 `main` 建立独立分支，例如 `git switch -c codex/your-topic`，通过 PR 合并。每个分支只做一个方向的改动。
- 并行启动时给每个检出单独的 `--port` 和 `--data-dir`；不要共享 SQLite、凭据或真实群接入配置。
- 前端资产在 `middle_platform/web/workbench/`，业务流程在 `middle_platform/business.py`，外部契约在 `middle_platform/contracts.py`，开发任务记在 `.scratch/`，统一术语见 [领域词汇](GLOSSARY.md)。
- 从仓库根目录运行 `python -m pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch`。GitHub Actions 对推送与 PR 自动运行 Linux、Windows 的离线测试；每个平台按 `-k workbench` 和 `-k "not workbench"` 拆成互补的两组，完整覆盖同一套测试并记录慢测耗时，每组限时 15 分钟。企微入站回归默认使用同仓的 [SCRM 组件](integrations/scrm106/README.md) 和合成回调；其他需外部源码的用例仍按需启用。离线测试不代表真实渠道验收。

## 接入与部署

- [接入与数据边界](docs/integrations.md)：connected 模式、企微入站、目录和库存样本、外部测试依赖。
- [本机工作台适配工具](.scratch/workbench-main-switch/README.md)：既有实例的管理员入口、群成员读取、样本求购引用、备份及预检，均须显式提供私有部署参数。
- [容器构建](deploy/README.md)：通过固定版本的外部 Autoloop 源码构建，仓库不包含其源码归档、密钥或镜像。
- 真群原文、真实商户与账号标识、运行账本、完整业务货盘及模型凭据应存放在获准环境，不能随代码提交。本仓库的机型目录和库存文件都是合成样本，不能当作正式库存或授权证明。
