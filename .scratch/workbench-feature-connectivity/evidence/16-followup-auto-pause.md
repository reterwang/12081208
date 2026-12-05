# 16 普通跟进与无回应自动暂停：本机交付证据

本票从 `c67c8e18c4439dd42030372731748ce38115ddd6` 开发，首候选产品由主控提交为 `6ec333351ded8b1b73f62d3886e1cd96707889a4`。该候选在独立 Spec 审查发现两项 P2 后未被接受；返修与新验证单列于后文，不以首候选绿测代替接受。执行树为 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-16`。本机接手，不使用 Orca；06 图片来源强阻塞冻结，未改其独立树或未提交工作。内部执行者未提交或推送，主控另行负责独立审查与集成。

## 已接通的行为

- 标准 `create_app(settings, trade_adapters=...)` 构造真实 full 服务后装配具名 `AutomaticGroupFollowupMessenger`，保留原 backend、recognizer 和其它消息依赖；不注入预构造 service 或事后替换适配器凑阳性。
- 正常 SCRM `11041` 回调、原 messages、accepted outbox、标准中台入站、当前 whitelist 和 connected 策略形成普通需求。路由未启用 purchase_lookup 时走普通跟进；群规独占来源保护保持。
- 原聚合和 dispatch 在自定义策略到期后调用独立 `automatic_group_followup` 回环机器入口，SCRM 只构造实际合成 `11029`、原群正文、当前绑定 client 和 `bound_only=True`。没有人工操作人或公告用途兜底。
- 每 entry 冻结其当前实际来源批次的全部 accepted events，完整 payload 规范摘要覆盖所有字段。两端独立预算、恢复来源拒绝、凭据双向隔离、当前来源和最后本地尾核保持；图片显式阻塞，合法文字正向可用。
- 两端持久原动作与 unknown 占位；unknown、submitted、重复 run 和标准工厂重启只核原键，不新增 POST。回执严格核对布尔与整数类型，保留有限白名单标量，始终 `receiver_visible=false`。
- 真实 no_response 自动暂停可直接 resume，即使已有 automation_after；恢复清次数、清原因并推进起点，日额度和上级暂停保持。两种公开/自动 inspect 的明确未执行证明仅在 settle 成功后释放原 reservation 一次；uncertain 与矛盾证明不释放。
- 正常事项和动作详情显示独立用途、原动作键、同动作关联、受理状态与时间、有限回执字段及收件可见未核实。基础设置独立显示默认 off、配置缺项和实际 adapter_loaded；正式 contract_verified 始终 false、live 始终 not_verified，不在 GET 页面探测。

## 首候选的红绿验证

解释器统一为协调树 `runtime/connectivity-acceptance/venv/Scripts/python.exe`；Playwright 固定 `1.57.0`，使用已安装 Chrome 的 headless 模式。所有数据、凭据和 provider 均为临时合成夹具，随机回环端口，自建服务和浏览器 finally 回收。

| 检查 | 命令或选择范围 | 结果 |
| --- | --- | --- |
| 独立配置 tracer | `pytest -q tests/test_workbench_connectivity_followup.py -k own_configuration` | 首红 AttributeError 1F / 0.20s；实现后 1P / 0.04s |
| SCRM 正常回调 tracer | `pytest -q tests/test_scrm_automatic_group_followup.py::test_regular_callback_source_reaches_independent_automatic_endpoint_once` | 首红旧鉴权 401，1F / 1.88s；接线后 1P / 1.48s |
| SCRM 自动用途和原公告相邻 | `pytest -q tests/test_scrm_automatic_group_followup.py tests/test_scrm_manual_group_send.py` | 94P / 92.74s，0F、0S |
| 原 native、样本、入站鉴权 | 下列六个 nodeid，包含参数化 | 30P / 34.64s，0F、0S |
| 普通跟进与时钟 | `pytest -q tests/test_trade_business.py tests/test_trade_followup_clock.py` | 61P / 53.91s |
| 新恢复与额度行为 | business 的 `test_automatic_inspection_releases_followup_allowance_only_after_nonexecution` 与 `FollowupRecoveryTests` | 4P / 15.53s；均有先红行为证据 |
| 标准 full / connected 公开链 | 新 connectivity 文件前九项 | 9P / 34.79s |
| 最后外部读源期间公开暂停 | `pytest -q tests/test_workbench_connectivity_followup.py -k final_route` | 两个配对均通过；同轮另有一个旧夹具预期失败，见后述 |
| 聚合同批所有来源 | `pytest -q tests/test_workbench_connectivity_followup.py -k aggregated` | 1P / 6.86s |
| 真实 app + headless Chrome | `CONNECTIVITY_FOLLOWUP_BROWSER=1` 后 `pytest -q tests/test_workbench_followup_ui.py` | 2P / 13.81s，0F、0S，page_errors 为空 |

SCRM 30 项精确选择：

```text
tests/test_scrm_wecom_group_native.py::test_every_native_operation_is_independently_machine_authenticated
tests/test_scrm_wecom_group_native.py::test_native_endpoint_is_default_disabled_without_any_provider
tests/test_scrm_wecom_group_native.py::test_machine_native_quote_has_one_durable_receipt_and_no_delivery_claim
tests/test_scrm_local_test_quote.py::test_local_quote_requires_an_independent_absolute_machine_key
tests/test_scrm_local_test_quote.py::test_local_quote_requires_explicit_machine_mode_and_preserves_native_quote_checks
tests/test_wecom_workbench_ingress.py::test_wecom_continuous_group_text_reaches_the_same_workbench
```

full 九项验证正常策略保存、59 秒不发/60 秒单次外发、真实阈值暂停和直接恢复、标准工厂持久重启、unknown/submitted 原键仅 GET、独立开关/verifier 缺失零发送及额度回收、回执布尔错关联继续未知并占用额度、默认 off/无效短 key 的配置缺项。最后读源配对在已经持久预留后的第二次且最后一次外部路由读取中，通过正常认证桥接 controls API 暂停该群；结果零 SCRM POST、零提供方调用，原动作明确未执行并释放额度，未暂停的配对一次正常受理。

多来源夹具最初把两条相同机型的正常输入预期成两个事项，实际既有业务正确合一；该轮为 2P / 1F、13.99s，失败不是产品退化。修正为同批两种不同型号后自然形成双 entry，两项都冻结完整两条来源，整动作一次受理。十二个 connectivity 用例按最终字节分段验证；本记录不冒称已在一个命令中完整跑过十二项，主控可在固定测试提交上独立合跑。

Chrome 实际完成正常登录，在策略表单保存 1 分钟聚合、日额度 4、无回应上限 1、09–21 窗口，经真实 callback→outbox→标准 full→connected 得到 submitted/no_response，再从页面直接恢复并读回 active、count=0、新起点和原日额度，确认原 submitted 键及 receiver_visible=false 保留。普通事项详情与动作详情都核对独立用途、原键、受理结果、有限 message_id，以及 provider 任意 private/credentials/diagnostic 不进入页面。重复 run 没有第二次发送。首轮 UI 为 1P / 1F、25.44s：同文档 hash 导航沿用旧快照，等待行与轮询竞态；测试改为正常 reload 后最终 2P / 13.81s，无产品修改。

## 独立审查的两项 P2 与返修

独立 Spec 审查原探针 `workbench-connectivity-sol/runtime/16-spec-review-probe.py` 为 2P / 2F、12.03s。第一项在 SCRM 能力 GET 返回期间撤空合成库存，并通过独立 catalog 凭据向正常 `/api/events` 提交无路由 `catalog.changed`，返回 202 后仍发旧「3 台」正文。第二项在自动用途关闭且独立 key 文件缺失时，正常新 callback 已落库，但 `deliver_once()` 抛出 `FileNotFoundError`。两项均返修，未要求解除真实链路或图片阻塞。

- 中台仅修改 `middle_platform/workbench_group_send.py`：保留首次本地快照贯穿既有三次检查，不增加交替外读；同四维路由来源批次、原帖及本地认领/订单证据纳入快照，无路由 catalog 按可能影响当前查货保守纳入。相关 waiting/processing/blocked 输入明确拒发，最后外读后以纯数据库尾核和同入站事务覆盖 POST。无关他群普通输入不全局冻结，真正的阈值 `paused/no_response` 仍允许该次合法最后跟进。
- SCRM 仅修改 `integrations/scrm106/scrm_middle_platform.py`：新用途的缺失、相对、不可读、非法、非 ASCII 或超长凭据不拖垮其它正常用途；本用途自身仍关闭或鉴权失败。可确定同路径及有效同值继续双向拒绝，包括新用途关闭时。
- 新永久公开配对先红为 5F / 5P、38.29s：catalog 撤空，以及同路由 condition/claim 在 capability 与最后 route 读取期间正常入站的四种变化均复现误发；四项他群输入对照与不撤库存对照原样成功。
- 返修后 `pytest -q -rs tests/test_workbench_connectivity_followup.py -k 'catalog_accepted or new_related or final_route_read_cannot or normal_scrm_full'` 为 13P、53.45s、0F/0S，涵盖新增十项及原正常阈值/恢复和末次公开暂停配对。当前 connectivity 文件共 22 项，其余回归由主控在固定返修快照合跑。
- SCRM 永久凭据配对用 `pytest -q -rs tests/test_scrm_automatic_group_followup.py -k 'optional_automatic_credential or disabled_automatic_credential or automatic_key_collisions or shared_private_key_file_path'` 为 23P、22.37s；覆盖七种凭据状态 × 两个 enabled 值、新增关闭时同值/同路径和原双向碰撞。该项独立执行者先复现原关闭配对 1F/1P、3.15s，再复验原配对 2P、2.59s，均已冻结且不再写入。
- 作者在两处最终产品字节上重跑原独立四项探针：`pytest -q -rs C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/16-spec-review-probe.py` 为 4P、10.46s。最终双轴复审、完整专项和实际 Chrome 由主控负责，本记录不提前计为接受。

新增工件为本票树 `runtime/connectivity-acceptance/16-local-tail-{red,green}.xml` 与 `16-spec-review-author-recheck.xml`，协调树 `runtime/connectivity-acceptance/16-disabled-credential-{red,green,probe-green}.{log,xml}`。红测与首候选证据均保留；最终产品、测试、helper 和文档由主控逐路径固定，不自行提交或推送。

## 追加 P2：跨群控制隔离

主控固定第一轮返修与全部测试为 `ecb4863528bc0907c0be1744df4ab1dd84d1ea12`，但独立复审又确认他群暂停会误挡本群，故该候选仍未接受。其全专项 168P、37 项接缝及实际 Chrome 是该候选的历史验证，不覆盖本次追加返修，也不能清除此缺陷。

独立探针 `workbench-connectivity-sol/runtime/16-spec-final-epoch-probe.py::test_other_group_public_control_during_final_read_does_not_stop_current_followup` 在 ecb 上为 1P / 1F、8.54s；作者先复验得到相同 1P / 1F、9.57s。另一群的公开 controls 暂停返回 200 后，本群动作却以 `automatic_followup_control_changed` 持久阻塞。根因为本地快照比较全 management controls；整行白名单还会因无关路由分类变化及全局版本更新产生相同误挡。

本次产品仅改 `middle_platform/workbench_group_send.py::_local_state`：复用现有 `_scope_controls(group_id, account_id)`，保留 global、当前 account、当前 group；从既有白名单模块取 `route_key`，纯本地读取当前 route 的 selection 与 epoch，不带全局 `_version`，不调用会外读的 `whitelist.epoch()`。原 pending、业务条件、证据、最后尾核事务及既有锁均未改变。

永久公开回归将原暂停配对扩展为八项：capability / 最后 route read × pause / whitelist off × 当前群 / 另一群。两个群先正常保存为 production，另一群用认证入站建立目录；变更使用登录态及 CSRF 调用正常 bridge API，均断言 200。capability 仍进行真实合成 SCRM GET，在其返回前的同线程 availability 边界调用公开变更，保留原 dispatch 锁；最后 route 分支在持久占位后的第二次读源中注入变更。未释放或替换业务锁，未把 SCRM 服务线程的锁等待当作产品结果。八项在 ecb 上先红 4F / 4P、29.17s：他群两个变更在两个时点都误挡，本群四个正确阻断对照继续通过。

返修后 `pytest -q -rs tests/test_workbench_connectivity_followup.py -k 'final_route_read_cannot or catalog_accepted or new_related'` 为 18P / 73.60s、0F/0S；八项当前/他群控制及白名单配对全绿，原十项 catalog 与相关新 condition/claim 入站保护也保持。上述原独立他群控制探针复验 2P / 9.56s。永久 connectivity 文件现为 28 项，本次限定回归没有冒称重跑全部文件或此前 168P、接缝和 Chrome。

本次工件为 `runtime/connectivity-acceptance/16-route-control-original-{red,green}.xml` 与 `16-route-control-permanent-{red,green}.xml`。只读同行复核确认投影结构及八项公开成功变更位置，无写入或另跑测试。产品、测试及两份文档冻结交主控固定和复审；作者未自行提交或推送。

## 相邻回归与基线失败

`pytest -q tests/test_workbench_runtime.py tests/test_workbench_controls.py tests/test_workbench_shared_controls.py` 为 76P / 3F、127.25s。以下三项用 ignored `runtime/16-controls-baseline-probe.py` 在独立进程中从 `git show c67…` 内存加载原 business/runtime，又复现相同 3F / 4.56s；未改旧测试或修无关业务：

```text
tests/test_workbench_runtime.py::WorkbenchRuntimeTests::test_group_pause_does_not_block_shared_demand_in_another_authorized_group
tests/test_workbench_runtime.py::WorkbenchRuntimeTests::test_split_merge_preserves_quantity_sources_and_checks_every_source_version
tests/test_workbench_shared_controls.py::test_sale_reservation_uses_final_action_key_and_validated_snapshot_before_queue
```

两份 JavaScript `node --check` 和本票限定 `git diff --check` 均退出 0。主控已在固定 `6ec3333` 独立重跑新 SCRM 与四项恢复/额度行为，71P / 86.95s；主控后续公开接缝、同版 Chrome 和两轴审查以其最终记录为准。

## 工件与真实边界

协调树 `C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/` 保存 `16-scrm-automatic-red.{log,xml}`、`16-scrm-automatic-green.{log,xml}`、`16-scrm-auth-seams.{log,xml}` 和首轮 `16-headless-followup-ui.xml`。

本票树 `runtime/connectivity-acceptance/` 保存 `16-standard-full-green.xml`、`16-final-tail-sources.xml`、`16-source-batch-green.xml`、`16-headless-followup-green.xml`。中间含失败的 XML 与最终单项绿分别保留，不将夹具失败标成产品通过。

正式 `11029` 受理合同、自动用途机器权限/获准路由和独立收件人效果仍未闭环；正式 verifier 默认 None，不能直接开启真实外发。图片来源继续明确未核实，本票未覆盖图片成功。没有使用真实服务、凭据、业务库、模型、平台、通知或群，没有更新受管工作台、部署、合入 main 或进行真实接收方验收。CI 沿原决定未触发、未查询、不计通过。内部执行者提供本方接线、保护、合成 provider 与实际 headless 页面证据，最终验收由主控负责。
