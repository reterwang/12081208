# 03 公共配置与两段计划合同

本合同由工单 03 建立，供 04–13 接续。当前只实现 S03 `publication_link_missing` 的固定正文；变量、S04 多违规、不同引用作者与艾特对象、人工补艾特和其他场景不由本合同的存在推定完成。没有新增配置库或发送器。

执行时点补充（2026-12-08 21:41 +08:00）：01–03已由唯一PR #13的完整head `b732b04d94b4e56e8e2f8200a9d6d83496c604f2` 交付且跨平台CI通过；本合同末尾“PR尚未创建／本轮不派”为发布前历史。04现已在laptop32按该SHA开工，Dispatch `ctx_df422e0f2a6d`，尚未签收，不能据此宣称变量合同已经实现。需求和03冻结／身份／证据边界保持不变，当前主控、Run及后续验收见[持续执行安排](continuation-plan.md)。

## 配置入口与数据

前端入口：“自动化策略 → 群回复配置 → 商品帖缺少合规链接”。先选通用配置或完整四维授权路由，分别编辑 `quote_enabled`、`mention_enabled`、`quote_text`、`mention_text`。每项本群 `override` 优先于通用值；`inherit` 保留本群备用值。保存不启用巡检或发送能力。

后端服务为 `service.reply_configuration`，复用业务 `TradeStore` 的 `wecom_reply_configuration` 实体，键为 `publication_link_missing:global` 或场景加精确 `route_key`。不修改原首查模板的存储格式。

| 操作 | 方法与路径 | 语义 |
| --- | --- | --- |
| 读配置 | `GET /api/workbench/wecom-reply-configuration` | 返回通用值、授权路由、备用值、逐项有效值及来源 |
| 预览草稿 | `POST /api/workbench/wecom-reply-configuration/preview` | 与保存和运行使用相同解析器；不写库、不发消息 |
| 保存 | `PUT /api/workbench/wecom-reply-configuration` | 需要配置角色和 CSRF；双版本 CAS；写配置及审计 |

请求包含 `scenario`、`route`（通用为 null）、`values`（完整四项）、`modes`（通用为空对象，本群完整四项 inherit/override）、`expected_version`、`expected_global_version`。冲突返回 409 并保留前端草稿；切换群不刷新另一份脏草稿的版本。

`admin`、`reply_admin` 可保存，`operator` 仅查看和预览。转发保留真实角色，配置账号使用最小配置视图，不能改业务启停或获取通用业务快照。移动端只读。

正文上限 2000 字，允许正常数字、网址、换行和制表。开启段不得为空或含尚未支持的花括号占位符；关闭段可以为空且保留备用正文。先继承再校验；全局保存也检查其对继承群的影响。04 扩展此解析接缝，不另建模板执行器。

## 冻结与实际消费

`plan(route)` 返回 `scenario`、四项有效值、`valid/reason/errors`、`config_versions={global,group}`、逐项 `sources=global_default|group_override`。群消息进入巡检时将该计划冻结进 `posting_check.payload.reply_plan`；缺链接判定复用同一快照写台账及提醒动作。保存仅影响后续新触发，已排队和旧 unknown 不换正文、不补发。

解析损坏配置或权限异常时冻结无效计划，继续登记违规及计数，整组禁止发送；不回退旧固定正文。全关同样保留巡检、违规、计数及货源隔离。关闭段在超时和坏回执下仍是明确关闭，不显示为发送结果未知。

| 引用 | 艾特 | 实际执行 |
| --- | --- | --- |
| 开 | 开 | 11068 引用提交确认后再执行 11069；引用未知停止后段 |
| 开 | 关 | 只有 11068 |
| 关 | 开 | 只有 11069；主动关闭引用不算失败 |
| 关 | 关 | 不进入发送通道，后台记录照常 |

当前 S03 的引用对象、艾特对象都由同一已接受原帖及原作者确定；不能从前端指定其他人。原群、绑定、账号、原帖、成员、时效、启用代次、暂停和独立机器凭据检查保持生效。

工作台的动作回执抽屉分别展示引用目标的原消息 ID、艾特对象的成员 ID、引用与艾特两份冻结快照正文、各段结果及配置版本／来源。关闭段显示“配置关闭”和备用正文，不能误显示成待核发送；缺少身份仅显示未提供，不从正文猜目标。抽屉使用该动作冻结计划，不因后续保存配置而改写旧正文。动作详情与 state 都采用同一只读 `action_view` 结果投影，中断后的精确账本核对只增加展示证据，不改写动作或续发。

## SCRM 接缝与证据

复用 `POST /v1/channel/wecom-test-purchase-quote`，以 `purpose=posting_publication_correction`、`reason=publication_link_missing` 区分 S03。在旧字段外，配置请求成组增加严格布尔的 `quote_enabled/mention_enabled` 与字符串 `mention_text`；引用正文继续使用 `text`。新增字段进入请求指纹，既有未带字段请求的指纹与持久结果保持兼容。S04 不接受这组新字段，保持旧固定行为直到 06。

两段计划的聚合结果信封保留 `operation=native_quote_then_mention`，无论启用几段；实际步骤和原生命令由 `steps` 明确。关闭段为 `state=not_sent, reason=configured_disabled, proof_level=none`。仅引用的普通求购合同仍可使用 `operation=native_quote`，不混淆这两类合同。

每一步提交前先持久占位，提交后保存受限回执。引用未知仅可在同次有限等待内使用精确账号、客户端、消息游标、引用目标和完整当前正文的本机出站 echo 核实后继续；后续 inspect 只补证据，不续发。初始进行中还没提交任何消息段时返回 unknown，不能报确定未发送。引用已提交而艾特未完成为 partial；submitted、local echo 与收件人可见保持分开。

离线 `WeComGroupOutbound` 按原提醒键加 `:quote/:mention` 分段持久化；进程中断后工作台只读投影精确路由及来源匹配的账本，不改写原动作或续发。LocalPostingRemediation 没有这类离线账本时保持原持久结果。

## 下游实施边界

- 04：扩系统字段、用户文字变量及场景字段目录；沿用当前配置、版本和冻结计划。
- 05：让 S01/S02 和 Excel 实际消费者使用统一范围及四组合；本批只复用首查已有继承与可选艾特，Excel 正文仍是原专用生成。
- 06–08：扩分类与独立配置，复用一原消息一提醒身份及台账，不扩大正常交流的违规范围。
- 09：分别核验引用原帖作者与艾特求购者；当前 S03 同作者约束不能直接解除。
- 10：新卖家的旧配置可显示继承，但原 `WeComNewSeller._evaluate` 仍直接读 `new_seller_text`；实际有效正文消费须在该单接通，不能把本批配置解析当成扶持发送已完成。
- 11/12：接通变化跟进及共享裁决，不以新变化 token 替代发送资格。
- 13：人工补艾特只针对引用已成功且艾特明确未发，复用原快照和身份；本批没有人工补发入口。

01–03 当前已签收为 `accepted-offline`，源码阶段提交为 `db89305ef056799dbd8cf0bc00d5c628ef8edbaa`，并非最终文档交付 head。接棒固定首批 PR 经 Sol 验收的准确完整 head SHA；最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准，Worker 开工再核实身份可取。PR 尚未创建、CI 尚未运行，本轮不派 Orca 或 04+。每次更新重新核对差量、前置与必要回归；PR 号或移动分支不能替代准确对象。部署、重启和真实群闭环另行执行，不由本批离线验证推定。
