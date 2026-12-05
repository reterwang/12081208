# 10 卖家报售、状态操作与核对：作者实施与隔离验收

日期：2026-12-05，Asia/Shanghai。产品与永久测试已冻结，等待 Sol 独立审查和指定协调提交后集成；正式提供方依赖仍缺，不关闭整票。CI 按用户本轮决定豁免，未查询、触发、重跑或等待，不计通过。

## 版本与授权范围

- 沿用 Run `run_9a35a14b3d78`、唯一总 PR #10；本机接手，无新远程 Task/Dispatch。
- owner `/root/review_04_final`；独立票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-10`，分支 `codex/connectivity-local-10`。
- 开工 BASE `e381ac23a46144fccc801ea5b09d77d260ca6a8b`，开工核对 HEAD 和干净状态。
- 产品及永久测试冻结提交 `80f9837408bc07faebeb73f30cb9ce7812f0d19b`。测试补充提交 `738ee9ee45ac9f297bf55c5f4d2349cb160ed400`，相对产品提交只有新后端专项文件的浏览器助手、imports 和具名 timeout 用例修正；产品无变化。两提交均含 `[skip ci]`。
- 产品提交相对 BASE 恰 12 文件：产品 `business.py`、`contracts.py`、`sandbox_state.py`、`workbench_bridge.py`、`workbench_runtime.py`、`web/workbench/app.js`；新增两份报售专项；精确相邻测试 `test_trade_business.py`、`test_trade_reply_routing.py`、`test_workbench_bridge.py`、`test_workbench_membership_sync_ui.py`。全部产品路径在 `middle_platform/`，全部测试路径在 `tests/`。
- 主控逐项批准 SandboxBackend 的 mark_sold 专用查询、执行、核对和版本分支，具名旧业务阳性，以及 09 UI 的旧 mark_sold proof 参数和弱 proof 拒绝配对。不修改通用 SandboxState 的 `_perform/_inspect/_receipt`、其它 adapter 默认可信度或会员/消息合同。
- 本次文档仅 `docs/seller-intake.md` 及本文件。未修改 14 独占的 `docs/integrations.md`，未写主控票、账本或 dispatch。没有追 latest、合入本机其它 tip、push 或合 main；最终交付合指定协调 tip 待主控指令。

## 已实现公开行为

05 正常 managed sell 仍只有持久原帖，`publications=[]`、零平台写。本人报售从原文字面短链或已有本人发布记录关联同四维路由、当前 epoch、唯一持久原帖，再消费 08 当前唯一商品证据；07 查询限定 viewer=本人、seller=本人、group=原群，不以全库存或机型相似推断。显式 publication 失败不回退其它帖，显式 product 冲突拒绝；错作者、错群、歧义、多件待核、数量不可靠等均不能 execute。

仅合法报售才稳定物化本地 `seller_report_anchor`，保留原帖事件、原消息、原批次、短链、route 和关联 revision。原帖证据 revision 不充当库存 CAS。锚点在普通 publication 决策入口只读，不能恢复为新发布；重复入站或重启不建第二锚点。报售记录保持 `source=seller_report`、`platform_order=false`；独立聊天认领 `1` 不触发报售。

读库存的 permission_checked 不能推出写权限。内部同次 snapshot 须显式带 `sale_permission`：`operation=mark_sold`，明确 allowed/current，同 scope、本人卖家、原群和已有 route，列出具体商品与实际 expected_versions，来源与查询回执同权威。商品子集逐项核验，不接受通配许可。准备、排队派发前及人工 retry 重核当前资格、来源、关联、数量、库存版本和原 reservation；排队变化零 execute。既有跨群共享 stock 别名保护保留。inspect 核原动作效果，不要求已执行后的库存仍停旧版本。

execute、自动 inspect、人工 inspect 统一有限 `sold_receipt` 归一：核 operation、scope、原 action_key、本人卖家/群、精确商品、数量、all_sold、expected_versions、当前 attempt、权威来源、permission_checked、effect_verified。只有裸 confirmed、submitted/accepted、错目标、消息 definitely_not_sent 或超时不确认；partial/conflict 保留安全原 state，但动作未知且不全量投影。每次 execute/inspect 的安全回执和判定先追加不可变 audit，再更新当前结果，丢弃 access_token、vendor_payload 等。

unknown/submitted 不重复 execute；无结论核对保留原 submitted。只有 inspect 明确未执行、关联与当前 attempt 核验、明确允许原键重试的 blocked，才开放非空原因人工 retry；再次核当前资格，沿原键继续。local preflight 未提交不能伪造 provider 同键重试许可。确认只投影一次。

正常记录抽屉按 operation 显示「卖家报售」，包含原帖、精确商品、报售数量和旧库存快照、写权限依据、提交前复核、同动作核实及有限安全历史；锚点可开原动作，不增加任意商品写面板。沿既有角色、CSRF、expected_version 和必填原因；409 刷新保留草稿且不自动重提。GET、展开、刷新只读。

## 最终验证与报告位置

报告根统一为 `C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/`。使用该根 `venv/Scripts/python.exe -m pytest ... -q --tb=short --junitxml=<报告>`，`PYTHONDONTWRITEBYTECODE=1`。各矩阵分列，不相加成全仓或最终通过总数。

| 范围 | 实际结果 | XML，均相对上述绝对报告根 |
| --- | --- | --- |
| 固定 738ee9e 两份新报售专项：46 个标准 full/connected 行为及 20 个 UI 行为 | 66 passed，0 failed/errors，1 opt-in actual browser skipped，148.76 秒 | `10-final-sold-v2.xml` |
| 固定产品 80f 原卖家报售、共享库存预留、桥接与 runtime supplier 必要接缝 | 19 passed，0 failed/errors/skipped，30.10 秒 | `10-final-seams.xml` |
| 固定 738ee9e 的 05 原帖零写、08 current 只读、09 原动作及完整会员 UI 接缝 | 21 passed，0 failed/errors/skipped，34.80 秒 | `10-final-public-seams.xml` |
| 主控独立固定 738ee9e archive：timeout、共享 stock 别名、公开 ValueError 原键 retry、旧 seller partial | 4 passed，0 failed/errors/skipped，7.70 秒 | `10-738ee9e-sol.xml` |
| 实际 Orca 正常页面；与 80f 相同产品，后随测试补充冻结 | 1 passed，0 failed/errors/skipped，51.56 秒 | `10-browser.xml` |
| timeout 用例修正后具名复验 | 1 passed，0 failed/errors/skipped，4.76 秒 | `10-timeout-fixture-final.xml` |
| 写权限缺失/撤回及错主体、群、商品、版本、源、route 的拒绝配对 | 19 passed，25 deselected，49.49 秒；候选专项，不累计最终 | `10-permission-pairs.xml` |
| 较早 UI 候选，含 05/08/09 相邻 | 45 passed，42.04 秒；此后写权限显示新增配对由最终专项覆盖 | `10-ui-final.xml` |

`node --check middle_platform/web/workbench/app.js`、`git diff --check` 通过。主控已回报两个独立审查轴对固定产品均 0 阻断；作者证据不替代主控集成验收。

最终两专项命令：

```text
python -m pytest tests/test_workbench_connectivity_sold_reconciliation.py tests/test_workbench_sold_reconciliation_ui.py -q --tb=short --junitxml=<报告根>/10-final-sold-v2.xml
```

19 项必要旧接缝选择 `test_trade_inbound_references.py` 的显式不同商品拒绝/合法部分报售、`test_trade_reply_routing.py` 的 backend ValueError unknown→inspect→同键 retry、`test_workbench_bridge.py`、`TradeBusinessTests::test_seller_partial_sale_is_sourced_and_cannot_touch_others`、`test_trade_sandbox_state.py` 及 `WorkbenchRuntimeTests::test_supplier_reference_partial_and_all_sales_refresh_the_live_catalog`，使用 `-k "sale or inventory or backend_value or supplier_reference"`。

新增公共接缝选择：

```text
tests/test_workbench_connectivity_seller_intake.py::test_persistent_seller_source_keeps_per_post_evidence_and_multi_item_review
tests/test_workbench_connectivity_group_product_evidence.py::test_persistent_full_connected_explicit_review_keeps_get_read_only
tests/test_workbench_connectivity_membership_sync.py::test_connected_membership_inspection_uses_the_original_operation_and_target
tests/test_workbench_membership_sync_ui.py
```

### 实际浏览器与清理

读取当前 Orca orchestration、orca-cli 与 browser reference，使用已核实 selector `path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`；环境 `ORCA_CONNECTIVITY_SOLD_BROWSER=1` 和 `ORCA_SOLD_EVIDENCE_DIR=<报告根>/10-browser`。仅启动票源码临时回环 `http://127.0.0.1:13841`，合成 SCRM 持久 callback/outbox → 标准 full → connected 服务；没有预建 publication 或构造后替换 service。

正常登录 → 运行记录 → 原 mark_sold 抽屉，读原帖、精确库存版本、数量、写权限与 unknown；填原因同动作 inspect → confirmed；重启服务并从列表重开，安全 execute/inspect 历史仍可读。页面 DOM 断言原文、原动作和安全字段；打开及刷新不增加库存查询或 inspect。实际 `execution_count=1`、`effect_count=1`，余量 1，SCRM outbound 为空。

工件：`10-browser/sold-browser-log.json`、`10-browser/sold-browser-receipt.json` 及 `10-browser.xml`。三张原始 screenshot 已复制留存并目视：`10-browser/sold-unknown.png`、`10-browser/sold-confirmed.png`、`10-browser/sold-reopened-history.png`。截图 SHA256 分别为 `8E5085AFE991885B7F0CA49AF2381D50B010886ECCFACBDA32149C51264F6EEF`、`812EF96ECE4138013181399DA1107FFD954AC8DF978345C0CAE170C0030542FF`、`812EF96ECE4138013181399DA1107FFD954AC8DF978345C0CAE170C0030542FF`；确认后与重开界面一致。

finally 的 tab close 对页 `18dca7d7-1f90-41bb-9e4e-075c391ae673` 返回 `closed=true`；server shutdown/server_close/thread join 完成。随后 `orca tab list --json` 读回 tabs=[]，13841 无 listening socket。没有使用 focus 或物理输入，密码 stdin，未碰受管 19483/19484/18082/18079、真库或真实平台。

## 红绿与失败保留

| 场景 | 首次真实失败 | 后续通过或处置 |
| --- | --- | --- |
| 正常原帖生成本人报售动作 | `10-red-public-original.xml`：1 failed，原帖存在但无 sale action | `10-green-public-original.xml`：1 passed；最终专项保留完整公开链 |
| partial/conflict 原始有限 state 被通用 dispatch 吞掉 | `10-red-partial-receipt.xml`：2 failed、1 passed | dispatch 对报售交专用归一，最终专项配对 |
| 本地锚点被普通 resume 改为发布状态 | `10-contract-and-anchor-first.xml`：28 passed、1 failed；`10-ui-anchor-red.xml`：1 failed | publication 决策只读 guard 与 UI 无编辑入口，最终专项 |
| 读库存权限被当作写许可 | `10-red-write-permission.xml`：1 failed | 新显式 sale_permission 门禁；`10-permission-pairs.xml`：19 passed |
| 写权限依据没有专用展示 | `10-red-ui-write-permission.xml`：2 failed | 显示明确写权限核实与否，最终专项 |
| UI 记录、inspect 原因、受控 retry | `10-ui-record-red.xml`、`10-ui-inspect-red.xml`、`10-ui-retry-red.xml`：各 1 failed | 对应 `record-green` 1 passed、`retry-green` 3 passed，最终专项不累计候选 |
| 09 UI 旧 mark_sold 弱 proof 参数仍预期 retry | `10-ui-inspect-green-membership.xml` 实际 19 passed、1 failed | 主控具名授锁，升级精确同动作 proof，新增原弱 proof 拒绝配对；会员及 message 参数不变 |
| 旧报售夹具缺当前权限/版本/严格回执 | `10-existing-sale-first.xml`：13 failed、32 deselected | 主控窄扩 SandboxBackend 和具名旧阳性；不批量增强 Backend 默认 |
| 无结论 inspect 把原 submitted 降为 unknown | `10-existing-sale-second.xml`：16 passed、1 failed、70 deselected | 保留原 submitted，`10-final-seams.xml`：19 passed |

以下为新测试的夹具/断言错误，单列，不能按命名视为通过或删去：

- 作者 `10-final-sold.xml` 实际 **65 passed、1 failed**，152.07 秒；主控独立固定 archive 的 `10-80f9837-sol.xml` 同为 **65 passed、1 failed**，147.86 秒。唯一 timeout/restart 用例在确认、实际效果和一次 execute 均通过后，由冻结时钟同刻 audit 的 ID 排序导致 execute/inspect 顺序断言失败。
- 仅该用例重启前推进合成时钟 1 秒，`10-clock-fixture-fixed.xml` 实际 **1 failed**，5.21 秒：顺序已过，随后旧预期空 receipt 暴露。产品既有 Timeout catch 形成 `{state:unknown}`，sold_receipt 有限归一保留 state，故 `{}` 不符实际合同。未制造供应商原回执，未改产品。
- 经主控确认，具名尾断言精确改为 `{"state":"unknown"}`，并增加首次 judgment unknown、association_verified=false。`10-timeout-fixture-final.xml` **1 passed**；产品仍 80f，补充冻结 738ee9e。原失败 XML 全部保留。
- 曾误写旧测试类名 TradeTests/RuntimeTests 导致 collect 未执行，随后使用实际 TradeBusinessTests/WorkbenchRuntimeTests 执行；不把 collect 尝试计验证。05 原 fixture 的正常空 deliver_once 探测已在本票专用 submit_native 中补足在线观测，不修改 transport/recovery 门禁。

## 正式外缺与交付边界

`sale_permission` 和 `/v1/trade/*` 均为内部归一化合同，不冒称正式提供方真实接口。正式 provider 的报售业务含义、明确写权限、原子库存版本比较、部分与共享库存写语义、幂等保留、原动作/目标/attempt 关联核对及原键重试许可仍缺材料。真实功能不得由合成成功推定开启，真实写入另行授权。

未合 main、未部署或更新受管工作台、未启真实规则、未操作正式货盘/真实群/在用 SCRM、未读取正式凭据或数据库、未调用真实模型或外发。等待主控完成独立固定对象审查，再按主控指定协调 tip 和交付方法处理；不自行跟进 latest。
