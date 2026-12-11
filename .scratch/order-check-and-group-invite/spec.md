# 订单核对单一路径 + 群拉人自动化

Status: needs-info

## 背景

基线 `origin/main` = `03f100ef1fc190747a01687cf03d4115b7a3c7a4`，分支
`codex/order-check-and-group-invite`，工作树
`C:/Users/admin/.codex/worktrees/group-ops-order-invite`。需求确认后再实现。

1. 货源逻辑收敛：保留小程序订单状态核对，去掉群内扣一参与货源核对；
   扣一只做信息统计。
2. 小程序订单核对改为查询智联 Doris 表；订单与群内商品帖的映射关系待确认。
3. 新增群拉人：自动化策略增加前端配置，数据来自飞书多维表格，调用 WeLing
   拉人进群，拉取后回传状态。

## 现状证据

- 扣一认领：`middle_platform/group_product_evidence.py`
  `observe_claims`（`group_product_claims`，source=wecom_native_quote）。
  `_states` 中 `claims_complete` 参与 recommendable 判定缺口，
  `first_sale` 把扣一当作成交证据。
- 货源自动结束：`middle_platform/group_message_supplies.py`
  `_reconcile_claims` 把匹配的货源 `publication` 置为 `completed`
  （end_reason=native_quote_claim）。
- 订单证据：`GroupProductEvidence.recheck(event_id, reader=...)` 消费
  外部订单快照（orders/availability/original_status/orders_complete）；
  模块注明默认没有安装真实 reader，接入点是
  `Trade(group_product_reader=...)`。
- 消费方：`middle_platform/wecom_group_rules.py` 的 04/08 规则用
  `recheck(...)["recommendation"]` 判定可推荐与成交。
- WeLing 拉人：`integrations/scrm106/wecom_customer_service_demo.py`
  `proactive_group_invite`，端点 `/api/proactive-groups/invite`，
  命令 11060 `{"user_list":[user_id],"conversation_id":group_id}`；
  校验群白名单、每日额度、dry-run、已入群跳过；>40 人需对方确认。
- 飞书多维表格客户端已存在：`integrations/scrm106/scrm_high_intent_adapters.py`
  `FeishuBaseClient`（tenant_access_token + bitable 记录/字段/批量读写），
  供高意向加人流水线使用。
- Doris SQL 模式已存在：`integrations/scrm106/scrm_proactive_pipeline.py`
  使用 `chx_doris_db_global.hdp_ubu_zhuanzhuan_dw_hero_free_sale_order_full_1d`
  等表（buyer_uid/order_status/order_pay_time），凭据由桌面端窄适配器提供。
- 工作台「自动化策略」页面：`middle_platform/web/workbench/admin.js`
  `renderPolicies`/`renderWecomRules`（群回复配置与企微授权群规则）。

## 待确认清单

### 一、货源逻辑（去扣一核对）

- Q1 扣一退出核对的边界：recommendation 不再要求 `claims_complete`；
  `first_sale` 只认订单 shipment，不认扣一；货源事项是否也不再因扣一
  自动 `completed`（`_reconcile_claims` 停用或改为仅统计）。
- Q2 扣一统计口径：继续按现状记录（引用原帖、同群、卖家/买家校验），
  展示位置沿用货源详情还是新增统计视图。
- Q3 历史与运行中数据：不重放旧消息；已有 claims/已结束货源保留只读。

### 二、小程序订单 Doris 核对

- Q4 映射关系：商品帖短链/商品ID 到 Doris 订单表的连接键
  （commodity_id / seller_uid / 链接内商品ID？）。
- Q5 表与状态：智联小程序订单的具体库表，是否复用 hero 自由销售订单表族；
  订单状态到 pending_shipment/shipped/cancelled/refunded 的映射，
  availability 与 original_status 的来源。
- Q6 访问通道与凭据：One-Service 只读 SQL 还是直连 Doris 网关；
  运行端谁提供凭据窄适配器（仓库不留凭据）。
- Q7 新鲜度与失败语义：观测窗口、轮询间隔、查不全即待核不报无货；
  查不到对应商品/链接时的处理（沿用等待上架流程？）。

### 三、自动拉人

- Q8 配置位置与执行方：工作台「自动化策略」新增配置、由工作台调 SCRM
  `/api/proactive-groups/invite`，还是 SCRM 端自建配置与调度。
- Q9 多维表格：app_token/table_id、字段映射（用户标识、目标群、
  状态回写字段）、使用的飞书应用凭据。
- Q10 用户标识解析：表格里放备注名/手机号/wxid？现有
  `resolve_external_contact_by_alias` 按备注名匹配外部联系人；
  匹配不到或多人匹配时的处理。
- Q11 调度与限额：定时轮询间隔、每行顺序、每日额度、dry-run、
  待确认（>40 人）是否算完成、失败重试策略。
- Q12 回传状态：写回多维表格的状态枚举与失败原因；是否同时保留本地
  proactive_actions 日志（现有接口已记录）。
- Q13 多账号与群白名单：client_id 的选取方式；目标群是否必须在现有
  group_whitelist 内。

## Comments

2026-12-10：工作树与基线已建；调研完成，等待需求确认后再实现。

2026-12-10：按确认先实现「自动拉人」数据底座。
- 飞书知识库 space `7654558810425609440` 下新建节点「自动拉人」
  （wiki/ZVSIw5qPHivdfmkXUmQcG7Tsnh2），其中多维表格「自动拉人群成员映射」
  app_token `CynNbLb2aaxk25sDCOAcDR5bncd`、表 `tbld2T2a85tePs4c`（30 字段）。
- 自动化程序：`integrations/group_invite_sync/sync_group_members.py`
  （微伴群成员/标签客户 + WeLing 11037/11040 -> 按规范化微信昵称关联 ->
  飞书表新增/更新；拉人状态字段保留不覆盖）。README 含调度说明；
  测试 `tests/test_group_invite_sync.py` 8 例通过。
- 首次实拉：微伴 111测试群 24 人为准主表，WeLing client 2（127.0.0.1:8060）
  好友 19 人仅补充字段不单独成行；表内 24 行（已匹配 2、冲突 1、待匹配 21）。
  无飞书应用凭据时用 `--feishu-via cli`（lark-cli 用户身份写表）。
- 待补齐：微伴 Cookie、飞书应用凭据（并把应用加为表协作者）、
  WeLing 主机连通、实际群/标签选择；拉人执行与状态回写为下一步。

2026-12-10：按确认改用 WeLing 11040 群成员作为 user_id 关联主来源。
- `--weiling-group R:10865124043838999`（111测试群，WeLing 11038 会话
  群聊列表中定位）。11040 返回的 24 名群成员按规范化微信昵称与微伴 24 行
  一一对应，`微信 user_id` 全部补齐（企微 1688 段 + 个微 7881 段）。
- 11037 好友降级为兜底：仅当群成员匹配不到时用；群成员与好友同 id 时
  数据来源同时记 `WeLing群成员`/`WeLing好友`，id 不一致时写冲突说明
  （马鹏飞：群成员 7881300758995704 vs 好友 1688857632727171；汪威：
  好友列表有 2 个同名）。数据来源字段新增选项 `WeLing群成员`。
- 飞书表当前 24 行全部「已匹配」，user_id 24/24；重复运行 0 更新
  （修复 ISO 时间读回与最近同步时间抖动）。
- 测试 `tests/test_group_invite_sync.py` 16 例通过。仍未提交、未部署、
  未执行真实拉人；拉人状态枚举/回写与 30 分钟调度为下一步。

2026-12-10：按确认精简飞书表字段并补充两个字段。
- 新增微伴侧 `external_userid`（取成员 `ext_id`，企微外部联系人ID）；
  新增 `WeLing 微信昵称` 独立列，标注 WeLing 来源昵称，与微伴主表
  `微信昵称` 分开，避免后续匹配混淆。
- 删除 13 个非必要字段：所在企业/unionid/性别/邀请人/入群方式/加入时间/
  群内发言次数/最后发言时间/企业标签/手机号/好友添加时间/成员类型/
  外部联系人类型。表从 30 字段精简为 19 字段。
- 24 行全部写入 `external_userid` 与 `WeLing 微信昵称`；重复运行 0 更新。
  测试 17 例通过；仍未提交、未部署、未执行真实拉人。

2026-12-10：按确认改为「企业标签」拉取微伴客户（不再按固定群拉群成员）。
- 标签：`侠客联盟麒麟贸易群-符合标准`（ext_id
  `etgizUDQAA7fjtrmjEcTVEzoknkYn5zQ`），344 名客户，昵称无重复。
- 脚本改为仅标签路径（移除群列表/群成员调用）；行键改为稳定的
  `微信昵称|weibang:tag`；external_userid 不再写入（字段保留，后续从
  其他地方拉取）。
- 旧 24 行「微伴群成员」数据已从飞书表删除；写入 344 行标签客户，
  备注名来自 staff_relation.remark（如「首群-xxx」）。
- WeLing 侧照常执行：本机 client 2（汪威）11037 好友仅 19 人、11040
  群成员仅 111测试群 24 人，与 344 标签客户 0 交集 → 全部「待匹配」，
  user_id 暂无法补齐（目标好友在正在跑货源的企微账号上，未接入）。
  已修正 11037/11040 分页：实际返回无 total/total_page，改为按
  `has_more` 翻页。
- 测试 18 例通过；未提交、未部署、未执行真实拉人。

2026-12-10：同步接入工作台「自动化策略」（数据同步闭环，不拉人）。
- 飞书新增「自动拉人群配置」表 `tblr30zU5h5SeD4v`（群名称/微伴标签名/
  WeLing conversation_id/启用/备注），主表新增 `企业标签` 字段；已插入
  行「侠客联盟麒麟贸易群 / 侠客联盟麒麟贸易群-符合标准 / 启用」。
- 脚本升级 `integrations/group_invite_sync/sync_group_members.py`：
  群配置表模式为默认（逐行按标签拉微伴客户、11038 按群名自动回填
  conversation_id、11040 主关联 + 11037 兜底）；多 WeLing 账号组按
  11035 探测绑定 user_id 找回漂移 client_id，同人多账号命中保留先写入
  user_id；主表行键改为「昵称+标签+来源群ID」，旧裸键行一次性迁移；
  固定群模式 `--weiling-group` 保留。
- 工作台接入：`middle_platform/group_invite_sync.py`（配置校验/账号探测/
  执行封装）+ `workbench_runtime.py`（配置快照/保存/测试/立即执行 +
  进程内 daemon 调度线程，按 interval_minutes 定时跑）+ `workbench_api.py`
  四个路由（GET 快照 / PUT 设置 admin / POST 测试连接 / POST 立即执行
  admin；connected 模式返回 501）；`admin.js` 自动化策略页新增
  「群邀请同步（数据底座）」卡片（独立开关、间隔、微伴 Cookie、
  账号组增删与测试连接、最近执行结果；操作端仅桌面 admin）。
- 实机验证：账号探测 client 2=汪威、测试连接 ok；调度线程自动触发一次，
  群「侠客联盟麒麟贸易群」不在本机账号群列表 → 按设计跳过并记原因，
  主表 344 行零写入；111测试群 dry-run 全链路（342 标签客户 + 19 好友 +
  24 群成员合并）正常。
- 测试：`tests/test_group_invite_sync.py` 29 例、
  `tests/test_group_invite_sync_workbench.py` 18 例全过。仍未提交、
  未部署、未执行真实拉人；拉人执行（11060）与状态回写为下一步。

2026-12-10：hotfix 回流 origin/main，工作树同步新基线。
- 受管工作台运行快照 source_commit=2fa184fd（origin 分支
  codex/hotfix-client-refresh-manager-stop，比原 main 03f100ef 多
  client_id 漂移自动恢复 + 管理器停止修复等 5 提交）。
- 经 PR #18（CI 8 job 全绿）以 merge commit 合回 origin/main，
  新 main=3b8d01119b03e9ddcc86f8baa684c7fd04067745；
  PR #17（内容为 #18 提交子集）已关闭。
- 本工作树分支 codex/order-check-and-group-invite 无自身提交，
  已 fast-forward 至 3b8d011，本地改动原样保留；组合测试
  168 passed + 113 subtests 全绿（群邀请同步 + 工作台 + scrm106
  热修回归）。仍未提交/未部署/未真实拉人。

2026-12-10：热修快速通道部署 + 受管工作台重启（connected 链路补齐）。
- 补齐 connected 链路：workbench_api 移除 4 处 simulation-only 501 门禁；
  workbench_remote 增加 4 个代理方法；workbench_bridge 注册 4 条桥接路由并
  在后端 MiddlePlatformWorkbench 启动群邀请同步 daemon 线程；新增
  connected 代理/API 测试（330 相关用例全绿）。
- 分支推送：codex/order-check-and-group-invite @
  bd8603f3e8edcf301a2f6c358a7d58835a464f1e；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-bd8603f3e8ed，zip sha256
  EFA10375C8E1A0D6A655EF09BB7B3C5ACD98EB0765A0D8869BF0F6C1CA960F20；
  deployment.json 更新 source_directory/source_commit/snapshot_archive_sha256，
  旧文件备份 main-runtime/restart-backups/hotfix-bd8603f-20261210-200918/。
- 串行重启：backend PID 71628（19484）、frontend PID 60720（19483），
  healthz 双通过；重启前新快照 backend/ui --check 均通过。
- 现场验收（真实链路，只读+表零写入）：管理端登录后群邀请同步 snapshot 正常
  （不再 501）；test-account 实测 WeLing ok（client 2=汪威、
  user_id=1688856455833132）；启用配置并手动触发一次：ok=true、rows=0，
  群「侠客联盟麒麟贸易群」不在本机账号群列表 → 按设计跳过并记原因；
  下一次定时执行已排（30 分钟）。白名单接口 121 群、version 9 可读，
  与重启前一致。
- 全量离线测试 2265 通过、2 跳过、1 失败（integrations/scrm106/
  test_instance_registry.py::test_AC05_db_probe，本机环境问题且与本轮改动
  无关，独立复现）。未执行真实拉人（11060）、未做飞书写入。

2026-12-10：修复 connected 模式前端卡片不显示，二次热修部署。
- admin.js 两处 ctx.session?.mode === "connected" 门禁移除（卡片渲染
  renderGroupInviteSync 与动作分发 useGroupInviteSync），connected 模式
  下卡片与操作恢复可用；node --check 通过。
- 分支推送 codex/order-check-and-group-invite @
  f2a63e5cb1e6627c4d01e9997ed4952416317808；origin 门禁通过。
- 受管实例 in-place 更新：新快照 source-f2a63e5cb1e6，zip sha256
  415C513A5230345F4162C53C031B427F7919815DD87FAFF7780FA0431C464F75；
  deployment.json 更新三项，旧文件备份 main-runtime/restart-backups/
  hotfix-f2a63e5-20261210-201855/。
- 串行重启 backend PID 21960（19484）/ frontend PID 9424（19483），
  healthz 双通过；重启前 backend/ui --check 均通过。
- 验收：19483 下发 admin.js 已含「群邀请同步（数据底座）」卡片且
  connected 门禁清零；管理端登录后 snapshot 正常，重启前保存的配置
  （enabled=true、Cookie、账号组）与 last_run 完整保留。

2026-12-10：自动拉人（手动触发）功能落地并热修部署。
- 同步核心：主表新增 user_id来源账号 / 拉人时间 字段（飞书 schema 已同步
  创建，拉人状态选项更新为 待拉取/已在群/待确认/失败/已在群跳过）；
  merge_account_rows 记录补数账号；拉人时间/状态在同步时保留不被覆盖。
- 拉人执行器 run_group_invites：读群配置表（conversation_id 须 R: 开头，
  否则 fail-closed 跳过）+ 主表「待拉取/失败」候选（待确认只做只读复核
  升级），按来源账号调 11060，11040 复核后回写状态与拉人时间；单次/每日
  上限（默认 20/100），干跑只出选人清单、不调用 WeLing、不写表。
- 工作台接入：独立开关（默认关）+ 单次/每日上限 + 立即拉人 + 干跑选人 +
  最近执行展示；API/远端代理/桥接 3 组路由补齐，connected 链路直通。
- 离线测试：新增 tests/test_group_invite_executor.py 与工作台/API/代理/
  connected 用例；相关 51 例全绿，全仓 2170 通过、2 跳过（除已知无关的
  test_AC05_db_probe 外无失败）。
- 分支推送 codex/order-check-and-group-invite @
  3c6dd720389b511a713d2b13d51d5e3f7a0b80f9；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-3c6dd720389b，zip sha256
  C86745C9C8C67165190A9E7FEB3E654031FB8D8BA67353355CB79F96EEE2F656；
  deployment.json 更新三项，旧文件备份 main-runtime/restart-backups/
  hotfix-3c6dd72-20261210-213739/。
- 串行重启 backend PID 75084（19484）/ frontend PID 32416（19483），
  healthz 双通过；重启前 backend/ui --check 均通过。
- 现场验收（真实链路，只读）：19483 下发 admin.js 已含「自动拉人（手动
  执行）」卡片；管理端登录后 group-invite snapshot 正常（默认关、20/100）；
  干跑选人真实执行 ok=true：0 候选，按设计提示「侠客联盟麒麟贸易群」
  conversation_id 未填写（须 R: 开头）；群邀请同步配置（版本/账号/Cookie/
  下次执行）重启后完整保留。未执行真实 11060 拉人，111测试群试拉等用户
  后续授权；侠客汇真群未触碰。

2026-12-11：自动拉人独立定时调度（与数据同步分开）热修部署。
- 后端 group_invite 配置新增 interval_minutes（默认 60，范围 5-1440）；
  WorkbenchRuntime 新增 group-invite-schedule 独立 daemon 线程
  （_group_invite_loop），按间隔触发 _run_group_invite("定时触发")，
  与群邀请同步的 group-invite-sync 线程互不影响；snapshot 增加
  next_run_at；close() 停线程并 join。
- 前端「自动拉人」卡片改为「定时 + 手动」，新增「拉人间隔」输入，
  footer 显示「下次定时 · 今日已用」；保存 payload 带 interval_minutes。
- 测试 tests/test_group_invite_sync_workbench.py 更新默认值/校验/定时触发
  用例，并修复 test_manual_run_records_failure_offline 竞态（save 移入
  patch 上下文）；目标套件 3 连跑 44 passed，相邻 63 passed。
- 分支推送 codex/hotfix-group-invite-schedule @
  4bcebd14a372c34dc08a08f1ddacb247baaecbd1；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-4bcebd14a372，zip sha256
  E1B450FE414D2412492A4A68090026D913351A229B61FF6D5F504F9295025767；
  deployment.json 更新三项，旧文件备份 main-runtime/restart-backups/
  hotfix-4bcebd14a372-20261211-115606/。
- 串行重启 backend PID 26920（19484）/ frontend PID 29752（19483），
  healthz 双通过；重启前新快照 backend/ui --check、node --check 均通过。
- 验收：19483 下发 admin.js 含「自动拉人（定时 + 手动）」「拉人间隔」
  「下次定时」；管理端 group-invite snapshot 返回 next_run_at 字段
  （当前未启用 → null），group-invite-sync 独立调度继续（interval 10，
  next_run_at 已排）。未开启自动拉人、未调用 11060。

2026-12-11：修复「拉人间隔」无法配置，二次热修部署。
- 根因：admin.js GROUP_INVITE_FIELDS 白名单漏了 interval_minutes，
  updateDraft 不更新草稿，保存始终发默认 60（现场历史 v3-v7 均 60）。
- 修复：GROUP_INVITE_FIELDS 增加 interval_minutes: "拉人间隔"（1 行）。
- 分支推送 codex/hotfix-group-invite-schedule @
  cc32e19f0f1b7b20632ebeef807c58ac11646857；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-cc32e19f0f1b，zip sha256
  936ADCAD6D38515B87F60FC76EC9DF7E7DE330658326213E2A44005881BD27F7；
  旧文件备份 main-runtime/restart-backups/
  hotfix-cc32e19f0f1b-20261211-122206/。
- 串行重启 backend PID 16300（19484）/ frontend PID 63828（19483），
  healthz 双通过；重启前 backend/ui --check、node --check 均通过。
- 验收：19483 下发 admin.js 含修复后的 GROUP_INVITE_FIELDS；管理 API
  PUT settings interval_minutes=5 保存成功（version 8，enabled=false），
  后端 5-1440 校验通过。未开启自动拉人、未调用 11060。

2026-12-11：首次真实拉人执行 + 开关按钮渲染修复，三次热修部署。
- 真实执行（手动触发，用户授权）：配置 enabled=true、间隔 5 分钟、
  单次 30、每日 500。11060 调用 30/30（全为 大麦 行），11040 复核
  26 人已在群、4 人待确认、失败 0；每日计数 30/500，下一轮定时已排。
  本机汪威仍不可用（client 探测失败），未影响本轮。
- 前端修复：自动拉人/群邀请同步开关切换后 ctx.render()，使
  「立即拉人 / 立即执行一次」按钮状态即时更新（此前需保存或刷新）。
- 分支推送 codex/hotfix-group-invite-schedule @
  b54092377522617878ec64c5dc29e10ec7916547；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-b54092377522，zip sha256
  639EA2C49B7C8326265D95E5F5D24064187A927B5FAA8843A7590140918E95AB；
  旧文件备份 main-runtime/restart-backups/
  hotfix-b54092377522-20261211-123519/。
- 串行重启 backend PID 20560（19484）/ frontend PID 70984（19483），
  healthz 双通过；重启后配置、last_run、每日计数与定时节点均保留。

2026-12-11：临时接管批量拉人执行完毕（含侧边会话补写的 75 行）。
- 接管方式：开关保持开启但间隔临时调为 1440 分钟（不自动跑），
  单次上限临时 20，由本机驱动器逐批手动触发；批间休息 40 秒
  （约 1.5 分钟一批）控制频率。
- 执行结果：候选 75 全部拉完，11060 调用 74 次（20+20+20+14），
  失败 0；今日累计 292/500。飞书主表 293 行最终状态：已在群 197、
  待确认 95、已在群跳过 1，无待拉取/失败/空状态。
  本机汪威账号仍不可用（11035 探测失败），全部走大麦/小麦。
- 配置已恢复：enabled=false、间隔 5 分钟、单次 30、每日 500
  （version 14）；定时开关关闭，不再自动执行。
- 待确认 95 行待对方进群后，由后续任意一轮执行（手动或重新开启
  定时）11040 复核升级为「已在群」。

2026-12-11：修复 connected 模式未启动自动拉人定时线程，四次热修部署。
- 根因：MiddlePlatformWorkbench（受管实例 connected 后端）的 __init__
  只启动 group-invite-sync 线程，未初始化/启动 group-invite-schedule
  线程；定时开关在受管实例上从未真正调度。
- 修复：__init__ 增加 _invite_wake/_invite_stop 并启动 _invite_thread
  （与模拟模式 WorkbenchRuntime 一致）。相关测试 144 passed。
- 分支推送 codex/hotfix-group-invite-schedule @
  2bbf3f7b08e907e3d2e86670578bdc778f5bcddd；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-2bbf3f7b08e9，zip sha256
  21B0726054F6A25B49DD63BA442ABFAF5F1CD5A2AF3DD7F59233806219694800；
  旧文件备份 main-runtime/restart-backups/
  hotfix-2bbf3f7b08e9-20261211-132026/。
- 串行重启 backend PID 55664（19484）/ frontend PID 69996（19483），
  healthz 双通过。重启后自动拉人定时立即触发一轮（定时触发，
  calls=0、candidates=0），复核升级 41 个待确认 → 已在群；
  next_run_at 5 分钟后。飞书主表当前：已在群 238、待确认 54、
  已在群跳过 1。

2026-12-11：新增「群成员实况」表同步（11040 实测名单 + 连续3轮退群 + 双向对账）。
- 飞书：新建表「群成员实况」tblyQGCaaHwFqQZO（18 字段：身份/群归属/入群事实/
  在群状态/核验元数据/对账），补「缺席轮数」；成员映射补反向 link「实况关联」；
  群配置表补「内部账号 user_id」补充清单列（账号组内账号自动识别，无需重复填写）。
- 逻辑：每轮数据同步复用 11040 全量结果写实况表（多账号并集、先写入优先）；
  同一账号连续 3 轮成功扫描缺席才标「已退群」，账号离线/空名单不计轮，扫到即清零；
  与成员映射双向对账：在群升级「已在群」、已退群勾「是否已退群」、
  无匹配标「拉人表外成员」，两侧互写 link。邀请人类型自动比对账号组探测 user_id。
- 验证：tests/test_group_roster_sync.py 10 个离线单测 + 既有 53 通过；
  真实飞书写入冒烟（探针行已删）；lark-cli 返回结构探测（record_id_list，临时表已删）。
- 分支推送 codex/hotfix-group-invite-schedule @
  95e9f14（实况同步主体）+ d869db8（内部账号自动识别）；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-d869db82b427，zip sha256
  53CBF7FA7215A1DDD9AEBEA9D2833C29AD8B30E2A49018B0FE3EBA0310502AD6；
  旧文件备份 main-runtime/restart-backups/hotfix-d869db82b427-*/。
- 串行重启 backend PID 62268（19484）/ frontend PID 11112（19483），
  healthz 双通过；重启前 backend/ui --check、node --check 均通过。
- 现场验收：重启后数据同步自动触发首轮实况同步：实况表 309 行全「在群」，
  对账 276 已关联 / 33 拉人表外成员；邀请人类型 内部员工 288 / 群成员 21；
  成员映射「已在群」238→276、待确认 54→27，276 行写入「实况关联」。
  未手动触发拉人；自动拉人开关保持关闭。

2026-12-11：实况表内部员工口径落地（成员身份 + 邀请人类型按名单重算）。
- 名单 21 人（汪威剔除）：19 个昵称精确匹配；模糊匹配 2 个——福尔摩斯雨
  →福尔摩思雨；侠客汇-官方资源顾问→紫微（WeLing 群内昵称
  侠客联盟.交易顾问，拉了 V 进群）。
- 实况表新增「成员身份」字段（内部员工/商户）；348 行回填：
  21 内部员工、327 商户。
- 邀请人类型按内部名单重算：323/25 → 338 内部员工 / 10 群成员；
  boni 拉的 13 人、紫微拉的 V、V 拉的 🥥、boni 拉的福尔摩思雨改判内部邀请，
  剩余 10 行才是商户拉进来的人。
- 代码：sync_group_members.py USER_CONFIG 增 internal_employee_nicknames
  （含「侠客联盟.交易顾问」别名），每轮自动维护成员身份与邀请人类型；
  离线测试 94 passed。

2026-12-11：实况表内部员工名单热修部署。
- 分支推送 codex/hotfix-roster-internal-members @
  26996d2c164e2a7e5873f1bef82b7651e2d3b67c；origin 门禁 fetch 通过。
- 受管实例 in-place 更新：新快照 source-26996d2c164e，zip sha256
  A4F38F48E6608602F8C5623FA85EE8B710D83D2740154D6D72F4842880E04951；
  deployment.json 更新三项，旧文件备份 main-runtime/restart-backups/
  hotfix-26996d2c164e-20261211-183729/。
- 串行重启 backend PID 66796（19484）/ frontend PID 62908（19483），
  healthz 双通过；重启前新快照 backend/ui --check、node --check 均通过。
- 验收：running.json source_commit=26996d2c164e；healthz 双 ok；
  下一轮数据同步起按 internal_employee_nicknames 自动维护成员身份与
  邀请人类型（数据侧已手工回填：21 内部员工 / 338 内部邀请 / 10 群成员）。

2026-12-11：商户换号联动（换号记录表 + 主表冻结/继承）开发完成，待部署。
- 飞书：新建「商户换号记录」tblvfggUKwDgqtGA；成员映射补「换号指向」
  （旧号冻结标记）/「换号继承」（新号继承来源）两列。
- 字段分工：人工必填 旧微信昵称/新微信昵称，选填 备注；系统自动回填
  旧/新微信 user_id、状态（待确认→已生效）、生效时间（立即生效）、
  匹配说明。
- 联动规则：两条昵称都匹配到主表唯一行 → 已生效：旧号行写换号指向并
  从自动拉人候选排除（swapped_away），新号行写换号继承并在拉人状态为
  空/待拉取时继承旧号状态；匹配不到保持待确认并写明缺失侧。
- 微伴标签口径：新号打主口径标签即可；旧号标签可留可删，换号判定只读
  飞书表。
- 离线测试：新增 tests/test_group_account_swap.py（6 例），相关 100 passed。
