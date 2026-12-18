# 本地构建与容器联调

此目录只提供构建、配置和合成验收工具，不包含 AutoLoop 上游源码、服务密钥或生产数据。使用 Python 3.12 与 Git。仅实际运行容器验收或部署时需要 Docker Engine 和 Docker Compose v2。

## 准备构建上下文

另行准备有权使用的 [Agent AutoLoop 源码检出](https://github.com/KKKKhazix/agent-autoloop)，与本仓库分开存放。当前模板固定为 `c9ec4a187cab49627947e7e33db265ec143db3b8`。从本仓库根目录执行：

```powershell
python deploy/prepare.py --upstream-dir "<独立的 Agent AutoLoop 检出目录>" --dry-run
python deploy/prepare.py --upstream-dir "<独立的 Agent AutoLoop 检出目录>"
```

第一条只检查并列出文件，不产生归档或启动服务。第二条把固定上游提交与本仓库已提交或暂存的构建文件打包到忽略目录 `deploy/build-context/`，并记录文件哈希。暂存后才会纳入代码改动；未跟踪文件、仅在工作树修改的内容和符号链接不会进入构建上下文。需要重新生成时加 `--force`，工具只会替换内容完全未被改动的既有构建目录，而不会清理手动加入的文件。

## 合成验收

```powershell
python -m pytest -q tests deploy/test_prepare.py
python deploy/smoke.py --dry-run
python deploy/smoke.py --upstream-dir "<独立的 Agent AutoLoop 检出目录>"
```

前两条不运行 Docker。第三条会构建专用镜像，在独立的 Docker 项目中验证合成消息、定时处理和重复保护；模型、查货和发送均使用替身，外发关闭。构建镜像时 Docker 可能下载基础镜像和依赖。该脚本不接真实企微、SCRM、平台或模型，不是上线或真实消息验收。

## 可选：启动本地容器

完成构建上下文后，使用 PowerShell 在仓库根目录创建本地挂载目录并复制配置模板：

```powershell
New-Item -ItemType Directory -Force -Path "deploy/external-secrets", "runtime/catalog" | Out-Null
if (-not (Test-Path -LiteralPath "deploy/local.env")) {
    Copy-Item -LiteralPath "deploy/example.env" -Destination "deploy/local.env"
}
```

检查 `deploy/local.env` 后，才按需运行 `docker compose --env-file deploy/local.env -f deploy/compose.yaml up -d --build`。默认端口只监听本机回环，默认关闭外发与飞书；容器不会因为宿主目录写错而自动创建挂载目录。服务密钥由本地 AutoLoop 容器生成并存放在私有 Docker 卷。集成凭据只应挂载文件（容器内 `/run/external-secrets/`），不得把值写入脚本、提交或日志。此处仅给出操作步骤，未执行 Docker 启动、生产部署或真实联调。

## 可选：挂载获授权机型目录

离线演练可以用仓库自带的合成机型目录。认证识别不能把这份样本当作正式目录；如需正式目录，只从获准的工作簿生成本地文件：

```powershell
python -m pip install openpyxl
python deploy/build_phone_catalog.py --input-file "<获授权的工作簿.xlsx>" --sheet "<工作表名>"
```

默认输出到忽略目录 `runtime/catalog/`，不覆盖随仓库提供的合成样本。可先加 `--dry-run` 检查。平板工作簿同样使用这个导入器，但输出到独立文件，例如 `--output-file runtime/catalog/tablet_catalog.json --summary-file runtime/catalog/tablet_catalog_summary.json`；导入器会保留 `101` 手机和 `119` 平板类目，并修正部分工作簿错误的 worksheet dimension。直接运行 Python 中台时，将 `TRADE_PHONE_CATALOG_FILE` 和（如需平板）`TRADE_TABLET_CATALOG_FILE` 设置为生成文件的宿主机路径；使用 Compose 时在 `deploy/local.env` 显式设置 `TRADE_PHONE_CATALOG_FILE=/run/external-catalog/phone_catalog.json`、`TRADE_TABLET_CATALOG_FILE=/run/external-catalog/tablet_catalog.json`。中台先使用 parsePricingText 证据，返回为空、不可用或与原文不一致时再查对应本地目录；目录只确认机型，不代表库存，货盘仍由后续查询决定。可通过 `TRADE_EXTERNAL_CATALOG_DIR` 换用另一个已存在的获准目录，容器只读挂载。模型地址和凭据要另行配置；如启用沙盒，`TRADE_SANDBOX_MODEL_ALLOWED_URL` 必须与获准的模型地址一致。
