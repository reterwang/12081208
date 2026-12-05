# 12 人工群公告与真实适配器回执

- 执行机：asus16 / `0f09929b-c61d-46a6-aaac-4068bf64518a`；Run `run_9a35a14b3d78`；Task `task_fb3e1b0822ba`；Dispatch `ctx_8bd690023f82`。
- 开工：`a612d989ebcd786315b69a352ff78c676e125db9`，已验收产品祖先 `41f96bdbb0dde9cec9cf5a73b24eb3c9428138e8`。开工前工作树干净，官方私有 origin 后台读成功；仅本分支 `refs/heads/manual-group-notice-adapter` 获写授权，命令级证书校验开启的 OpenSSL 读及 dry-run 写成功。Codex CLI `0.172.0` 在实际 Worker 执行，未传 model/effort 或更换路由。
- 产品与验证版本：`0b83f9e5d450c11d4fffa5dd69dcd2a3a56670c8`。交付为该 SHA 加本证据的直属文档提交。已取集成 tip `d618ba022e093f6e0a867f163e2cb14b49533684`，从基线到该 tip 仅主控文档，未合入、未追写总 PR。

## 完整改动

`git diff a612d989ebcd786315b69a352ff78c676e125db9..0b83f9e5d450c11d4fffa5dd69dcd2a3a56670c8` 覆盖交付全部产品、测试及说明改动；完整交付 diff 还增加本证据。

- 中台：`middle_platform/config.py`、`middle_platform/workbench_group_send.py`、`middle_platform/workbench_bridge.py`、`middle_platform/web/workbench/admin.js`。
- SCRM：`integrations/scrm106/wecom_customer_service_demo.py`、新增 `integrations/scrm106/scrm_manual_group_send.py`。
- 测试：新增 `tests/test_scrm_manual_group_send.py`、`tests/test_workbench_connectivity_manual_notice.py`；既有离线契约测试不改。
- 说明：`docs/integrations.md`、`integrations/scrm106/README.md`。API/remote、既有整改执行器、原生自动运输、事件结构、工作流均未改。

## 验证过程

- 开工红测 `python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_connectivity_manual_notice.py`：2 failed；受管 SCRM 人工路径返回 `404 not_found`（应为独立开关禁用），中台无人工公告开关而无法构造同一版本的配置。接入和相关测试完成后，两项均通过。
- 迭代专项首次 `python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_group_send.py`：35 passed、2 failed；修正测试时钟应推进注入对象而非替换已捕获引用，以及测试二次探针应复用原执行器探针签名。早期 connected 测试的网络隔离 fixture 错拒绝 `127.0.0.1:0` 本地绑定；改为放行动态端口绑定与三个已分配端口，并保留其余地址禁止。随后空账本测试发现自动策略修改自身留有维护记录，断言改为对比人工操作前后动作账本；没有放宽外发断言。
- 回归用该机独立 Python `3.12.13`（`%LOCALAPPDATA%/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe`）及 Node `24.22.3`。过程先清 SCRM / WeCom / Trade / Middle Platform / Autoloop / Q13 / 工作台及 `NODE_OPTIONS` 覆盖，组件回归另用独立临时 SCRM base、DB 与空 env。例外网络仅访问用例自建的回环实例，未启动默认服务，不访问受管端口、正式凭据或真实业务数据。

以下为最终产品 SHA 一套结果；重复运行不累加。共 643 passed、0 failed、0 skipped、0 cancelled。

| 命令 | Passed | Failed | Skipped | Cancelled |
| --- | ---: | ---: | ---: | ---: |
| `python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_connectivity_manual_notice.py tests/test_workbench_group_send.py` | 47 | 0 | 0 | 0 |
| `python -m pytest -q -rs tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_remote.py tests/test_middle_platform_api.py tests/test_scrm_trade_inbox.py tests/test_wecom_workbench_ingress.py` | 256 | 0 | 0 | 0 |
| `python -m pytest -q -rs tests/test_workbench_connectivity_runtime.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_workbench_end_to_end.py` | 45 | 0 | 0 | 0 |
| `python -m pytest -q -rs tests/test_workbench_wecom_group_whitelist.py tests/test_wecom_whitelist_enforcement.py tests/test_workbench_group_whitelist_ui.py tests/test_workbench_posting_roster_ui.py .scratch/workbench-main-switch/test_local_admin_ui.py` | 43 | 0 | 0 | 0 |
| `python -m pytest -q -rs tests/test_scrm_local_test_quote.py tests/test_wecom_test_purchase_quote.py tests/test_group_posting_compliance.py tests/test_wecom_patrol_native_contract.py` | 161 | 0 | 0 | 0 |
| `python -m pytest -q -rs integrations/scrm106/test_scrm_binding_router.py integrations/scrm106/test_scrm_outbound_echo.py integrations/scrm106/test_scrm_source_release.py integrations/scrm106/test_wecom_customer_service_ui.py integrations/scrm106/test_trade_inbox_legacy.py integrations/scrm106/test_scrm_message_media.py` | 91 | 0 | 0 | 0 |

`node --check middle_platform/web/workbench/admin.js` 及 `git diff --check a612d989ebcd786315b69a352ff78c676e125db9..HEAD` 通过。原有整改专用 executor 路径由 posting compliance 与 native contract 用例覆盖；只读样本报价和租约回归在各自既有用例中覆盖。

## Orca 浏览器

- Orca `1.4.284`、产品 SHA `0b83f9e5d450c11d4fffa5dd69dcd2a3a56670c8`，两条浏览器测试以 `SCRM_ORCA_BROWSER_TEST=1` 实际运行：本票正常 connected 公告与 23 独立 SCRM 原会话恢复均通过。使用独立页、无 focus，密码 stdin，浏览器子进程清除 `ORCA_ENVIRONMENT` / `ORCA_PAIRING_CODE`，最后只关闭自己的 tab。
- 正常入口 `/ui#accounts` →「人工群消息」→ 读取并选中「合成公告授权群」→ 填正文 →「提交群公告」。实际 HTTP 链路经过 connected API / remote / bridge，再访问独立回环 `POST /v1/channel/wecom-manual-group-notice`。最终 Weiling 命令调用边界观察到 `11029`、`client_id=73`、`bound_only=true`、参数仅 `conversation_id=R:fixture-trade-group` 及 `content=合成测试：明天上午正常营业`；无 @、引用、商户或求购字段。
- 页面显示「已提交 · 未核实送达」，展开「原始通道结果（脱敏）」读到合成回包 `{"fixture_contract":"test-only-11029-v1","type":11029,"client":73,"conversation_id":"R:fixture-trade-group","decision":"submitted","message_id":"fixture-vendor-id"}`。重复点击、刷新并读取在第一次提交后不增发；另建不同公告后，`{"code":200,"success":true}` 显示无法确认提交而不是成功，SCRM 禁发后刷新显示实际禁发理由。整个浏览器用例合计恰好两次独立 POST、两次命令调用。

## 正式能力边界

- 基线仓内 `11029` 证据为 `integrations/scrm106/wecom_customer_service_demo.py` 既有普通群文字命令形状及隔离测试，不存在经核实的提供方回包、授予权限或送达契约。本票隔离判定器只由测试注入并且要求精确命令、client 和群；生产不加载合成判定器。生产即使打开配套开关也不会将未核实契约显示为可发，仍缺 `11029` 原始供应方响应和可核实的接受/拒绝判定、独立机器授权与正式路由证据。真实提交及独立收件人可见性留 25，未接触真实通道，不记为正式验收通过。
- 同键不可改变正文、路由或操作者；占位中断及不明结果保留原请求，不重发、不换键补发。补查仅对已存在的中台记录按原键发只读 SCRM GET；对不存在的 SCRM 键不建发送表、不调用 `11029`。明确的未提交/拒绝分别保留，不提供未经契约授权的重试操作。
- 本票仅开发交付，未合并总 PR、未部署。CI 经用户豁免，未主动触发、重跑或等待，不计为通过。
