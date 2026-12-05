# 21 本机商品帖原生整改提醒实施证据

- 授权：用户明确不用 Orca，本机直接执行；强阻塞独立保留，不阻断其余工作。未调用 Orca、CI、真实群、真实模型、真实平台或通知，未更新受管实例。
- 固定开发基线：`70de08c8aa10bd645fdda097b3fbc9cb23dc387c`（20 已验收集成）。独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-21`，分支 `codex/connectivity-local-21`。执行者不 commit/push，由主控冻结候选后独立验收。
- 范围：授权 13 个产品路径、两个新 21 专项、两个具名相邻 native 合同文件、两份接入说明及本证据。posting_roster/business/workbench_runtime/store/whitelist、20 专项与其他测试只读。

## 最终行为

标准 full 工厂将同一具名 native channel 交给 group 与 posting。`posting_publication_correction` 有中台独立默认关闭 flag、SCRM 独立默认关闭 flag 和四个默认 None 槽；普通发送开关关闭、无业务商户映射、违规帖不可推荐时仍可按独立许可整改。只处理两个确定商品违规，一条动作包含固定正文「老板，这条商品帖不满足我们的要求，请重新发送。」、原作者唯一原生 @ 与精确原帖引用。

decision 精确 6 字段、authorization 精确 6 字段、technical target 精确 5 字段、proof 精确 4 字段。原作者目标没有 merchant/identity_source；其它用途保留原严格商户形状。独立提醒资格只在原入站冻结；后开、关闭再开或重启不向旧消息追加资格。次数独立于提醒结果。

外部 capability/member_target、roster.identity 和最后可信目录均在 attempt 外完成。attempt 的 prepare/source callback 只核本地原 accepted 原文、原记录版本/未处置、巡检/提醒代次、名册/入群身份、进程、暂停与 outer lease，保持原同事务 POST。正常 connected 公开关停与限定巡检误报可先完成，释放预检后零 provider 提交；不声称已进入原子 POST 后可被撤权超越。

保留两个业务键，inner64hex 仅由固定用途、route、原业务键派生；优先消费旧业务键 inner 占位。重复、并发、failed/unknown、重启不重提。SCRM 用原表 unknown 持久占位和精确完整 request 比较，历史 GET 不因当前撤权重建动作。页面显示实际固定正文、原帖/作者、四维 route、outer/inner 键、合同来源域/版本和有限回执。submitted 仍不等于收件端可见；合成合同继续列正式合同缺项。

## 首次红绿与中间失败

| 类型 | 实际证据 |
| --- | --- |
| 主公开链产品首红 | 正常 connected 确认员工→开巡检→独立开提醒，返回 503 / patrol_native_correction_21_missing，1F/2.28s。已经显式配置具名合成 provider，不是 404 或正式缺项替代。 |
| 主公开链初绿 | 持久 SCRM callback/outbox→正常 connected→原判据/计数→标准具名机器→单条作者组合→SCRM 历史回执，1P/3.42s。 |
| 运输产品红绿 | purpose 不支持 1F/0.67s→1P/0.65s；缺纯本地 guard 却提交 1F/0.72s→2P/1.22s；标准 posting channel 缺失 1F/0.93s→32P/2.99s；malformed reason=[] 异常 1F14P/8.51s 后修为拒发。 |
| SCRM 产品红绿 | 最后 technical 撤 sender/verifier/contract 3F/3.70s→含主阳性4P/4.51s；GET 最后技术读撤用途/client/binding/lease 4F4P/8.48s→8P/9.26s。早期精确 wire 首红1F/1.69s 属于底层合同，不替代主公开首红。 |
| readiness 产品红 | 缺 correction purpose 观测，1F/4.34s；补独立用途、目标 reader、正式合同缺项投影后进入最终专项。 |
| 公开并发首跑 | 11P5F/52.81s。3 个误报 500 为新增 remote 分支漏 import re；capability 两个关停 PUT 已返回，但随后 controls GET 再读被暂停的 SCRM capability。最小修为补 import、已关闭提醒读回不再重探 native，重新开启仍 live 验证。9 组复跑9P/29.26s。 |
| harness 错误，单列 | 最初原 native_http fixture 把全部 HTTP connect 限单端口，两次 setup 失败；改多回环白名单、自建随机 native server。后续 requests 缺依赖收集错误改标准库 CookieJar/urllib，不新增依赖。Node UI fixture 初次漏 operator、后漏 reminder_text 导致原 parser 拒绝，已补完整正常合同，未改产品 parser。 |
| 中间实际浏览器批次 | CONNECTIVITY_CORRECTION_BROWSER=1 两新文件 34P1F/98.82s；Chrome 主阳性及全部33个主链用例通过，唯一 Node fixture 漏 reminder_text。此批不冒充最终全绿。 |
| 未完成广邻接 | 执行子任务误跑 matched/arrival/first_lookup/SCRM 四完整文件，在21%看到3F后按令 Ctrl+C，退出1，无 traceback/lastfailed。中断不计通过，也不把未知3F消除。主控另在冻结9blob隔离核必要接缝，结果由主控独立登记。 |

## 验证

固定解释器：`C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/venv/Scripts/python.exe`。

1. 执行子任务 `-m pytest -q tests/test_wecom_patrol_native_contract.py`：65P/21.34s。
2. 执行子任务 `-m pytest -q tests/test_scrm_wecom_group_native.py`：192P/219.57s，含72个新增 correction 和原120个相邻合同。
3. 真实 HTTP 并发 `-m pytest -q tests/test_workbench_connectivity_native_correction.py -k revocation --tb=short`：9P/29.26s。surface 为 capability / middle technical / 最后目录；mutation 为关巡检 / 关提醒 / mark_false_positive。独立认证 HTTP CookieJar、CSRF、原双版本 CAS；误报先读新 issue/版本及旧 CAS409，放行后 GET state 核原记录版本与计数扣除。并行另开正常 state 长请求，不以内部改字段替代公开操作。
4. 最终两新文件 actual Chrome 专项：`$env:CONNECTIVITY_CORRECTION_BROWSER='1'` 后执行 `-m pytest -q tests/test_workbench_connectivity_native_correction.py tests/test_workbench_native_correction_ui.py --tb=short`，36P/94.72s，退出0，无 skip。主阳性使用具名 `tests/workbench_browser.py` 的实际 Chrome headless、随机回环和临时库；正常员工确认、独立启巡检/提醒、固定不可编辑预览、保存/启用不发、原回调入站、记录/次数、原作者组合及来源/双键有限回执均通过。页面与自建服务 finally 关闭，无 focus 或受管端口。
5. 必要接缝精确组合16P/14.55s，命令 `-m pytest -q` 后接下列节点与 `--tb=short`：

```text
tests/test_workbench_native_correction_ui.py
tests/test_workbench_connectivity_native_correction.py::test_reminder_disable_and_reenable_invalidates_original_intake_activation
tests/test_workbench_connectivity_patrol.py::test_controls_require_both_roles_csrf_cas_and_current_epoch_and_reminders_name_21
tests/test_workbench_connectivity_patrol.py::test_connected_revocation_completes_before_classifier_and_prevents_late_finding
tests/test_workbench_connectivity_patrol.py::test_final_roster_read_rechecks_trusted_route_before_committing_finding
tests/test_workbench_connected_api.py::test_connected_writes_keep_login_csrf_origin_and_loopback_guards
tests/test_workbench_remote.py::test_session_cookie_and_csrf_stay_inside_runtime
tests/test_workbench_connectivity_pause_resume.py::test_connected_pause_and_resume_serialize_with_message_submission
tests/test_workbench_connectivity_pause_resume.py::test_account_pause_uses_the_posting_event_account_in_a_shared_group
tests/test_trade_group_patrol.py::test_mixed_batch_only_sends_patrol_correction_and_keeps_the_independent_purchase
tests/test_workbench_posting_counts_ui.py
```

20 的精确 `...reminders_name_21` 节点已通过：该 fixture 未配置21，仍正确保留21missing。未改20测试，也未重跑全20；所述仅为上述必要接缝。新专项覆盖独立开关/原入站代次、员工/新未确认/未知链接、capability/technical/目录撤权、离群重入/重确认/撤群/换client、缺独立依赖、旧inner四状态、并发重复/重启只读核对及合成/正式有限回执 UI。

最终36P同轮 actual Chrome 工件（pytest-1293，第一主节点执行时产生，后续全套退出0）：

```text
C:/Users/admin/AppData/Local/Temp/pytest-of-admin/pytest-1293/test_standard_connected_correc0/correction-browser-final.png
C:/Users/admin/AppData/Local/Temp/pytest-of-admin/pytest-1293/test_standard_connected_correc0/correction-browser-final.html
C:/Users/admin/AppData/Local/Temp/pytest-of-admin/pytest-1293/test_standard_connected_correc0/correction-browser-trace.zip
```

执行者实际查看PNG：正常巡检页/违规待办可见原文、原作者、固定「我们的要求」正文、合成提交标签、同条组合及双动作键。HTML/trace保留完整滚动回执及四维来源字段，不称真实群送达。旧pytest-1291为34P1F中间轮，不冒充本轮。

`git diff --check`、`node --check middle_platform/web/workbench/admin.js`、`node --check middle_platform/web/workbench/app.js` 退出0。未运行CI、全仓测试或正式端到端；正式组合协议、原消息命名空间、提供方受理 verifier、当前完整技术名册/可 @、整改用途权限及独立接收端效果仍未就绪，需分别核验。06 强阻塞不由本票代替。

## 396d995 独立 Spec P2 最小返修

主控将上述20路径固定为候选 `396d995171481de82e0a73623690781435e4bb28`（父70de，未接受），并在独立 Spec 复核中发现 readiness 消费 `posting.controls()` 外读前的旧 capability 缓存：后一次正常 capability 已从 `provider_verified` 降为 `synthetic`，响应仍把整改正式合同标为 verified 且漏列缺项。主控授权原owner只返修该问题；未扩大其它用途、发送路径或 Standards 非阻断项。

精确迁入 `tests/test_workbench_connectivity_native_correction.py::test_readiness_cannot_promote_the_latest_synthetic_correction_capability_to_formal`，保持正常 connected 登录认证、真实回环 HTTP 与 SCRM capability；不 mock 能力响应、不发送任何消息。在第2次 technical 读取撤掉正式合同，先核 channel 最新缓存已是 synthetic，再要求响应正式合同 false/missing 以及 observed_capabilities 与同份最新 proof 一致。恢复 provider_verified 后核正常正式正向，避免用恒 false 掩盖。

- 先只迁入测试，396原产品真红：`-m pytest -q tests/test_workbench_connectivity_native_correction.py::test_readiness_cannot_promote_the_latest_synthetic_correction_capability_to_formal --tb=short`，**1F/3.30s**，明确 `assert True is False`，provider调用0。
- 产品只在 `runtime_readiness.py` 的本次 `posting.controls()` 外读完成后重新复制当前能力列表，并将同一列表同步给 `native_channel.observed_capabilities` 及整改 formal 判据，共2行。不增加外读、不开新能力，也不改变其它用途原判据。
- 局部红绿：上述精确回归加已有合成 readiness 配对 **2P/5.29s**。
- 必要21/01增量 **8P/8.59s**、退出0，无失败/skip，命令 `-m pytest -q` 后接下列节点及 `--tb=short`：

```text
tests/test_workbench_connectivity_native_correction.py::test_readiness_cannot_promote_the_latest_synthetic_correction_capability_to_formal
tests/test_workbench_connectivity_native_correction.py::test_correction_readiness_distinguishes_enabled_synthetic_path_from_formal_contract
tests/test_workbench_connectivity_native_correction.py::test_standard_connected_correction_uses_one_native_author_quote_without_business_identity
tests/test_workbench_native_correction_ui.py
tests/test_workbench_connectivity_runtime.py::test_full_mode_reports_executed_stages_without_claiming_missing_adapters
tests/test_workbench_connected_api.py::test_connected_writes_keep_login_csrf_origin_and_loopback_guards
tests/test_workbench_connected_api.py::test_injected_runtime_keeps_mode_in_health_session_and_connection_without_local_state
```

本轮仅改 readiness、现21专项和本证据三路径。未重跑SCRM192、运输65、旧用途136、整票36/74或 actual Chrome；此前结果保留为各自原快照证据，本轮不冒充新浏览器或正式通道验收。`git diff --check` 退出0。原owner不commit/push，三路径/blob交主控重新固定、独立接受后才算解决。
