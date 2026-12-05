# 24 作者执行证据

本票为离线合成发布验收，不是生产发布或真实接收人验收。产品固定为 `a849729c9a292891beacbdb21ba5edfafc8fc9a5`；兼容旧版固定为 `ecaabd2dd9bb18712d1f2544b09989631227795d`。只修改本票测试文件及本作者证据；没有修改产品、共享 fixture、其他票、受管实例、真实群、正式货盘或凭据库，没有查询或触发 CI。

## 已完成且冻结的作者块

| 块 | 冻结测试 blob | 作者结果 | 工件 |
| --- | --- | --- | --- |
| 工作台、外部买家、SCRM 三浏览器 | `92c64ecc1d8bbb27d2d05b5ae48c4626ad3bffc5` | 具体原轮次见 SOL 验收记录 | SOL `runtime/connectivity-acceptance/24-browser-sol-92c64ecc.xml/log` 独立 3P/43.29s |
| 工作台规则保存、冲突、嵌套暂停、直接恢复 DOM | `d3a356fe556c7dc48cd53496e9fbf4751602b17c` | 1P/26.25s | `runtime/release24/workbench-dom-rules.xml/log`；SOL 独立 1P/25.72s |
| 标准 full 正常与模型/目录/库存缺失 | `d3a356fe556c7dc48cd53496e9fbf4751602b17c` | 4P/11.45s | `runtime/release24/standard-planning.xml/log`；SOL 独立 4P/10.48s |
| 本群非空原帖页面、完整原文及来源展开 | `dcbd497f773f27e023de9330c0222bfdecb56cb6` | 1P/26.13s | `runtime/release24/workbench-original-reader.xml/log`；SOL 独立 1P/29.14s |
| 标准 full 四个独立依赖故障 | `207158ed156465e1e4c9096e13f735fe1a1f60a5` | 4P/22.30s | `runtime/release24/named-slots-reviews.xml/log`；SOL 独立验收另记 |
| 同三库四进程升级、回退、再升级与逐行保留 | `82e252cb289a8d59da8fe81ff45dd42078e931cc` | 1P/26.13s | `runtime/release24/versions-preserve.xml/log`；SOL 独立验收另记 |

首四个标准参数确实使用 `Settings → server.create_app`、实际 `TradeRecognizer`、`PhoneCatalog`、`SemanticTradeBackend`、实际 SCRM callback/outbox 和后台 full runner。正常分支形成真实需求、库存 checked/match1 和对应 result/link，缺失分支保存原来源及准确阻塞。其原场景持续缺少 roster/native/history，不作为这三类独立撤依赖的覆盖。

新增四个参数节点为 `test_release_standard_full_isolates_named_dependency_failures`：

- `roster`：公开确认名册并启用 patrol 后，仅撤实际 `service.posting.roster.reader`。保存启用状态保留，effective=false，阻塞为 `patrol_roster_unavailable`；新来源只保存 uncertain/review，不计确定违规。独立普通买家实际完成库存查询及结果。
- `orders`：只将复合新卖家历史的 `orders.complete` 改为 false；membership/originals/claims 及逐原帖订单证据完整。真实首帖和第4自然日第二帖形成 `first_sale_unverified / shipment_history_uncovered`，native provider 为0。独立普通买家实际完成库存查询及结果。没有虚构独立 orders readiness 槽。
- `native`：保留中台 adapter、URL/key、规则及 send 权限，只撤 SCRM `WECOM_NATIVE_QUOTE_VERIFIER`。真实首次本群查货为 empty，但首回 not_sent、actions=[]、`native_quote_provider_contract_unverified`，无 native provider 或普通 fallback 调用。此后关闭本条 purchase_lookup 规则，让独立普通买家完成库存查询及结果；provider 仍保持缺失。
- `notification`：保留 Feishu enabled/app/secret/workbench URL，只空 chat_id。合法模型 clarify 意图生成真实 open 站内事项，投递 queued/attempts0/outcome={}，token/message调用均0；缺失为 `notification_destination`。独立普通买家实际完成库存查询及结果。

四参数继续如实保留合成 history/native 的正式合同缺项，不把 synthetic 提升为 provider_verified 或真实投递通过。

非空原帖沿正常 callback/outbox/recognition 收录。具名买家身份补 merchant 角色，具名 evidence reader 返回 None，只启用候选收录；页面和断言保留 candidate/recommendation unknown。未启用到货、新卖家或首次查货自动规则，未把候选当入盘或可推荐库存。

## Trace 与隔离

Trace 清理 helper 冻结为 `7b01cd3f7fd2f1ae185a4692521842f3a3c61cab`。清理 ZIP 所有 UTF-8 成员、NDJSON 与嵌套 JSON body 的 Cookie/Set-Cookie/Authorization/CSRF 和具名合成 secrets；轮换与历史 Cookie 同样处理。此前11份 trace 已清理，SOL 独立扫描残留0；后续由同一 helper 自动清理，新增 trace 的独立结果见 SOL 验收记录。

浏览器均为独立 headless Playwright。TCP 仅允许受控 `127.0.0.1` 临时端口，bind 仅允许 `127.0.0.1:0` 并排除 19483/19484/18082/18079。测试退出核实际 server、business poll 和 notification 线程停止。没有控制用户桌面或已有标签。

## 保留的失败与夹具修正

| 工件前缀，均位于 `runtime/release24/` | 结果和原因 |
| --- | --- |
| `versions-initial` | seed `KeyError: version`；旧版 connected 会话/策略读取阶段失败，后续复用实际 active client |
| `versions-session` | seed 业务阳性断言失败；旧识别协议与新版目录字段差异按实际模型合同分别提供合成响应 |
| `versions-legacy-contract` | seed 出现 execution_unknown 而未满足预期两次普通发送；固定 aggregate_seconds=60，避免旧版立即额外 followup 干扰原样本 |
| `versions-new-records` | 新版真实工厂装配中的 fixture credentials/参数不匹配；过滤 executor 并只保留具体外部 readers |
| `versions-correction` | 原测试误读 native entity 的 state；真实字段为 status |
| `versions-native-status` | upgrade `AttributeError: FollowupCase has no attribute store`；实际 store 从 service 读取 |
| `versions-history-get` | Windows `WinError 206` 命令行长度超限；改为独立 Python 进程通过 stdin 执行 phase，无新增脚本 |
| `versions-stdin`、`versions-followup-factory` | upgrade 跟进阳性未形成；先补实际 reply planning=true、使用独立 `release-followup-buyer` 避免旧需求合并，再进行精确门禁诊断 |
| `versions-followup-gates` | 1F/20.87s：新16首普通消息合成响应只有 submitted，inspect固定unknown，使真实 unresolved-message gate 阻止跟进；不是时间、权限或产品错误 |
| `workbench-original` | 1F/26.21s：原 FollowupCase 身份缺少 merchant role，候选未收录；另先正常 probe 避免 recovery 来源 |
| `workbench-original-role` | 1F/26.01s：补角色后仍缺实际 evidence reader；随后只补 reader callable 返回None，保持证据unknown |
| `named-slots` | 4F/8.34s：初始未启规则的健康 readiness 应包含 no_enabled_group；没有把它当缺 reader |
| `named-slots-contracts` | 2P/2F/18.09s：roster 缺源合法形成 review 而非无记录；clarify 的 needs_handoff 不在固定模型合同内；改为合法无追问文本的 clarify 意图 |
| `versions-confirmed` | 1F/28.13s：seed/upgrade/rollback已执行，reupgrade误将原SCRM receipt.request读作action；后续对原request/receipt按各层实际shape精确关联 |

上述失败工件保留，不计通过。16的修正仅使当前新买家的 `reply:` 首普通消息在具名合成 provider 返回 confirmed/receiver_visible=false，旧 seed submitted/unknown 两样本保持原响应和原历史，不通过 SQL 或更改产品门禁解除阻塞。

## 三库四进程状态

当前精确 author node 为 `test_release_nonempty_three_databases_survive_four_separate_version_processes`。它从固定双提交各自 archive 运行 seed旧版→upgrade新版→rollback旧版→reupgrade新版四个独立 Python 进程，共用原三条 SQLite 路径，未恢复 before、删除新版 kind 或替换空库。每 phase 资源退出后对源库 mode=ro backup，源和备份均 quick_check，保存全部原始行、schema/PK、hash、PID、版本及source路径。

`versions-confirmed` 已生成 seed/upgrade/rollback 报告，但该轮最终失败，不能视为保留通过。后续 `versions-preserve` 的作者窄节点 1P/26.13s，最终测试冻结为 `82e252cb289a8d59da8fe81ff45dd42078e931cc`。SOL 独立验收另记。

| phase | PID | 普通 HTTP messenger send 数 | trade/management/SCRM 总行数 |
| --- | --- | --- | --- |
| seed | 60548 | 2，分别 submitted/unknown | 33 / 2 / 13 |
| upgrade | 30760 | 1，仅新16首reply的合成 confirmed | 98 / 5 / 25 |
| rollback | 58080 | 0 | 98 / 5 / 25 |
| reupgrade | 68128 | 0 | 98 / 5 / 25 |

12份备份和四份 phase JSON/log 位于 `runtime/release24/versions-preserve/test_release_nonempty_three_da0/phase-reports/`。`preservation.json` 记录304条按实际 PRAGMA 主键和原列比较的历史行。所有既有表、原主键、原字段均检查；新增列不替换旧列。upgrade 新增历史在旧版回退和新版再升级中同样逐行保留。

只有10条具名合法变化被允许，且分别断具体预期：

- seed→upgrade 的两条旧 demand 和两条 match_check 通过正常完整库存刷新，保留原需求/条件/数量/匹配内容，新增固定 synthetic lineage、精确 query receipt 与刷新时间；version各只加1，updated_at等于核对的刷新时间。
- 同一白名单经公开初始化重存，body/route/epoch不变，只允许精确version增量和公开策略保存时点相符的updated_at。
- 公开策略 daily3→4，同时将起止时段和unanswered_limit改为本场景所需值；完整保留旧history，精确核before/after/changes/版本/operator/reason，且仅该管理行updated_at允许落在本进程真实起止时间内。
- 新callback正常推进原群会话last_message_at/updated_at至实际最新原消息send_time。
- 三次后续启动只变SCRM schema_version行的updated_at，分别等于该phase实际启动时刻；key/value及其他列精确保留。

未对任意整表、JSON body或updated_at作通用忽略。旧原消息/raw、accepted outbox/payload/attempt、旧 submitted/unknown action及SCRM旧回执、未完 operations flow/member/window wait/lease严格保留。

upgrade 通过真实公开入口形成13两种回执、manual notice、20/21 submitted及unknown原生整改、16普通11029跟进。16核中台 `automatic_wecom_group_followup` 与 SCRM `automatic_group_followups` 两端独立占位、完整wire/action_json/receipt_json、命令11029及bound client；暂停前unanswered1和非空日quota1、公开resume后unanswered0/原quota不变，原action与双端原回执不被恢复动作升级。20核名册/controls/check/issue/违规audit及公开false-positive变化。21核不同业务键和64hex运输键、authorization/decision/target/quote、SCRM `wecom_native_quotes` 原request/receipt和中台outbound各自关联，发送时decision.record_version保持原版本。

rollback 旧公开接口核原买家需求的ID/条件/数量、原submitted/unknown动作及attempt1，以及已明确更新的policy4。reupgrade 移除13/21当前reader/verifier/provider，用真实机器GET按原键读回完整历史；仅unknown有一次中台reconcile对应的GET，provider命令/probe均设为禁止执行，普通send为0。

作者已停止本票代码写入和运行，交SOL对上述冻结对象独立验收。本文不代表合入main、部署、受管实例更新、正式合同认证、真实消息送达或25真实链路验收。
