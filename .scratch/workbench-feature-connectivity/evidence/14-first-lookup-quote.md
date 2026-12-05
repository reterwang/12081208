# 14 首查等待、有效回复抑制与无匹配引用

## 基线与冻结对象

- 唯一 Run `run_9a35a14b3d78`、唯一总 PR #10；由既有 `/root/implement_17` 接力执行14，没有新造 Run、Task、Dispatch 或 PR。
- 本票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-14`，分支 `codex/connectivity-local-14`。
- 固定基线 `a15bd45032a520dbbc835511bc84207c12b04478`。没有自行追主控后续协调 tip。
- 首轮产品与永久专项冻结 `dca007aa8b8e39ed75e36605afa1ad2d45239bd2`，首轮说明/UI候选 `61aad6df59c8a1840bb4a8c4f7cc11862137bd74`；该候选未因首轮绿而验收，独立Spec后证实发送前合同绑定P1，见下方返工记录。各提交含 `[skip ci]`。
- 合同绑定返修产品与永久专项冻结 `e54aba203e18ce242d287a2f41cf29b207d7aa41`，直接父提交为61；返工仅3产品与2原专项。其后说明提交不改变e54产品对象，仍须主控固定对象独立增量审查，不将冻结等同正式整票完成。
- 产品范围为合同指定10文件：`middle_platform/wecom_group_rules.py`、`wecom_group_replies.py`、`wecom_group_outbound.py`、新增 `wecom_group_channel.py`、`config.py`、`server.py`、`runtime_readiness.py`、`web/workbench/admin.js`；`integrations/scrm106/` 下新增 `scrm_wecom_group_native.py` 及 `wecom_customer_service_demo.py`。
- 永久专项新增 `tests/test_workbench_connectivity_first_lookup.py`、`tests/test_scrm_wecom_group_native.py`，既有 `tests/test_workbench_wecom_group_replies.py` 仅更新已提交状态的文字断言。实际浏览器及 Node 展示断言在后续新增 `tests/test_workbench_first_lookup_ui.py`；说明限 `docs/integrations.md`、`integrations/scrm106/README.md` 与本证据。
- 未改通用 business、TradeStore、workbench API/remote/bridge、app、到货或新卖家消费者；未写主控账本、正式 issue 或 dispatch。

## 实际接通的行为

首查每次实际运行仍消费当前已保存的等待参数，不改为登记时冻结。正常规则页及持久判定的 `lookup_wait` 保存实际分钟数、使用的设置版本、原消息时间与到期依据；保存和 GET 不更改此前实际消费依据，不启用规则、不直接提交。默认五分钟不覆盖已有设置。

标准 full 使用持久、已接受的合成 SCRM 原始求购，沿用已授权四维路由、当前白名单/身份、原需求条件及剩余量和本群原帖覆盖，区分 matched、已核实 empty 与 unknown。可信同群准确引用原求购、不同商户且有明确可售匹配证明的回复才抑制；受控「引用：持久原文＋换行＋独立正文」形状现在同样进入已有核验。普通字符串不能自行构成引用。抑制读取已接受入站索引，不等该回复的识别批次处理。

标准 `create_app(settings, trade_adapters=...)` 工厂可依显式默认关闭配置装配具名 `ScrmWeComGroupChannel`，未预构造 service 冒充标准 full。具名通道只接 `first_lookup_empty + empty + native_quote + mentions=[]`，正文及版本取03有效文案，原引用取持久求购。matched仍正常查货与回看，正式单人 @ 加引用保持后续独立消费者缺项。unknown不生成无匹配正文，不调用机器 POST。单引用能力不授权组合动作、到货、新卖家或巡检。

中台保留独立持久 unknown 占位、原入站共享写事务的 prepare 和提交前后双守卫。为处理外部已受理而中台事务被硬中断的情况，独立占位现在保存完整原动作；prepare 生成动作必须和占位原动作逐字段相等。硬中断、ACK丢失、重启、绑定或文案变化，只能 GET 原键原动作的既有回执，不重新 prepare、不换键、不再次 POST。17人工跟进的事务外读取及原自动 before_send 事务边界均保留。

SCRM 的 `/v1/channel/wecom-group-native` 是单用途独立机器入口，默认关闭，拒绝浏览器来源、Cookie、非回环和不明认证；使用与入站、执行、样本、公告及操作员分离的私有密钥。它核对部署允许群与完整四维路由、当前绑定/客户端/设备租约/live和会话起点、本 SCRM 持久原始 `11041`、中台 accepted 源以及尚待交接的晚到原生引用。预检后独立持久完整请求及 unknown，再核当前会话和原文后才调用显式外部 sender/verifier。相同键改变任一动作或版本均冲突，未知结果不会重发。

运行页区分实际装配、具体用途、原生操作、有限的已观测合同及正式缺项；只读快照不发能力探测。具名 empty quote 不使 arrival 组合动作或新卖家变成就绪，synthetic不能消除正式合同缺项。规则页可展开原引用 event/message/作者/全文、实际正文和03版本、有限脱敏回执及运输/合同来源；submitted显示「已提交 · 未核实送达」。

## 外部合同缺项保持阻塞

真实提供方主动引用命令、源消息命名空间、请求字段和受理判据尚未核实。SCRM `WECOM_NATIVE_QUOTE_SENDER`、`WECOM_NATIVE_QUOTE_VERIFIER`、`WECOM_NATIVE_QUOTE_CONTRACT` 默认全部 `None`，缺任一项即拒绝能力与提交。没有猜 opcode，没有将样本11068当正式协议，没有通用 HTTP200/code0 成功解释器。

测试仅在具名边界显式注入 `synthetic-native-provider / synthetic / fixture-v1`。有限回执只能证明该合成 verifier 的受理判断，`receiver_visible=false`，运行状态仍为 `live=not_verified`。14本方接线可审查，正式整票仍受缺失提供方合同及真实收件人验收阻塞，不能自行关闭或称真实外发已可用。

## 公开红绿及保留失败

工件位于本票忽略目录 `runtime/connectivity-acceptance/`。失败保留原始结果，后续绿不把原失败改记通过。

| 工件 | 实际结果 | 暴露的事实 |
| --- | --- | --- |
| `14-red-wait.xml` | 1 failed，3.24秒 | 正常持久源和规则运行缺少实际消费的 `lookup_wait` |
| `14-green-wait.xml` | 1 passed，2.56秒 | 等待及设置版本读回，保存不冻结或改写已消费依据 |
| `14-red-reply.xml` | 1 passed、1 failed，4.18秒 | body形状可抑制，严格原文前缀形状此前被遗漏 |
| `14-green-wait-reply.xml` | 13 passed，26.17秒 | 两种可信形状及客套、无货、错引用、同人/同商户、不明成员/来源、数量不足、不可售反例 |
| `14-red-native-endpoint.xml` | 1 failed，1.71秒 | 新机器路径原404；修后保持默认关闭403 |
| `14-native-endpoint.xml` | 2 passed，2.54秒 | 默认拒绝与一次持久合成回执 |
| `14-red-native-factory.xml` | 1 failed，2.62秒 | 标准工厂原无对应Settings配置 |
| `14-native-factory.xml` | 3 passed，6.04秒 | 标准full→实际随机回环HTTP→SCRM具名Handler→empty引用持久回执 |
| `14-red-native-runtime.xml` | 1 failed，3.42秒 | channel非空曾把组合动作误报已装配 |
| `14-native-runtime-source.xml` | 13 passed，15.97秒 | empty与组合/其它消费者依赖分离及源缺口反例 |
| `14-red-first-lookup-ui.xml` | 1 failed，0.39秒 | 正常规则页原无实际等待和版本回读 |
| `14-red-durable-original-action.xml` | 1 failed，3.17秒 | SCRM已提交而中台HTTP读后KeyboardInterrupt导致外层回滚，原占位缺完整action |
| `14-specialist-adjacent.xml` | 151 passed、0 failed、0 skipped，157.88秒 | 本票及必要规则/首次回复/03文案相邻；包含硬中断GET-only修复 |
| `14-final-provider-receipt.xml` | 5 passed、0 failed、0 skipped，6.79秒 | 最终小型密钥回执编号guard及精确回执/未知不重发；含新增secret反例 |

中间夹具/断言失败另保留：`14-first-lookup-guards.xml` 28 passed、3 failed（58.55秒），其中撤群后的安全拒绝reason不在原测试词表，工作窗阳性和重启新源阳性在大幅调时钟后未先恢复连续在线观测而被既有 recovery 保护拒发；`14-durable-and-guards.xml` 3 passed、1 failed（10.77秒）仍为撤群后的实际 `native_quote_unverified` 未入词表。修正仅补允许的安全拒绝词及先实际探测恢复在线再送新回调，未放松产品授权或 recovery 保护。`14-native-gates.xml` 50 passed、1 failed（63.70秒）是测试写了无效恢复模式 `wecom_recovery`；改用已有正式值 `recovery` 后反例通过。最终151均覆盖这些场景。

151矩阵在最后小型密钥回执guard及其secret参数实例加入前采集；后者以独立5 passed补验，不能把重叠用例直接相加为独立总数。上述均属首轮dca产品证据，不证明后续e54返修。没有机械重跑整仓、12全矩阵或CI。

矩阵使用主控隔离venv，每次清理继承的 `SCRM_* / WECOM_* / TRADE_* / MIDDLE_PLATFORM_* / AUTOLOOP_* / Q13_* / WORKBENCH_* / NODE_OPTIONS`，仅临时数据库、合成回调/模型/读取器/provider及随机回环网络。

```text
python -m pytest -q --tb=short tests/test_workbench_connectivity_first_lookup.py tests/test_workbench_first_lookup_ui.py tests/test_scrm_wecom_group_native.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_connectivity_reply_text.py --junitxml=runtime/connectivity-acceptance/14-specialist-adjacent.xml
python -m pytest -q --tb=short tests/test_scrm_wecom_group_native.py::test_provider_receipt_requires_exact_request_and_never_reposts_unknown --junitxml=runtime/connectivity-acceptance/14-final-provider-receipt.xml
```

## 实际 Orca 浏览器

- `14-browser-failed-pending-recognition.xml` 保留1 failed、40.05秒：正常登录、保存、启用、等待及可信回复抑制已完成，但第二条求购的合成识别脚本被尚待识别的第一条回复批次消耗，StopIteration；不是正式模型或机器通道失败。
- 最小修正经既有正常识别工具接缝显式对该回复提交空intents并断言batch processed，再准备下一条求购；抑制前仍先断言该回复batch waiting。没有绕过业务入口或改产品。
- `14-browser.xml` 初次实际绿色：1 passed、70.42秒；日志42步0error，随机回环 `127.0.0.1:1690`，receipt.closed=true，结束后1690无监听。原截图只在配置表单及设置页顶部，不据此声称截图可见屏外回执；实际回执、正文和能力通过DOM断言及日志核对。
- 浏览器使用主控指定的 `ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`；设置 `ORCA_CONNECTIVITY_FIRST_LOOKUP_BROWSER=1` 才执行，默认pytest跳过实际浏览器。密码仅stdin，未改变桌面焦点。
- 正常页面完整链路：登录→保存2分钟及全天窗口而不自动启用→从现在启用→新持久求购等待及参数v1回读→识别前可信严格原文quote抑制→新empty经标准full及具名合成provider提交一次原生引用→展开原消息、实际正文、全局文案v0和有限回执→缺覆盖unknown不套empty→重启回读原回执且不重发→设置页区分empty、组合用途及正式合同缺项。
- receipt记录 `native_calls=1`、`ordinary_sends=0`、`provider_domain=synthetic`、`receiver_visible=false`、`settings_version=1`。SCRM通用outbound及旧messenger均零发送。
- 为使截图与DOM证据对应，最终helper只在截图前把目标行滚入视口；`14-browser-final.xml` 对最终同UI文件实际复核为2 passed、0 failed、0 skipped，72.58秒，其中1项Node展示断言、1项实际Orca浏览器全链路。产品仍dca，没有重新跑后端全矩阵。
- 最终日志45步0error，临时回环 `127.0.0.1:11549`；receipt.closed=true，finally关闭自建页/服务/线程，结束后11549无监听。最终三图已目视核实：`first-lookup-waiting.png` 显示等待2分钟及参数v1/原消息/到期；`first-lookup-empty-receipt.png` 显示已核实empty、合成来源、原引用全文、正文和全局v0/分群v1以及下方抑制记录；`first-lookup-runtime.png` 显示empty与matched两类用途和仍缺的提供方/组合合同。截图中的普通和其它消费者状态不作为其已独立验收的证明。

最终实际浏览器命令：

```text
ORCA_CONNECTIVITY_FIRST_LOOKUP_BROWSER=1
ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol
ORCA_FIRST_LOOKUP_EVIDENCE_DIR=C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-14/runtime/connectivity-acceptance/14-browser
python -m pytest -q --tb=short tests/test_workbench_first_lookup_ui.py --junitxml=runtime/connectivity-acceptance/14-browser-final.xml
```

`git diff --check` 和 `node --check middle_platform/web/workbench/admin.js` 通过。主控另回报固定dca archive的两个新后端/SCRM专项为84 passed、0 failed/errors/skipped，124.92秒，工件在主控 `runtime/connectivity-acceptance/14-dca007a-sol.xml`；它不与本票重叠测试相加为总数，独立Spec/Standards结论仍由主控回写。

## 独立Spec的合同绑定P1与返修

主控对61候选另做固定对象公开反例：正常持久SCRM→标准full→connected保存/启用→最后两次capabilities皆旧合同v1，在真实随机回环HTTP即将POST时将SCRM提供方source/version改为v2。dca的中台原action虽保留v1，但 `_wire` 未传contract，SCRM按接单时新合同执行一次合成引用；其持久回执submitted/v2，而中台仅在效果之后把原v1动作降为unknown。首轮84专项、相邻和浏览器都未覆盖该切换时点，不能据此否认P1。主控原报告为 `workbench-connectivity-sol/runtime/14-spec-review.md`，原候选和全部绿/红工件保留。

本票先加永久配对红例：正常full与真实HTTP在POST前分别保持合同不变或只改source/domain/version，3个变化都实得1次provider效果；不变场景暴露wire缺contract。另在SCRM占位已持久后、以及第二次持久来源读取后只替换合同任一字段，6个变化仍调用一次；当时对象静态快照也使sender/verifier/contract撤销后的3例仍调用一次。两个不变对照均正常提交。红例仍使用旧合法wire，不把缺新字段的400充当效果反例。

最小返修只改 `middle_platform/wecom_group_channel.py`、`integrations/scrm106/scrm_wecom_group_native.py` 及demo的具名工厂。wire显式携原占位 `contract={source,domain,version}`；SCRM严格限定完整结构/可用域/有界来源版本。工厂的具名provider getter读取三个当前全局值，边界就地校验当前sender/verifier可调用及完整合同，不增加通用加载器。占位前及第二次当前会话/来源核验后、紧邻sender调用前再次要求三字段严格等于原预期，再捕获同次当前sender/verifier；变化或撤销零效果，不能在效果后只拒绝回执。持久回执合同来自原预期，不改用新合同。

已有key仍在任何当前provider核验之前按完整原请求早读：请求改变合同任一字段返回冲突；相同原请求返回保存回执。GET只核机器身份和原route/key，不依当前provider。永久失ACK用例分别把source/domain/version改成新值并换绑定，断言只GET旧键、原合同/正文/目标仍submitted；硬中断用例进一步把三个provider全撤销后重启，仍只GET原动作且外部总效果一次。它没有迁移或补发任何旧候选动作。

| 返工工件 | 实际结果 | 范围 |
| --- | --- | --- |
| `14-red-contract-before-post.xml` | 0 passed、4 failed，10.74秒 | 真实HTTP最后capabilities后：3字段变化各效果1；不变缺wire合同 |
| `14-red-contract-after-reservation.xml` | 2 passed、9 failed，12.76秒 | 占位后/来源复核后6字段变化仍效果、3提供方撤销仍效果；2不变对照通过 |
| `14-green-contract-native.xml` | 25 passed、0 failed/errors/skipped，25.66秒 | 上述阶段和不变对照、10类严格结构、原key3字段冲突/原回执、默认缺项 |
| `14-green-contract-full.xml` | 10 passed、0 failed/errors/skipped，23.67秒 | 最后HTTP切换、3字段丢ACK后原合同GET、硬中断全撤销GET、原合同阳性及prepare期冲突 |
| `14-contract-adjacent.xml` | 24 passed、0 failed/errors/skipped，43.45秒 | full matched/empty/unknown/缺provider、最后查货期公开变化、其它用途/组合拒绝、有限回执/未知不重发、占位后原绑定/来源双guard |
| `14-browser-contract-revision.xml` | 2 passed、0 failed/errors/skipped，77.96秒 | e54同产品：1项Node展示断言、1项实际Orca完整正常页面链路 |

红与绿分别采集，未将旧结果覆盖为通过，也没有重跑未改的整仓/151或12全矩阵。绿命令沿用上方隔离venv/清环境，输出写上述具名XML，选定node为：

```text
python -m pytest -q --tb=short tests/test_scrm_wecom_group_native.py::test_expected_contract_is_rechecked_before_provider_effect tests/test_scrm_wecom_group_native.py::test_provider_revocation_after_reservation_is_not_sent tests/test_scrm_wecom_group_native.py::test_expected_provider_contract_has_an_exact_bounded_structure tests/test_scrm_wecom_group_native.py::test_machine_native_quote_has_one_durable_receipt_and_no_delivery_claim tests/test_scrm_wecom_group_native.py::test_provider_contract_missing_is_unavailable_for_capabilities_and_submission --junitxml=runtime/connectivity-acceptance/14-green-contract-native.xml
python -m pytest -q --tb=short tests/test_workbench_connectivity_first_lookup.py::test_contract_is_bound_before_native_http_post_can_execute tests/test_workbench_connectivity_first_lookup.py::test_lost_native_http_ack_reconciles_original_action_by_get_after_rebinding tests/test_workbench_connectivity_first_lookup.py::test_native_action_survives_main_transaction_interruption_and_restart_get_only tests/test_workbench_connectivity_first_lookup.py::test_standard_full_factory_empty_uses_native_machine_boundary_and_original_receipt tests/test_workbench_connectivity_first_lookup.py::test_changed_external_contract_cannot_replace_the_durably_reserved_action --junitxml=runtime/connectivity-acceptance/14-green-contract-full.xml
python -m pytest -q --tb=short tests/test_workbench_connectivity_first_lookup.py::test_full_lookup_distinguishes_complete_empty_unknown_matched_and_missing_provider tests/test_workbench_connectivity_first_lookup.py::test_final_guard_rejects_public_changes_during_last_lookup_read tests/test_scrm_wecom_group_native.py::test_native_quote_does_not_authorize_other_purposes_or_combined_operation tests/test_scrm_wecom_group_native.py::test_provider_receipt_requires_exact_request_and_never_reposts_unknown tests/test_scrm_wecom_group_native.py::test_rechecks_current_binding_and_source_after_durable_reservation --junitxml=runtime/connectivity-acceptance/14-contract-adjacent.xml
```

e54浏览器使用新目录 `runtime/connectivity-acceptance/14-browser-contract-revision/`、相同显式开关及主控worktree，最终同UI文件完整重新执行。日志45步0error、临时回环 `127.0.0.1:4646`、receipt.closed=true，结束后4646无监听；native_calls=1、ordinary_sends=0、synthetic、receiver_visible=false、settings_version=1。新三张截图已目视核实等待依据、empty展开原文/正文/03版本/合成回执及runtime用途缺项，不复用首轮截图。最终`git diff --check`通过。正式provider合同缺项、整票阻塞及真实效果未验收均继续保留，不能用本次P1修复抹去外部缺项。

## 交付与边界

CI按用户决定明确豁免：未查询、触发、重跑或等待，未执行不计通过。没有合main、部署、启用真实规则、读取正式库或凭据、调用真实模型/平台/飞书/群通道，没有动受管19483/19484/18082/18079或原Desktop脏树。

产品冻结后先交主控独立专项及Spec/Standards审查。只有主控给出明确协调tip并授权后才合入该tip和推送本票分支，精确读回远端交付SHA；不自行追latest、不增PR、不关闭正式合同阻塞。集成、远端回读和独立验收结论由实际后续回执补记。
