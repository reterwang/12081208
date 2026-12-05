# 20 本机交付证据：逐群巡检、员工确认与计数

2026-12-05；执行者 `/root/followup_prepare`；独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-20`，分支 `codex/connectivity-local-20`，固定基线 `f47d613194c1f310b5b351a757f897fa120c75e2`。依完整派单本机执行，未使用 Orca；未提交、推送、查询或触发 CI、合并、部署、访问真实来源或外发。由主控固定候选并独立验收。

## 实现与边界

- 完整四维 route 持久保存巡检/提醒控制、白名单 epoch、独立启用代次/时间/操作者及 CAS 版本。两者默认关闭；确认、读取、重启不隐式启用；同值保存无副作用；关闭巡检同时关闭提醒，重开不恢复提醒。
- 员工确认保存当前 route epoch；撤群再启用须重新确认，即使员工集合未变。成员新入/重入仅使该成员待核，其它已确认成员保持身份。
- posting check 保留进程 activation，并冻结 route/epoch、巡检 activation、名册版本及 membership tenure。classifier 前后复核外部证据，最终短事务只读本地控制/白名单/名册；关闭、换代、撤群、重确认不能迟到新增违规、issue 或提醒。关闭控制不依赖名册/通道可读。
- 稳定 managed connected 实例仅巡检控制、名册和白名单六个具名公开读写入口绕开整轮 run lock；API 和 Remote 同步使用窄入口，独立认证 HTTP 会话保留登录、CSRF、origin、loopback 保护。legacy/synthetic 及其它操作沿原锁。
- 管理员正常员工页面可显式启停巡检；运营只读。记录页展示保存/有效状态、原因、起点与版本，零记录的获准群仍可筛选。计数沿原群、稳定成员及北京时间原消息日，重复来源与误报撤销沿原稳定记录语义。
- 提醒启用明确返回 `503 / patrol_native_correction_21_missing`，不改变保存状态；固定整改正文有预览。managed 提醒提交关闭，不以非空离线 channel、人工公告或全局发送替代 21 正式能力。
- `middle_platform/wecom_members.py` 为具名只读名册实现；`run_business.USER_CONFIG` 与 `--wecom-members-config-file` 显式装配。默认空配置不读来源。有限完整 route、loopback ExecCommand、positive client 及绝对 registry/runtime-state 路径全部显式指定；只读 SQLite、11035 身份前后核对、11040 完整分页/数量/去重、绑定再核、最多十秒缓存和失败清缓存。原 scratch 来源保持原样。
- 正式商品链接判据仍为既有显式 `posting_product_reader` 注入边界，未猜测 URL/opcode 或新增通用 provider；缺少正式名册/判据时准确未就绪。

## 真实红绿与最终验证

首个有意义的红例经正常 connected 前台请求，而非直调 bridge：原 `test_connected_reconfirmation_completes_before_classifier_and_prevents_late_finding` 在 classifier 闩阻塞时，员工 PUT 无法完成，`1 failed in 2.62s`。最终扩成 `test_connected_revocation_completes_before_classifier_and_prevents_late_finding[disable|reconfirm|whitelist_off]`：同时挂起正常 `/state` HTTP，让整轮服务/API/Remote 锁均被占用；三类公开变更及 GET 版本读回均在释放 classifier 前完成，释放后零新记录/issue/reminder。

运行 Python 为：

```text
C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/venv/Scripts/python.exe
```

最终必要回归，退出码 0，**175 passed in 36.13s**：

```text
python -m pytest -q tests/test_workbench_connectivity_patrol.py tests/test_workbench_posting_roster.py tests/test_workbench_posting_roster_ui.py tests/test_workbench_posting_counts_ui.py tests/test_wecom_members.py tests/test_run_business_roster.py tests/test_wecom_whitelist_enforcement.py tests/test_trade_group_patrol.py tests/test_workbench_connected_api.py::test_connected_writes_keep_login_csrf_origin_and_loopback_guards tests/test_workbench_remote.py::test_session_cookie_and_csrf_stay_inside_runtime tests/test_workbench_connectivity_pause_resume.py::test_connected_pause_and_resume_serialize_with_message_submission tests/test_workbench_connectivity_pause_resume.py::test_account_pause_uses_the_posting_event_account_in_a_shared_group
```

同候选实际 Chrome 完整闭环，退出码 0，**1 passed in 9.91s**：

```text
CONNECTIVITY_PATROL_BROWSER=1
python -m pytest -q tests/test_workbench_connectivity_patrol.py::test_persistent_scrm_callback_outbox_counts_and_normal_connected_false_positive --basetemp=runtime/patrol-browser-green
```

该例从标准 `create_backend(settings, trade_adapters=...)` 构造注入，连接正常前台；通过隔离持久 SCRM 消息/原生 outbox/重复回调、真实 classifier 消费和显式商品证据替身，验证两群独立、北京时间跨日 2+1、待核、正常页面误报处置后 1+1、原记录与原因/操作者/版本保留。Chrome 从正常员工/控制页面启用，确认 21 明确阻塞，读取零记录获准群筛选，并在正常 issue 页面提交误报及读回。源数据与服务均为测试自建随机回环地址/隔离文件；没有真实模型、群、账户或正式库访问。

绿色浏览器文件均在本独立树：

```text
runtime/patrol-browser-green/test_persistent_scrm_callback_0/patrol-browser-trace.zip
runtime/patrol-browser-green/test_persistent_scrm_callback_0/patrol-browser-final.png
runtime/patrol-browser-green/test_persistent_scrm_callback_0/patrol-browser-final.html
```

失败 trace 保留于 `runtime/patrol-browser-final/test_persistent_scrm_callback_0/patrol-browser-trace.zip`，未覆盖。首次 browser harness 发现 Windows socketpair 被回环 guard 拒绝，后续依次修正首次成员按钮、hash 页面状态刷新和 drawer 成功提示定位；这些失败不计通过。白名单旧 harness 的隐式开启假设曾产生 7P3F，仅改为显式启用并区分 managed 21 缺失，最终回归已绿。两个前端文件 `node --check` 通过；最终文件冻结前 `git diff --check` 通过。CI 豁免保持，未查询/触发/等待，不计通过。

## 留给 21 的确定接缝

- `GroupPostingCompliance.controls()` / `save_control(payload, operator)`；GET/PUT `/api/workbench/wecom-patrol-controls`。PUT 只接收 `route, expected_version, route_epoch, target, enabled`；GET 返回 `managed, routes, reminder_text`，每 route 含 epoch/version 和 patrol/reminders 的 saved/effective/activation/start/operator/blocked_by。
- `GroupPostingCompliance._gate_current(payload, event)` 校验冻结启用身份；`PostingRoster.identity_current(identity)` 只读取当前本地名册/epoch。进程 activation 继续独立保留，不可被持久 route UUID 替代。
- `decide` 的既有 API/bridge `run_lock` 未扩大豁免。21 如需改变误报/原生整改并发锁范围，先交主控决策，不自动外推本票六个入口。
- 当前 21 正式整改运输、真实名册授权、正式商品链接判据及真实接收人可见性均未验收。合成与浏览器成功仅证明本票隔离实现闭环，不表示正式启用。
