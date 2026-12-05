# 05 卖货与报售识别整合：交付证据

日期：2026-12-05，Asia/Shanghai。执行者：`/root/review_04_final`，本机直接接续，无新 Orca Task/Dispatch。沿用程序 Run `run_9a35a14b3d78`；主控负责独立验收、集成和唯一总 PR #10，本记录不代表已经合入或部署。

## 固定版本与范围

- 唯一票树：`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-05`。
- 分支：`codex/connectivity-local-05`。
- 固定开工 SHA：`1c4f20ca7306828453c24e0961f3b6c48b614aaa`。
- 最终产品与测试提交：`32ee8a5a9bb8822370622ecbb1336654414c0e78`。祖先链为开工 SHA → `ea546550541c5d6486622be0e62b6befc190d0a7` → `471281334d2a4a942da23f3fe5b6c6dc8a74115c` → 最终提交；各提交消息均含 `[skip ci]`。
- 私有远端：`https://github.com/reterwang/automated-group-operations.git`。
- 产品和测试在该提交冻结；之后仅补本证据和 `docs/seller-intake.md`，最终分支 SHA 和 push 精确读回由交付回执给出。

产品改动只有获准七文件：新增 `middle_platform/seller.py`，修改 `recognition.py`、`business.py`、`group_product_posts.py`、`runtime_readiness.py` 和工作台 `app.js`、`admin.js`。新增三份专项测试，修改 `tests/test_trade_inbound_references.py`、`tests/test_workbench_group_product_posts.py`。相对开工 SHA 的产品与测试共 12 文件，1395 行新增、31 行删除。没有改标准启动器、桥接 API、SCRM 主入口或运输层。

## 已接通行为

1. 标准 full 使用实际通用 `TradeRecognizer` 和已有目录工具校验 sell，保留其它通用意图。报价、数量、版本、机况及属性分别核对逐商品原话和来源；不靠目录或合法数字补造用户条件。
2. `seller_intake`、目录摘要、逐项原始/有效提取和原帖收集失败随 batch 持久保存，来源详情及 `seller_intake_recorded` 审计可读。待核形成稳定待办，同批合法求购与澄清继续处理。
3. 同批多原帖分别保存短链、价格、规格及原生身份。一帖多件保留一条原帖和多份商品提取，持久待核，不静默完成，不降低平台关联与可推荐门槛。手动恢复仍保持待核；既有排除证据保持 excluded 优先。
4. 正常运行链路、待办来源和本群原帖展开卡片显示逐件字段、原话、事件、短链、目录及待核原因。平台价与自报报价分开，运行状态读回实际目录加载，不宣称正式契约已核实。
5. 本人 sold 的显式 publication 与 product_ids 必须一致，暂停收集前同样校验，防止扣减另一条同卖家同群发布的商品。没有新增报售执行能力。
6. 合成 SCRM 回调的原文和待交接持久表，经标准 full 和 connected 正常入口可查；重复回调和重启不重复候选、待办或动作；断线恢复保持仅补入站。
7. 原话存在总额时，只核对明示逐台单价。总价、总计、合计、打包及整批金额不能作为单价，也不按数量换算；明示「数量2台 单价1500元 总价3000元」仍保留单价 1500。

## 首次失败与修正

- 既有原帖收集要求一原消息只有一个 sell mapping；一帖两件会被跳过。公开原帖批次用例先失败，修为一原帖附多件证据及明确待核。
- 同卖家同群两条 publication 分别关联 P01/P02。显式 publication1 携带 P02，正常执行和暂停收集两分支均先红，曾错误扣 P02 或保存错误 `collected_sale`；补充子集一致性校验后，两拒绝反例及合法部分售出路径通过。
- 主控标准 full 探针发现 NaN/Infinity 会令批次证据无法严格序列化，整个识别失败并丢失合法澄清/求购。六个标准 full 永久反例先红，修后错误数字在所有原始证据副本递归保存显式标记；错误卖货待核，其它合法意图和整份 state 可持久且可严格 JSON 编码。另有 12 个识别器层数字反例覆盖嵌套证据和混合求购副本。
- 手动 resume 后已存在多件原帖未回传 collection failure，曾使批次清成 processed；公开 resume 断言先红，修后仍 blocked 且仅一条候选。
- 货源行曾在平台价缺失时回退自报报价；UI 反例先红，修后平台价显示待核对，并独立显示自报报价。
- 最后自审加入多件原帖收到后续原生引用认领的反例，曾将基础 excluded 覆盖成 unknown；先红后保留 excluded 优先，同时继续屏蔽未核实的 product_id。该变化只保持既有排除语义，不新增认领/成交执行。
- 主控独立验收在 ea546550 的标准 full/connected 公开 detail 复现「总价3000元」「打包价3000元」两例，结果为 2 failed、3.64s，原探针和 `total-price-before.xml` 位于主控隔离 `05-sol-probes`。此前通过的浏览器没有发现该产品问题，不能抵消此失败。主控复验时另确认英文澄清文案不符合既有 clarify 门禁，是探针夹具问题；其中文修正后的 2 pass 不用于更改产品门禁。
- 扩成永久总额、裸金额片段、明确单价及 full 混合意图后，22 failed、2 passed、65 deselected。第一版局部金额窗口修复得到 24 pass，随后两模块 91 pass 并形成 4712813；主控要求保留明示单价正例。追加后置「3000元打包 单价1500元」发现 3 failed、21 passed、56 deselected：窗口会反向认错。4712813 同样未接纳。
- 最终 32ee8a5 移除该窗口猜测：有总额的原话只接受明确单价/每台价格证据，保留总额原话、禁止换算，无法确认则待核。总额词、前后顺序、裸金额片段、明示单价和合法同批 buy/clarify 已有永久反例及正例，受影响两模块最终 96 pass。

## 实际离线验证

所有命令工作目录为票树；使用独立 Python：

```text
C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/venv/Scripts/python.exe
```

下列是分轮结果，有重叠，不相加宣称唯一用例数。

| 验证轮次 | 实际结果 | 版本与用途 |
| --- | --- | --- |
| seller/catalog/inbound/media/04 lifecycle 相邻回归 | 275 passed、1 skipped，76.95s | 数字问题发现前的相邻接缝；唯一 skip 是 Windows 无法创建符号链接，不能当最终数字修复验收 |
| 数字修复后的 seller/catalog/inbound | 143 passed、0 skipped，13.69s | 数字修复阶段的通用意图、逐件证据及 sold 归属历史结果；后续总额变更由最终 96 项影响专项补验 |
| connected/UI/归属/运行状态/22 UI | 57 passed、4 skipped，52.98s | 数字修复后；4 个 skip 是未打开 22 实际浏览器开关，不计作运行通过 |
| 05 初版主要矩阵 | 164 passed、0 skipped，66.99s | 含 resume 和平台价反例；最后 excluded 优先级收尾前 |
| 原帖/证据/UI 精准回归 | 27 passed、0 skipped，24.73s | ea546550，覆盖 excluded 修正；随后总价审查未接纳该版本 |
| 初版实际 Orca 黄金链 | 1 passed、8 deselected，57.32s | ea546550；未覆盖总价，不能充当最终产品验收 |
| 第一轮总价修复专项 | 91 passed、0 skipped，28.78s | 4712813；随后后置总额 3 红未接纳 |
| 第一轮总价修复实际 Orca 黄金链 | 1 passed、13 deselected，68.28s | 4712813；保留事实，不计最终产品验收 |
| 最终数字语义影响专项 | 96 passed、0 skipped，29.81s | 32ee8a5，seller 和标准 full 两模块，覆盖所有已知同根反例 |
| 最终实际 Orca 黄金链 | 1 passed、13 deselected，70.16s | 32ee8a5，成功/多件/缺链/无效数字/总价待核五类正常页面，无 skip |

对应命令：

```text
python -m pytest -q -rs tests/test_seller_intake.py tests/test_catalog_purchase_trade.py tests/test_trade_inbound_references.py tests/test_trade_media.py tests/test_workbench_connectivity_demand_lifecycle.py
python -m pytest -q -rs tests/test_seller_intake.py tests/test_catalog_purchase_trade.py tests/test_trade_inbound_references.py
python -m pytest -q -rs tests/test_workbench_connectivity_seller_intake.py tests/test_workbench_seller_intake_ui.py tests/test_workbench_group_product_posts.py tests/test_trade_target_ownership.py tests/test_workbench_connectivity_runtime.py tests/test_workbench_notifications_ui.py
python -m pytest -q -rs tests/test_seller_intake.py tests/test_workbench_connectivity_seller_intake.py tests/test_workbench_seller_intake_ui.py tests/test_workbench_group_product_posts.py tests/test_workbench_group_product_evidence.py tests/test_posting_publication.py tests/test_trade_business.py
python -m pytest -q -rs tests/test_workbench_group_product_posts.py tests/test_workbench_group_product_evidence.py tests/test_workbench_seller_intake_ui.py
python -m pytest -q -rs tests/test_seller_intake.py tests/test_workbench_connectivity_seller_intake.py
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```

两份 JS 语法及 diff 空白检查均通过。以上所有测试只使用合成消息、临时目录、目录替身和脚本化模型响应；平台 execute、真实发送及非夹具网络都受断言阻断。没有重复 12 已验收全矩阵，没有查询、触发、重跑或等待 GitHub Actions。

## 最终实际 Orca 页面

在已核对的浏览器容器中运行：

```powershell
$env:ORCA_CONNECTIVITY_SELLER_BROWSER = '1'
$env:ORCA_BROWSER_WORKTREE = 'path:C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol'
$env:ORCA_SELLER_EVIDENCE_DIR = 'C:\Users\admin\AppData\Local\Temp\05-seller-browser-unit-final'
& 'C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol\runtime\connectivity-acceptance\venv\Scripts\python.exe' -m pytest -q -rs tests/test_workbench_connectivity_seller_intake.py -k persistent_seller_source
```

最终用例运行于 32ee8a5，先以合成 SCRM 建立六条持久消息/待交接、五个识别批次及五条原帖，再使用票源码临时 full/connected 回环服务。`create_app(settings, trade_adapters={..., "clock": clock})` 在正常构造中装配目录和真实 `TradeRecognizer`，没有构造后补装。

实际正常入口验证：登录后切「运行记录 → 识别批次」，逐一打开成功双帖、一帖两件、缺链接、NaN 和总价待核五个批次；断言卖货字段、目录摘要和对应待核中文，原话「总价3000元」只作待核记录；再切「业务中心 → 本群商品原帖」，逐个展开卡片，核对 3000/4000、数量、总价待核、原生群/卖家以及 980001/980002 消息来源。Node 假 DOM 只是补充，未替代实际页面检查。sold 矛盾关联由公开 ingest/run 永久测试验证，实际浏览器未执行平台状态修改。

- 临时 origin：`http://127.0.0.1:3446/#records`，排除受管端口 `19483/19484/18082/18079`。
- 页签：`058301dc-033f-42e7-940c-c6acac42f7ee`。39 个 Orca 命令全部 `ok=true`，最后自身页签 `closed=true`；没有 focus 操作，密码由 stdin 提交。
- finally 关闭临时服务和线程；运行结束后读回 3446 剩余监听数为 0。
- 最终原始日志：`C:/Users/admin/AppData/Local/Temp/05-seller-browser-unit-final/seller-browser.json`。
- 最终日志 SHA-256：`BE403141A97765E54F157476E00139D32D0B2ED3C923058F05C508659904AACE`。

前版 ea546550 的浏览器日志仍保留在 `C:/Users/admin/AppData/Local/Temp/05-seller-browser-evidence-final/seller-browser.json`，SHA-256 为 `F307A711D96412F287C694DEF3A992BA069D9A4FD5CA10CC9040CA58049BDF15`；其临时 1614 已关闭，34 命令全 ok。4712813 的中间浏览器日志位于 `C:/Users/admin/AppData/Local/Temp/05-seller-browser-price-final/seller-browser.json`。二者是被后续反例推翻版本的历史页面证据，未充当最终产品验收。

## 最终产品字节

| 文件 | SHA-256 |
| --- | --- |
| `middle_platform/seller.py` | `C6E7091D9F8DD423E0BC79A91D45BC5B6FEFD2DD1E8A46F85307F1A360A5CDFB` |
| `middle_platform/recognition.py` | `FFABB90AFA1C7BF47EF5E9055967938D2F68532B657259E6861175BF9B1696E5` |
| `middle_platform/business.py` | `594BCDFCA032929CFC33CF45938C015DF7999983113732C0F17E5AD404DFD69C` |
| `middle_platform/group_product_posts.py` | `E3FBE1E6CF682E3C77275C770071DD06E946994A9F722F9C70E82029DCC7D364` |
| `middle_platform/runtime_readiness.py` | `9D86785ECBD1B2CE0FA2CD264CA744B43030A60AD2A3C678A7292FF4392FCEC1` |
| `middle_platform/web/workbench/app.js` | `2EA5758AA583194EBF33DD4B943D251A9D400E81CBB9EC9C418E1BA028791B32` |
| `middle_platform/web/workbench/admin.js` | `5DE364D50B25827E9A838E91A4DA0415EEEB5D8AEC987F8382C8774B60F995F8` |

## 剩余正式依赖与交付边界

正式模型调用及消息数据使用授权、获准机型目录、原生群和商户身份、平台商品/短链/库存/订单读取均未在本票核验正式实例。自报证据不等同已核实库存、可售或订单；平台适配、图片、报售执行及真实外发分别遵守 07/08、06、10、25 的范围。

本轮用户明确豁免 CI，未执行/未通过不阻塞且不计通过；必要测试与独立验收保留。没有合 main、更新受管实例、读取正式库/凭据、使用真实模型/飞书/平台写入或向真群发送。原脏目录仅只读方法参考，未整体迁入、重置或清理。主控独立验收和串行集成后才能释放本票产品锁。
