# 22 站内待办与飞书投递接通证据

日期：2026-12-05，Asia/Shanghai。此文件记录本票实现与隔离验收；协调机 Sol 仍负责独立复验、串行集成与解锁。

## 身份、基线与文件边界

- 本地直接子代理 `/root/running_adapter_audit`，独立工作树 `C:\Users\admin\orca\workspaces\自动化群运营系统\connectivity-local-22`，分支 `codex/connectivity-local-22`。
- 复用既有 Orca Run `run_9a35a14b3d78` 与唯一总 PR #10。本次本地续办没有新建 Task/Dispatch，没有使用历史远程派单身份。
- 固定开工基线：`509369609df9869236d862853a59df024592fc9a`。开工时 HEAD 与指定 SHA 一致，工作树干净。
- 产品与全部测试提交：`15954858f51ad0ac8395f088a3602c737a63d994`，消息带 `[skip ci]`。本文件为其后的文档交付，不改变产品或测试。
- 产品仅改 `middle_platform/web/workbench/app.js`；新增 `tests/test_workbench_connectivity_notifications.py`、`tests/test_workbench_notifications_ui.py`；另加本证据文件。没有修改后端、通知 dispatcher、runner、媒体或回调产品。
- 最终 app.js SHA-256：`A436D4F547383E083ECBE66E46B08C1716E9DD315F991C7DB20DCC4112F669AB`，与独立 reviewer 冻结核对结果相同。
- 按主控要求保留固定基线，不追逐后续仅 `.scratch/` 协调文档提交。不改原脏工作树、不写总集成树、不合入 main、不更新受管实例。
- CI 已由用户豁免。没有触发、重跑、查询或等待 Actions；未运行不计通过。

## 最终产品行为

1. 普通铃铛接通既有 `notification_delivery`。站内变化与飞书投递分别展示，共用最新优先排序；首次各 30 条，可只读展开历史。总览的最近三条通知使用相同排序，修正原来反转后取得最旧记录的问题。
2. 逐条显示排队、执行中、API 已受理、受阻、失败、待核与取消，保留原因、尝试次数、符合既有安全条件的下次受控重试时间。安全回执只展示持久 outcome 的既有字段，不虚构未保存的原始 HTTP 响应。
3. API 已受理明确标注未核实收件人可见或已读。执行中与未知不提供重发；全部通知阅读、展开、刷新和追溯均不提交投递动作，不增加 dispatcher 或轮询后台。
4. 飞书投递按 `payload.issue_id + issue_version` 关联待办。历史版本不套用当前版本；打开后显示当前待办版本、处理状态与通知历史版本来源。站内待办也能打开对应事项。
5. 既有卡片 `#issue=<id>` 深链在已登录、登录前后均可打开原事项。缺失事项有可读提示；关闭深链抽屉回到已渲染的待处理页。
6. 铃铛读取通知模块的部署开关、目的地与凭据依赖、后台心跳、停止、异常、过期和未观测状态。关闭或缺配置时，排队零尝试与缺项同时可见，指向部署管理员核对配置、权限与进程；前台不编辑私密配置或启用外部通知。
7. 弹窗内只读刷新，显示快照读取时间；断连时保留上次成功快照并标明后台状态待连接恢复后核对，历史 runtime 观测不能冒充当前运行状态。
8. 打开事项先关闭 modal。普通事项的两阶段读取共用会话与请求代际保护，换页、关闭、退出或后续读取后，旧成功或失败均不能打开抽屉或错误弹窗。同步收口原 record-detail、纠正冲突与 posting 409 刷新调用点对取消结果的处理。

## 标准 full 与持久回调来源

新增测试使用标准 `server.create_app(settings, trade_adapters={"clock": ...})`，保留真实 `TradeService`、`TradeRecognizer`、`SemanticTradeBackend`、`FeishuIssueNotifier`、`IssueNotificationDispatcher` 和业务/通知后台线程。没有预构造或直接 seed service、待办、通知动作，也没有调用私有 flush 冒充后台。

仅替换外部 HTTP transport，隔离平台与模型域为 `.invalid`。实际 Feishu notifier 的令牌与消息协议走合成 HTTP 响应；真实 socket connect 被阻断。connected 前台仍通过真实 RemoteRuntime、标准 API 与正常产品 JS 读回数据。

黄金来源额外复用现有 `wecom_workbench`、公开 `CallbackHandler` 和既有 SCRM bridge：

```text
合成公开回调
  -> SCRM messages.raw_json 与 pending source outbox
  -> 公开 connected 白名单配置后的既有 bridge deliver_once
  -> 标准 full /api/events 接收与持久批次
  -> 实际业务后台生成版本化待办
  -> 实际通知后台、Feishu notifier 与合成 HTTP transport
  -> connected 铃铛、原待办、原文、event、batch、版本与安全受理回执
```

黄金样本校验原始 callback JSON、outbox 原始事件与 accepted 回执、一次尝试、同一 `event_id`、原 batch、issue/version 和 `om_synthetic_notification`，不带 recovery 回放标记；SCRM 原外发账本为空，旧自动回复与商户需求旁路未调用。浏览器的 accepted 场景使用这一个持久来源，故障场景保留公开 `/api/events` 入口，不复制另一套 SCRM fixture。

行为矩阵覆盖外部通知关闭、目的地缺失、令牌失败三次有限自动尝试及 5/10 秒退避、权限拒绝、提交超时不明、已提交/未知/拒绝重启防重、两个标准 full 实例并发 claim、旧未执行队列启动取消，以及待办重新打开后两版历史动作保留。

## 有效红测与修正

- 通知首次用例在原铃铛缺投递回执、原列表取最旧记录时失败；随后补回执、最新排序、依赖观测、历史版本与深链。假 DOM 最初自身缺 `page.dataset` 的装配失败未计作产品红测。
- 新增弹窗刷新与身份切换用例时，缺少刷新 action 的两例失败；加入只读刷新及会话保护后通过。
- 独立 reviewer 复现普通通知点击后，读取未完成时换页，旧 404 重新打开错误 modal。永久反例首次为 `1 failed / 1 passed / 14 deselected`；在 `showMatter` 错误路径复用会话与代际守卫后通过。
- `showMatter(false)` 的消费者窄审又找到 posting 409 刷新分支读取空 `selected.detail`。永久反例先为 `1 failed / 20 deselected`，错误为 `Cannot read properties of null (reading 'detail')`；调用点加入取消返回保护后，最终 UI 全部通过。
- 第一轮真实浏览器为 `2 passed / 2 failed / 1 error / 16 deselected`，耗时 119.25 秒。accepted 被既有 SCRM fixture 的 DNS 门禁阻止本地服务器 bind；unknown 测试错误等待了非超时原因码。两项是验收装配错误：仅在绑定 `127.0.0.1:0` 时使用数值回环地址解析，保持真实网络门禁；改为核对实际 `feishu_transport_unconfirmed`。未因此改变产品。最终同一产品四态全通过。

## 已执行验证

使用的隔离解释器：

```text
C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/venv/Scripts/python.exe
```

| 验证 | passed | failed | skipped | 耗时与版本边界 |
| --- | ---: | ---: | ---: | --- |
| 最终核心：新通知接缝、全部通知 UI、既有通知后端 | 43 | 0 | 4 | 33.92 秒；产品与测试提交 15954858 |
| 实际 Orca 浏览器四态 | 4 | 0 | 0 | 150.82 秒；17 deselected；同一最终 app.js |
| 相邻 runtime/bridge/connected 与既有 UI | 111 | 0 | 0 | 57.30 秒；最终 posting 409 一行 guard 前，之后专属永久反例、完整 UI 与浏览器已通过；未重复此全组 |
| 独立 reviewer 取消/身份窄审 | 6 | 0 | 0 | 冻结 app.js SHA-256 相同；未冒充重复全部后端/浏览器 |

核心命令的四个 skip 仅为 opt-in 浏览器用例未选；上表浏览器单独显式启用后四个均执行通过，不以 skip 代替验收。

```text
python -m pytest -q -rs tests/test_workbench_connectivity_notifications.py tests/test_workbench_notifications_ui.py tests/test_trade_notifications.py

ORCA_CONNECTIVITY_NOTIFICATIONS_BROWSER=1
ORCA_BROWSER_WORKTREE=path:C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol
python -m pytest -q -rs tests/test_workbench_notifications_ui.py -k test_orca

python -m pytest -q -rs tests/test_workbench_connectivity_runtime.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_model_options_ui.py tests/test_workbench_posting_roster_ui.py tests/test_workbench_posting_counts_ui.py tests/test_workbench_group_whitelist_ui.py

node --check middle_platform/web/workbench/app.js
git diff --check
```

静态两项均 exit 0。实际浏览器先读当前 Orca CLI 及 browser reference；使用既有工作区容器、独立回环临时端口、正常登录与铃铛，不 focus、不切换可见页，密码通过 stdin。四态均展开安全回执、刷新、打开原事项与原文 event，展开链路核原 batch；accepted 额外通过既有卡片深链再核来源及关闭路由。全部用例 finally 关闭新测试页、停止独立服务器及业务/通知线程，未访问受管端口。

独立 reviewer `/root/review_04_final` 在冻结 app.js 字节上核了原迟到 404、深链关闭、issue 次段 subject 迟到、record-detail 取消、posting 409 取消和旧身份 401 迟到，六项通过；没有发现新增阻断，没有改文件。

## 正式验收保留项

- 本票仅证明隔离合成环境的标准装配、持久来源与前台接线。没有启用真实 Feishu 通知、访问真实应用凭据、权限、目的地或独立收件人，也没有发真实通知。
- `api_accepted=true` 仅表示合成 Feishu API 受理回执；`receiver_visible=false`、`read=false` 保留。正式应用权限、正式目的地、真人收件人可见与已读仍未验，属于单列的真实业务验收范围。
- 未部署、未合入 main、未改 `19483/19484/18082/18079`、正式数据或运行中的 SCRM。主控独立复验并串行集成后才释放本票 app.js 完整锁。
