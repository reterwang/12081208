# 08 本群原帖显式复核、认领语义与事件来源授权

## 交付范围与冻结

- 唯一 Run：`run_9a35a14b3d78`；总 PR #10。本机接力 owner `/root/review_04_final`，没有新造 Orca Task/Dispatch 或 PR。
- 固定产品基线：`9cebdd67d680f449c099e0dccd130fbbdae9e206`。
- 执行树：`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-08`；票分支 `codex/connectivity-local-08`。
- 最小产品冻结：`712748826944bed0ee69bbf4dc4f4d7cf6b31477`，提交带 `[skip ci]`。后续仅补实际浏览器测试助手、接入说明、本证据，并合入主控指定的纯协调 `02c3bc2434592e7ec88e313d488a3ff177aba563`；最终产品须与该冻结逐文件相等。
- 只改正式授锁的10产品文件、6个既有测试文件及2个新增测试文件；说明限 `docs/integrations.md` 与本证据。`wecom_new_seller.py`仅消费新的认领投影，未实现19窗口、模板或执行改造。

## 已贯通的行为

正常持久 SCRM 合成回调经过原文、outbox、标准 `full` 与真实 `TradeRecognizer` 装配进入 connected 群货盘。单帖 `POST group-product-posts/<event_id>/recheck` 从工作台 API、remote、bridge 到具名 `recheck_group_product_post`，客户端仅交 `expected_revision`。实际关联和操作者来自服务端原帖及认证会话，沿用同源、CSRF、运行锁与角色保护。

版本复用原帖及证据记录版本与白名单 epoch；过期返回409且零 reader。读取返回后再次核对原帖版本、完整关联与 epoch。读取期间撤群不会保存正向资格；重新启用也不放行旧帖。GET、展开、刷新只读取已保存投影，显式复核不运行批次、不排通知、不调用平台执行、不发送或新造原帖。

页面显示我方读取时间、源观测时间、来源与订单/认领覆盖。缺订单数组、缺覆盖、旧观测、来源无权、超时及错关联保留 unknown；历史待发货、认领、发货事实不因读源失败、空历史或退款消失。seller提取待核仍可读取负向事实，但 `product_id=None` 且不升级推荐资格。

原生精确引用另一个稳定商户原帖并独立回复 `1/１/一` 为 `first_sale.state=claimed`，显示“已认领”；严格关联 shipment 才为 `confirmed`。两种事实都排除推荐并抑制新卖家提醒。公共 `GroupProductPosts.recheck()`按当前完整路由与 epoch检查已持久接受的认领，不等待批次识别；身份/引用缺口不能被外部 `claims_complete=true` 抹去，批次变 processed 后仍须核实。

`/api/events` 对普通消息来源、catalog、membership三种真实 Bearer 静态分权。独立可选 `catalog_key_file` / `membership_key_file` 默认未配拒绝，长度/字符及与其它已配置凭据互异均校验。普通消息凭据和页面会话不能发布业务变化；已认证但越型403、未知身份401。仅服务端 `sandbox_enabled` 保留其既有同 key 合成回投，载荷 source/synthetic 或 full来源标签不授予权限。保留合法 catalog刷新、membership处理、去重及重启阳性。

## 公开红绿与修正

每次先从公开入口固定反例，再实现最小修正，未直接改库或调用私有投影来造成功。

| 反例 | 实际失败 | 修正后依据 |
| --- | --- | --- |
| 正常群货盘没有显式复核版本/入口 | 首红1 failed，缺 `recheck_revision` | SCRM→full→connected完整主链、精确 key、409零额外读取与重启通过 |
| 已接受但尚 waiting 的原生1认领被 reader complete忽略 | 首个pending claim红1 failed/1 passed，错误为recommendable | 三种字符都为claimed/excluded，批次保持waiting、零新增执行 |
| reader回退到更早观测仍沿用旧正向资格/读取时间 | 红1 failed，仍recommendable/no_evidence | 记录本次read_at和stale_observation，资格unknown，保留上次已接受源时间 |
| 未知role认领变processed后缺口消失 | 红1 failed，变recommendable | 再核实已接受认领而不按processed跳过，缺口继续unknown |
| reader TypeError/KeyError未闭环 | 红2 failed/2 passed，connected分别503/404 | 与既有外部证据错误边界对齐，持久失败与read_at，旧正向资格清除 |
| UI无显式按钮 | 首红1 failed，缺group-product-recheck | 正常按钮、只传版本、防重复、409不自动重试、claim独立与两类时间通过 |
| 复核401后重登永久busy | 红1 failed，仍显示复核中 | 登录状态清理时重置复核状态，重登可再次复核 |
| 普通消息key伪造catalog/member | 2 failed→2 passed | 两类具名key与错类型/未知身份/页面会话/去重/sandbox阳性通过 |
| 新来源配置缺字段/凭据复用 | 2 setup errors；36 failed→40 passed | 配置、独立密钥、长度字符和互异保护完成 |

事件子slice另捕获非ASCII未知Bearer触发TypeError，经公开红测改为字节常量时间比较；未输出凭据值。

## 五处相邻兼容与保留阳性

首次必要相邻矩阵为 **71 passed、5 failed、101.96秒**。主控逐项批准精确断言更正，原危险条件保留，没有把reader覆盖补齐来变绿：

1. `tests/test_workbench_group_product_evidence.py::test_unverified_claims_do_not_bind`：保留所有外群/外绑定/身份未知/无权等原输入；复核仍unknown并保留本地claim缺口，不能被reader置为no_evidence。
2. `tests/test_workbench_group_product_evidence.py::test_bad_association_and_old_status_cannot_supply_a_new_post`：错关联、旧观测均unknown；后一次显示独立stale_observation，撤绑定后的空列表/KeyError与原无成交覆盖阳性保留。
3. `tests/test_workbench_wecom_new_seller.py::test_pending_quote_at_submit_persists_claim_and_blocks_reminder`：原名 `test_pending_quote_at_submit_blocks_without_03_mutation`。保留送前晚到原生认领输入，现由公共recheck持久claimed/transaction_claimed，保持零发送。
4. `tests/test_workbench_wecom_new_seller.py::test_ineligible_target_does_not_consume_quota[off_shelf]`。
5. `tests/test_workbench_wecom_new_seller.py::test_ineligible_target_does_not_consume_quota[pending_shipment]`。

后两例仍注入原 `quote_status=None` 的独立1；当前及下一帖均因历史认领覆盖不足而不发。原“下一合法帖可发且未占额度”的目的另用独立配对阳性 `test_verified_non_quote_preserves_quota_for_next_eligible_post[off_shelf/pending_shipment]` 验证：明确原生 `quote_status=none` 的1不产生引用缺口，首帖不可推荐不耗额度，下一合法帖submitted。没有篡改原反例或删除后续阳性。

其它获准兼容仅把纯claim的confirmed改为claimed并保留乱序/重投/重启与排除；seller待核的零reader断言改为显式负向读取一次，原多件、blocked/resume、无publication/平台执行/外发均保留。合法HTTP业务fixture只替换为对应可信来源key。

## 最终离线验收

使用主控隔离Python `runtime/connectivity-acceptance/venv/Scripts/python.exe`；清理继承的业务、模型和浏览器覆盖，保留Orca会话。仅临时合成资料、禁真实网络与执行替身，不使用正式库、群、凭据或模型。

冻结产品的最终8文件专项/相邻矩阵 **185 passed、0 failed/errors/skipped、159.77秒**：新增connected证据、UI、既有证据、原帖、新卖家，以及HTTP来源授权、白名单、标准full runtime。JUnit：主控树 `runtime/connectivity-acceptance/08-7127488-final.xml`。包含合法membership接受/重复、sync_membership、重启重复无二次执行，及catalog旧普通业务阳性。

同产品规则/送前/CSV必要接缝 **14 passed、0 failed/errors/skipped、11.39秒**，报告 `runtime/connectivity-acceptance/08-7127488-rules-seams.xml`。范围仅 `test_uses_only_scoped_rechecked_originals_and_reloads_late_replies`、`test_rechecks_late_accepted_reply_between_distinct_actions`、`test_recent_valid_claim_excludes_product_even_through_another_post`、`test_unknown_inventory_or_claim_does_not_reply` 的参数展开。未重跑07全套、12全矩阵或整仓。

## 实际 Orca 浏览器

同一冻结产品新增专用实际浏览器用例 `test_actual_connected_browser_rechecks_originals_and_separates_claim_from_shipment`。显式 `ORCA_CONNECTIVITY_GROUP_PRODUCT_BROWSER=1`，主控核实selector为 `path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`；CLI实际回执确认成功。仅随机回环fixture `127.0.0.1:5719`，没有focus、触碰受管端口或原实例。

首条运行命令的PowerShell `--junitxml`表达式被拆为参数，**0 tests ran**且未起服务；修为独立路径变量。随后实际浏览器首次执行 **1 passed、0 failed/errors/skipped、65.69秒**，正常登录、展开原帖、点击复核，验证可推荐、缺orders未知、待发货排除、shipment confirmed、超时后保留历史，以及原生１的claimed和重启只读。共6次显式reader，原文/短链保留，零外发。

主控工件目录 `runtime/connectivity-acceptance/08-7127488-browser/`：

- `browser.xml`：实读1项、零失败/错误/跳过。
- `group-product-browser-log.json`：无error，末项 `closed=true`，页 `478f5b25-8d8d-4cf6-9333-3ad752870f8b` 只在本测试创建并最终关闭。
- `group-product-browser-receipt.json`：保存临时origin、两个原帖与reader计数。
- 已从Orca截图临时目录复制并保留 `recommendable.png`、`shipment-after-read-failure.png`、`claimed-after-restart.png`，后者已实际查看，原帖摘要显示“排除推荐 / 已认领”。

finally关闭自建页面、服务、socket并join线程；事后只读核对5719无监听。

## 正式依赖与交付边界

本方接线和合成证据通过不表示正式提供方已接通。正式原帖→商品关联、订单/待发货/发货/退款历史、全量认领覆盖及可信源观测仍须按既有external-dependencies独立验收；不以07库存complete或reader替身证明正式订单历史。09继续承担真实membership来源核验和整票成员同步，19继续其业务窗口/模板/执行落地。

CI按用户要求豁免，未查询、触发、重跑或等待Actions，未执行不计通过。仅票分支交付；不合main、不部署受管工作台、不启真实规则、不碰19483/19484/18082/18079或正式SCRM/群/模型/平台/通知。主控独立验收、串行集成及push精确读回后才释放整票锁，本证据不自行关闭正式外部缺项。
