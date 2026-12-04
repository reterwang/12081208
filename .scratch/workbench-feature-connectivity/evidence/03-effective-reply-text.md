# 03 有效文案到实际正文：Terra 验证

- 执行机 `asus16`，Run `run_9a35a14b3d78`，Task `task_5e52001a0c72`，Dispatch `ctx_21fa2e95e77a`。开工为干净 `houndshark`，完整基线 `ed4289e54f690e996c2328b3fb641882c957e5fd`；交付前 Git 第二次核对同一工作树已显示 `feat-03-effective-copy`，HEAD 未变，以该独立开发 ref 交付。后台 `git ls-remote` 从唯一正式私库读回固定 SHA 对应总集成 ref。交付前 `git fetch --no-tags origin refs/heads/codex/workbench-feature-connectivity` 读回 `a04f027b1f58c84b90c43b7da697e5f9369a71ae`，相对固定基线只有派单/账本/证据等主控文档，不合入产品分支。
- 项目隔离 Python `3.12.13`，`pip check` 通过，依赖与项目的 Flask/Pytest 栈一致。实际默认 Codex/Magpie 工作会话可用，仅读 provider/model 选择，未改路由、未读或复制真实业务凭据；不调用业务模型。Orca 未安装 `tdd` 技能，按本票要求先写并运行实际提交反例，再改产品。
- 旧全局两字段按原版本读出并补默认新卖家文案，旧完整分群正文按原字符串读取为覆盖（含恰等旧默认），不用空白推断继承。旧分群请求只适用于尚未按新协议保存的群；新协议切换后无版本旧写返回 409。版本化分群按群版本、以及涉及继承时的全局版本比较；写入和审计不触发启用或执行。
- `WeComGroupRules.effective_reply_text()` 与 `render_reply_text()` 是首查、到货、新卖家的共享接缝；实际样本决策记录和提交校核使用同一解析、渲染和元数据。`reply_text` 单列分支、来源、群版本及适用全局版本，原 JSON/CSV 库存 `source` 不变。配置修改发生在决定与提交之间时，保留原动作键，记录 `test_quote_preview_changed`，不提交、不补发。首次正式查货、到货、新卖家运输验收仍分别属于 14/18/19。

## 离线回归与首错

- 首次反例：`pytest -q .scratch/workbench-main-switch/test_local_reply_backend.py -k configuration_changes` 为 `2 failed, 31 deselected`，因为正常设置接口拒绝第三种文案（HTTP 400），记录尚不能到达实际提交。实现后为 `2 passed, 31 deselected`；再加真实决策后改配置的动作键/零提交用例。专项文件覆盖旧库、两群、三个分支、版本冲突、非法文案和共享新卖家渲染，共 `9 passed`。
- 第一轮混用 PATH 上 Node `20.18.0`，裸 `node --check` 及 4 项既有 JS smoke 将 ES module 误判为 CommonJS；另有一项桥接契约旧断言只允许原两个字段。改用该机已有 Node `24.22.3` 并更新桥接断言（保留旧客户端两字段写入兼容）。首先探测 `fastapi` 失败不代表依赖缺失，此项目使用 Flask，未安装或改动依赖。
- 配置、桥接、权限和 remote 套件：`263 passed, 0 failed, 0 skipped`；本地 JSON 样本及启动/页面回归：`106 passed, 0 failed, 0 skipped`；首查、到货、新卖家、暂停、运行时、SCRM 恢复和端到端：`138 passed, 0 failed, 1 skipped`（`test_workbench_connectivity_scrm_recovery.py:15` 的独立 SCRM 浏览器按需用例）。最终四组 pytest 共 `516 passed, 0 failed, 1 skipped, 0 cancelled`。两个 `node --check` 和 `git diff --check` 通过。

```powershell
Get-ChildItem Env: | Where-Object Name -Match 'SCRM|WECOM|TRADE|MIDDLE_PLATFORM|AUTOLOOP|Q13|WORKBENCH' | ForEach-Object { Remove-Item -LiteralPath ('Env:' + $_.Name) }
$env:Path = (Join-Path $env:LOCALAPPDATA 'OrcaDevTools/node-v24.22.3-win-x64') + ';' + $env:Path
$python = Join-Path $env:LOCALAPPDATA 'OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe'
& $python -m pytest -q tests/test_workbench_connectivity_reply_text.py
& $python -m pytest -q -rs tests/test_wecom_inventory_reply.py tests/test_workbench_wecom_reply.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_remote.py
& $python -m pytest -q -rs .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_main_backend.py .scratch/workbench-main-switch/test_local_admin_ui.py
& $python -m pytest -q -rs tests/test_wecom_test_purchase_quote.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_runtime.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_workbench_end_to_end.py
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```

## 同版 Connected 浏览器与实际样本正文

- 依据 `orca skills get orca-cli --reference references/browser.md`，使用 Orca `1.4.284` / Electron `45.4.1` / Chromium `156.0.8078.100`。浏览器调用前清理 `ORCA_ENVIRONMENT` / `ORCA_PAIRING_CODE`；标签页不 focus，`orca fill --value-stdin` 提供合成密码。复用 `ReplyHarness` 与其独立临时数据，Werkzeug 回环 connected UI `6759` → 原工作台 HTTP 桥 `6758`；通过 `orca tab create`、`snapshot --selector`、`fill`、`click`、`select`、`wait` 实际操作正常自动化策略页面。`orca eval` 只读浏览器标识和冲突后 textarea `.value`。产品文件 diff 指纹（`git diff --no-ext-diff -- <以下六个产品文件> | git hash-object --stdin`）为 `fb94c461e6b50b10d5c5ce8192b21b7ef0eb1f05`。
- UI 正常登录后保存全局有匹配、无匹配、新卖家文案，桥接返回 200、全局 v1，零提交。群页面保存三份覆盖，群 v2，零提交；新合法 matched 求购 `browser-matched-override` 实际捕获正文包含「分群浏览器覆盖文案」，与持久预览逐字相同且为原生引用该消息。库存来源 `sample-miniapp-json`、固定声明、三件样本商品和原消息 ID 均保持。
- UI 将三分支明确切回继承后保存，群 v3，没有多发。另一条合法 empty 求购 `browser-empty-inherited` 实际捕获正文包含「全局无匹配」、无裸占位符，等于留档预览，文案来源为全局 v1；两条样本回执为 `submitted`，不是已送达。刷新规则页面读回新触发事件与预览；保存、刷新和重复操作都没有额外提交。
- 两标签页验证全局与群版本冲突经正常 connected API 和桥接分别返回 409；界面显示冲突，另一个标签页的草稿值分别仍为「陈旧全局草稿仍保留。」和「陈旧分群草稿仍保留。」。刷新群规则读回新版本，最终持久群 v4、全局 v2，已配置的群新卖家覆盖正确，其余分支继承全局，累计恰好两条隔离通道提交。重启后的读回与不重放由专项和样本回归验证。
- 浏览器业务断言全部完成、两个标签页关闭且回环服务关闭；首次结束时 Windows 异步 SQLite 句柄导致 Python 临时目录自动清理报 `WinError 32`，与业务验收区分，该合成临时目录仍在。没有使用任何受管端口或读取正式数据。SCRM 独立会话浏览器验证未执行；03 的 connected 页面不替代 SCRM 验证。真实平台、正式运输和收件人可见性均未验收；25 仍待另行授权。

## 完整改动清单

- 产品：`middle_platform/wecom_inventory_reply.py`、`middle_platform/wecom_group_rules.py`、`middle_platform/workbench_runtime.py`、`middle_platform/web/workbench/admin.js`、`middle_platform/web/workbench/app.js`、`.scratch/workbench-main-switch/sample_inventory.py`。
- 验证：`tests/test_workbench_connectivity_reply_text.py`、`tests/test_workbench_bridge.py`、`.scratch/workbench-main-switch/test_local_reply_backend.py`；证据为本文。CI 本轮经用户明确豁免，未执行，不计通过；不触发、不等待 Actions。
