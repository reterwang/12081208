# 22 站内待办与飞书投递：本机完整接通

此票由当前 Codex Desktop 主控授予本机独立工作树执行。沿用 Run `run_9a35a14b3d78` 和唯一总 PR #10；不冒用原 Orca sender、不建重复 Run/PR。04已验收集成、push精确读回并释放全部锁；本票实际开工身份与基线如下，不将旧准备状态当现状。

## 基线、范围与边界

- 实际固定基线 `509369609df9869236d862853a59df024592fc9a`，含已独立验收的01/02/03/04/23及12隔离代码，主控已push并精确远端读回。工作树`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-22`，分支`codex/connectivity-local-22`，执行者`/root/running_adapter_audit`；本机续办不填造新的远程Task/Dispatch。早期预备c24基线由本条覆盖。
- 正式仓库 `https://github.com/reterwang/automated-group-operations.git`。只在主控创建的独立票工作树、票分支工作；原脏工作树保持保护，不复制或重置。
- 必读根 AGENTS、GLOSSARY、docs/agents/issue-tracker.md、docs/integrations.md、父 spec、issues/22-issue-notifications.md、decision-ci-waiver-2026-12-04.md。
- CI 经用户明确豁免：不触发、重跑或查询等待 Actions，未执行不记通过。适用提交带 `[skip ci]`。不改 workflow/全仓 Actions/分支保护/付费。
- 不部署、不合入main、不启用现有真实业务配置，不接触受管端口/正式库/密钥，不发真实飞书或群消息；正式权限和独立收件人验收仍单列25。

完整产品写锁预准仅：

```text
middle_platform/web/workbench/app.js
```

新增测试可写 `tests/test_workbench_connectivity_notifications.py`、`tests/test_workbench_notifications_ui.py`；既有 `tests/test_trade_notifications.py`、`tests/test_workbench_connectivity_runtime.py` 如有具体覆盖缺口可补测试，不扩大已有fixture职责。证据可写 `evidence/22-issue-notifications.md`。其它文件只读；发现公开API或状态缺口先给主控反例、最小扩锁，不另建runner或重复实现通知后台。

## 已核对的现有接线

- `server.create_app` 已构造 `FeishuIssueNotifier` 与 `IssueNotificationDispatcher`；正常full通知后台已由01实际测试，不因22重做队列。
- `notifications.py` 已有持久动作键、版本化待办、租约、并发claim、正式飞书token/message接口、`om_*`回执、有限退避、权限拒绝及未知不重发。
- `workbench_bridge.snapshot` 已返回 `notification_delivery` 和真实 `readiness.runtime`。`app.js` 的正常铃铛入口 `showNotifications()` 当前只消费站内标题/摘要/时间，不读投递动作。
- `tests/test_workbench_connectivity_runtime.py` 已覆盖合成SCRM持久回调产生异常、真实通知后台调用飞书替身、读回受理、恢复与重启防重，可复用正常构造，不直接seed问题冒充公开入口。
- 只读复核补充：该旧运行测试预构造了service，故本票须新增 `create_app(settings, trade_adapters=...)` 正常装配，只替换依赖transport的成功证据。飞书卡片已有`#issue=<id>`，当前app未解析该深链；铃铛把已按最新排序的通知反转后截30，取到最旧记录；modal开启时全局轮询暂停。这三处均可在同一app写锁内修正。

## 必须交付的完整行为

1. 正常通知弹窗展示最新站内通知及其关联待办/事项，能够从通知打开事项、从投递记录按`payload.issue_id + issue_version`追溯对应事项及版本。保留历史投递版本，不套用当前事项版本。接通既有飞书`#issue=<id>`深链，缺失/已处理事项也有准确读回；登录前后的正常路由保持。保持普通页面和connected入口，不造独立测试页。
2. 消费真实投递动作，区分排队、投递中、已受理、明确未提交、失败、待核和取消；同时显示原因、尝试次数、下次受控重试时间及原始安全回执。不能把API受理标为收件人可见/已读，也不能把缺凭据但有排队误读为正在发送。
3. 读回通知依赖、启用状态和后台是否实际运行，给出部署层修复指引。页面不编辑密钥/目的地、不代用户开通知；disabled/missing/stopped/failed都必须可解释。
4. 复用既有受控重试，明确仅“已证明未执行且契约允许”的有限自动重试；未知、占位中断、已提交不能出现重发按钮。不要为本票新增任意重试能力或用重复POST作状态查询。
5. 合成成功和故障都走已有公开业务入口、标准full、connected状态；验证关闭/缺配置/令牌失败/权限拒绝/超时不明/重启和并发防重。站内记录保留，关闭外部通知不影响待办可见。
6. 最终同一版本的实际Orca浏览器从正常通知铃铛看状态、展开安全回执、打开对应事项，覆盖至少受理、权限拒绝、未知和关闭的可见结果。纯Node假DOM或仅API不能替代该步。
7. 弹窗内提供只读刷新和上次快照/断连提示，按现有会话保护防止迟到响应进入另一身份；打开事项前关闭modal。读取不能提交通知或重复POST，不引入第二套轮询后台。

## 验证与交付

先用具体缺口红测，再实施最小UI改动。复用隔离Python与现有测试fixture，不触发真实模型/平台/通知。建议矩阵：

```text
python -m pytest -q -rs tests/test_workbench_connectivity_notifications.py tests/test_workbench_notifications_ui.py tests/test_trade_notifications.py
python -m pytest -q -rs tests/test_workbench_connectivity_runtime.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py
node --check middle_platform/web/workbench/app.js
git diff --check
```

实际Orca浏览器使用已核实工作区容器、票源码的独立回环服务器：本票新增用例采用不会被SCRM夹具清除的 `ORCA_CONNECTIVITY_NOTIFICATIONS_BROWSER=1`，容器用 `ORCA_BROWSER_WORKTREE=path:C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol`。先读当前browser指引；不focus、不抢前台、密码stdin、finally关闭测试页和fixture。不能使用会被fixture清除的 `SCRM_ORCA_BROWSER_WORKTREE`；已有独立SCRM组件浏览器开关仍只用于其原用例。

证据记录精确基线、最终完整SHA、产品diff、真实命令、首次失败与修正、passed/failed/skipped分列及正式依赖缺项。只在票分支commit `[skip ci]`，不改主控正式票/状态/PR；最终交主控独立验收、串行集成和push精确读回后才释放整票锁。不自行抢下一票。
