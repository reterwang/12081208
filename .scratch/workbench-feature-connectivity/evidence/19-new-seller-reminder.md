# 19 新卖家未成交提醒：作者交付证据

本票沿用 Run `run_9a35a14b3d78`、唯一集成分支与总 PR #10，复用原 owner `/root/implement_17`，未新建远程 Task / Dispatch / PR。固定开工基线为 `3a13111ab106e503b3ec5cc66b0cd4475e7fef19`；独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-19`，分支 `codex/connectivity-local-19`。本记录是作者证据，不替代 Sol 独立审查、验收或正式链路验收。

## 固定产品与范围

- 产品和永久测试冻结：`518de75d00f840581df8f378413b839c98f4745a`，提交带 `[skip ci]`。
- 独立 Standards 指出的浏览器 helper 异常清理修订：`a3bbb4860baaa3c837c89c688d0768202a6b4d19`，仅改 `tests/test_workbench_new_seller_reminder_ui.py`，产品与 518 相同。
- 独立 Spec 证实读后重入竞态后的产品 / 永久测试返修冻结：`1f0afc859b38641e0f715fa0b2fff37d896b4f7e`；仅在商品 / capability 等后续来源读取后再次读取同一个具名历史、比较完整归一覆盖和稳定修订，新增 rejoin / history-revision / unchanged 三例配对，保留 a3 helper。
- 实际产品 8 文件：`middle_platform/config.py`、`runtime_readiness.py`、`web/workbench/admin.js`、`wecom_group_channel.py`、`wecom_group_outbound.py`、`wecom_new_seller.py`、新增 `wecom_new_seller_evidence.py`，以及 `integrations/scrm106/scrm_wecom_group_native.py`。
- 永久测试 4 文件：新增 `tests/test_workbench_connectivity_new_seller_reminder.py`、`test_workbench_new_seller_reminder_ui.py`，相邻 `test_workbench_wecom_new_seller.py` 仅迁移具名历史夹具，`test_scrm_wecom_group_native.py` 将已具名 new_seller 从旧“未知用途”参数中移出，独立默认关闭及严格 schema 由新专项验证。
- `business.py`、`server.py`、SCRM demo、08 / rules 产品均未改。既有 `TradeService(..., new_seller_reader=None)` 和标准 `create_app(..., trade_adapters=...)` 已可直接装配；无须新增工厂、运行器或提供方加载框架。
- 仅说明更新 `docs/wecom-new-seller.md`、`docs/integrations.md`，后者按 Sol 要求补 `[买家本人认证与实际生成链接](buyer-access.md)` 索引；未改 11 产品 / 测试。

## 主成功与保护

使用独立持久合成 SCRM `11041` 回调 / outbox，经标准 full 工厂、真实 `TradeRecognizer` 的脚本化模型、05 / 08 入盘、connected 正常设置与规则启用。独立历史夹具从回调发布记录取得完整原帖，并分别提供真实合成 joined / 当前入群代次、membership / originals / claims / orders 来源、修订、源观测与覆盖；不从中台本地集合拼造完整声明。

首帖第 1 日零发，第 4 日另发合格新帖时恰好一次 `purpose=decision.kind=new_seller`、`operation=native_quote`，引用本次 trigger 全文 / ID / sender，mentions 为空，正文实际消费 03 有效覆盖及版本。SCRM 合成 sender / verifier 严格回显并持久记录原请求，正常页面读回三类历史、实际正文及有限回执；普通消息发送为 0，`receiver_visible=false`。

永久专项同时验证第 3 / 4 / 14 / 15 个北京时间自然日和 00:00、自定义保存窗口、13 类独立历史 / 入群 / 源观测缺项、证据恢复不补发、首查许可不授予新卖家、读源与 prepare 期间文案 / 启用 / 入群代次 / 商品 / 身份 / 撤群 / 暂停变化、pending 精确原生认领、已持久 shipment / claim 不被历史不可读遮掉、失败 / 未知 / 重入名额、丢 ACK / 主事务硬中断后原键 GET-only、用途撤销后旧请求读回及严格 decision 字段。旧离线专项保留同卖家并发和不同群独立覆盖。

默认槽保持：`middle_platform/config.py` 的 `wecom_new_seller_native_enabled=False`；SCRM `MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED` 未显式为 true 即拒绝新用途；`business.py` 的 `new_seller_reader=None`；SCRM demo 的 sender / verifier / contract 三项仍为 None。合成 reader / provider 均不能清除正式历史 / 新用途合同缺项；运行观测 `live=not_verified`。

## 首次红绿与保留失败

所有工件位于票树 ignored `runtime/connectivity-acceptance/`；未覆盖早期失败或跳过。运行使用主控已存在的 Python 3.12.13 隔离 venv，不使用 PATH 上的 3.14，不安装依赖。每次清继承 `SCRM_/WECOM_/TRADE_/MIDDLE_PLATFORM_/AUTOLOOP_/Q13_/WORKBENCH_` 及 NODE_OPTIONS，禁写 pycache。

| 工件 | 实际结果 | 解释 |
| --- | --- | --- |
| `19-red-public.xml` | 0P / 1F | 公开主成功初红，新用途配置尚不存在。 |
| `19-green-public-initial.xml`、`19-green-public-guard.xml` | 各 0P / 1F | 夹具跨日后未先完成健康空轮询，既有 01 正确标 recovery；修夹具，不放松恢复保护。 |
| `19-green-public.xml` | 1P / 0F / 0S | 主成功正常 callback → full → 当前帖原生引用 → 持久回执。 |
| `19-red-page.xml` → `19-page-offline.xml` | 1F → 34P / 0F / 0S | Node 新页来源 / 代次 / 原文转义及全部旧离线专项。 |
| `19-red-negative-history.xml` | 0P / 2F | 夹具同一源观测秒改变订单触发08 conflicting_observation；修时间前置，保留原失败。 |
| `19-red-negative-history-corrected.xml` → `19-green-negative-history.xml` | 1P / 1F → 3P / 0F / 0S | 真实 reader TimeoutError 原会遮掉已持久 shipment；薄边界局部归一后保留负向。 |
| `19-red-readiness.xml` → `19-green-readiness.xml` | 1F → 2P / 0F / 0S | 新用途装配与正式缺项，配14用途隔离。 |
| `19-connected-boundaries-initial.xml` | 28P / 0F / 0S | 自然日、独立历史缺项、双端许可、prepare 变更。 |
| `19-receipts-races-initial.xml` | 12P / 2F / 0S | 身份不可用和撤群原因被笼统/历史缺项遮住；显式身份归一、历史读后门禁重核，最终核心专项通过。 |
| `19-red-history-dates.xml` | 0P / 1F | 实际浏览器截图发现历史只显示时分，Node先红，随后补19独有的北京时间完整日期。 |
| `19-core-final.xml` | 144P / 0F / 0S，195.003s | 19 connected、全部旧新卖家专项和全部 SCRM 机器原生边界。 |
| `19-seams-final.xml` | 63P / 1F / 1S，100.684s | 14 / 03 / 01 / 02 / runtime；1F是无19reader且许可False的旧默认缺项列表兼容，1S是本次未显式启用的SCRM收件箱浏览器专项。 |
| `19-seam-readiness-corrected.xml` | 7P / 0F / 0S，15.670s | 默认缺项保持旧合同，只有装配新reader/许可时展开新增正式项；未改旧runtime测试。 |
| `19-red-helper-cleanup.xml` → `19-green-helper-cleanup.xml` | 4F → 4P / 0F / 0S | 独立 Standards 发现的helper泄漏；预检零资源、线程未启动关socket、close失败仍停服务及保留双错。 |
| `19-red-late-history.xml` | 2P / 1F / 0S | 初版夹具在plan而非prepare变更，正确被下一轮读拒绝；保留该相位错误与失败。 |
| `19-red-late-history-corrected.xml` → `19-green-late-history.xml` | 1P / 2F → 11P / 0F / 0S，26.12s | 独立Spec P2对应的真实prepare读后重入与历史revision红；尾读核对后拒绝旧动作，单纯observed/through前进阳性及既有prepare/claim配对通过。 |
| `19-core-1f-final.xml` | 75P / 0F / 0S，157.88s | 最终产品1f上的全部新19 connected及旧新卖家专项；SCRM全部机器边界的144项记录仍只对应此前518产品。 |
| `19-browser-1f-final.xml` | 6P / 0F / 0S，66.89s | 最终产品1f、新helper a3上的实际Orca浏览器、Node页面和四项helper异常清理配对。 |

`node --check middle_platform/web/workbench/admin.js` 和 `git diff --check` 通过。未跑全仓，未查 / 触发 / 重跑 / 等待 CI；CI 未执行不计通过。

## 实际 Orca 浏览器

浏览器测试精确节点为 `tests/test_workbench_new_seller_reminder_ui.py::test_actual_connected_new_seller_browser`。显式 `ORCA_CONNECTIVITY_NEW_SELLER_BROWSER=1`，使用核实的 `ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`，自建随机回环 / 临时库，保护19483 / 19484 / 18082 / 18079，不focus，密码stdin。先正常登录、保存4–10日 / 分群正文并启用，再首帖零发、第4日新帖、展开原引用 / 实际正文 / 有效版本 / 三类历史 / 回执、重启读回以及基础设置缺项。

- `19-browser-initial.xml`：2P / 0F / 0S，63.707s；仅时分旧截图保留。
- `19-browser-final.xml`：2P / 0F / 0S，63.226s；补完整日期后通过。
- 固定 `518de75` 的 `19-browser-frozen.xml`：2P / 0F / 0S，63.269s；独立 `19-browser-frozen/` 日志 / 收据 / 三截图，随机回环13395，唯一提供方调用、普通消息0、`closed=true`。
- `a3bbb48` 同产品 / 新清理helper浏览器复验：`19-browser-helper-a3.xml` 6P / 0F / 0S，64.72s；独立 `19-browser-helper-a3/`，`closed=true`、`server_thread_alive=false`、清理错误为空。
- 最终产品 `1f0afc8` 与新 helper 浏览器复验：`19-browser-1f-final.xml` 6P / 0F / 0S，66.89s；独立 `19-browser-1f-final/` 日志 / 收据 / 三截图，随机回环14538。实际截图已核对完整北京时间日期、4–10日已保存窗口、分群覆盖 v1、当前帖原文、分类完整历史及有限原生回执，基础设置保留正式来源与用途合同缺项。
- 最终收据 `native_calls=1`、`ordinary_sends=0`、`provider_domain=synthetic`、`receiver_visible=false`、`restart_persisted=true`；清理 `closed=true`、`server_thread_alive=false`、`cleanup_errors=[]`。没有遗留本次随机回环页或服务。

## 交付边界与待收口

当前仅票分支本地提交；未推送、未合协调tip、未合main、未部署、未启真实规则、未读真库 / 凭据或调用真实模型 / 平台 / 群。等待 Sol 独立双轴及精确协调tip；产品如需返修须给新固定SHA后复核，不能把早期绿结论套到新产品。正式权威joined / 入群代次 / 完整历史、独立认领 / 订单合同、14主动引用提供方与19用途许可、收件端读回仍未完成，不能据合成成功宣称真实提醒已就绪。
