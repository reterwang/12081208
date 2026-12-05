# 10 卖家报售、状态操作与核对：完整接力准备合同

主控已授本票完整写锁。沿用Run `run_9a35a14b3d78`、唯一集成分支及总PR #10。固定开工 `e381ac23a46144fccc801ea5b09d77d260ca6a8b` 已push精确读回，产品为09验收集成3d7746a；主控已创建并核对干净独立票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-10`、分支 `codex/connectivity-local-10`，复用owner `/root/review_04_final`。05/08代码及09共享operation修正已独立验收，可消费最终合同；正式读写/版本/权限外缺继续传递，不据隔离成功关闭整票。开工再核精确HEAD与干净状态，无新远程Task/Dispatch。

读取AGENTS、GLOSSARY、tracker、父spec、issues/10、05/08及适用09验收、CI决定、docs/integrations.md和主控忽略 `runtime/10-local-preparation.md`。只接既有 `mark_sold`，不新增商品、改价、订单后台、权限体系或动作队列。

另读主控忽略的 `runtime/10-after-08-preflight.md`：08公共get/current/public/recheck已提供正常原帖唯一商品关联，当前无证据需要扩08或识别schema。主成功优先原文字面短链，显式publication失败不得fallback另一帖；08复核revision不是库存CAS版本，不能因新读取自然改变hash而拒绝全部合法报售。具体原生引用或锚点维护失败需公开反例后交主控决定，准备记录不代替实现验收。

## 正常原帖到报售锚点的方法

05受管sell只收录群原帖，保持 `publication=[]` 与零平台写阳性。不能改sell让它自动创建平台商品或为了10提前生成旧publication。

只有当前卖家的合法报售到达时，才从同一四维route/当前epoch的持久原帖及08严格当前证据中确定唯一商品关联。可明确指定原帖原生引用、原文字面短链或已有本人的发布记录；模型自报product/publication不能产生权限。多原帖同短链、错作者、多个候选或seller待核且没有唯一可靠商品时，保留原文待核，不用相似机型/全库存猜锚点。

对已经唯一核实的原帖，可在现有本地publication/报告中物化一个仅供这次卖家报售的关联锚点，保留原帖event/message、批次、卖家/群/epoch、原链接、严格商品集合及关联版本，复用原有报售记录和动作；不得把它说成新建平台货源或平台订单。稳定身份由真实原帖推导，重投/重启不生成第二锚点。原始群帖和claim/shipment证据不改写，后续页面可回看来源。若现有模型schema不能明确引用原帖，应先用已存在原文字面链接与唯一关联路径验证，具体必要schema扩围交主控，不以私有seed锚点代替主成功。

报售准备与派发前沿用07实际限定卖家/群的查询和08原帖当前性，复核权限、商品集合、数量可靠/正整数、不超库存、all_sold与显式数量、预期版本及已保存reservation。缺源/关联/版本或排队后变化零execute；保留原受管来源时效、recovery不补写、暂停只收集、full起点和共享stock保护。认领始终只是claim，收录/认领/卖货提取均不直接mark_sold；卖家报售记录明确 `source=seller_report, platform_order=false`。

2026-12-05写权限方法收口：07的permission_checked仅证明读货盘，不能推导mark_sold写权限。允许在本票contracts/business及既授runtime范围消费同次snapshot显式sale_permission事实，默认缺失即拒绝：核同权威source、scope/本人卖家/原群、operation=mark_sold、明确allowed/current、精确商品集合和不为空且与实际商品对应的expected_versions。沿既有四维route进一步核对已有上下文，不新造正式端点、权限服务或猜提供方协议；只在本票具名合成adapter显式提供，不批量增强所有旧Backend。准备、派发前与人工retry重核当前资格；inspect核原动作效果，不能因实际执行自然改变库存版本就永远拒绝原动作确认。补读权限true但写缺/false、错主体/群/商品/版本及排队撤权的公开零execute配对。内部快照不证明正式提供方原子版本/写权限契约已就绪，正式缺项继续保留。

## 完整产品锁预准

```text
middle_platform/business.py
middle_platform/contracts.py
middle_platform/workbench_bridge.py
middle_platform/workbench_runtime.py
middle_platform/web/workbench/app.js
```

09已修共享部分时仅作必要兼容，不重复重构。新增测试 `tests/test_workbench_connectivity_sold_reconciliation.py`、`tests/test_workbench_sold_reconciliation_ui.py`；精确相邻修改限 `tests/test_trade_inbound_references.py`、`tests/test_trade_reply_routing.py`、`tests/test_workbench_bridge.py`。说明仅现有 `docs/seller-intake.md` 的本人报售/原帖锚点及状态核对段和本票 `evidence/10-sold-reconciliation.md`；不写并行14的docs/integrations.md。其它测试只读选必要回归，具体旧fixture冲突/公共证据缺口交主控最小扩锁，不能批量填verified/complete。

2026-12-05具名测试兼容扩锁：作者实际运行09相邻UI得19 passed、1 failed，唯一失败 `tests/test_workbench_membership_sync_ui.py::test_other_action_types_retain_their_existing_proof_and_inspection_controls[backend-proof1]`，原仅definitely_not_executed的mark_sold证明仍预期可retry。09当时明确保留旧mark_sold合同，本票现在应收紧。仅允许该backend参数采用10严格同动作/目标/当前attempt及原键重试许可proof，并增加原弱proof拒绝配对；message参数和全部会员阳性/负向保持。不扩其它09测试，不放宽本票校验。完整原失败工件实际位置及结果须记作者证据，不能把green命名文件当通过。

默认不锁store/server/config/API/remote、08原帖产品或SCRM运输。09的同动作合同若需要本票合成backend补关联，先报具体失败和精确sandbox文件；不放宽正式校验，不把所有旧confirmed当可信。

2026-12-05必要旧报售实际13 failed、32 deselected（`10-existing-sale-first.xml`，主控已解析）后窄扩：允许 `middle_platform/sandbox_state.py` 仅SandboxBackend.query_goods/execute/inspect及mark_sold专用归一helper，另含 `_validate_execute` 的mark_sold预期版本核验。sale_permission来自该合成state实际scope、本人群权限和精确商品/版本；回执按实际同动作/payload/持久效果归一，已有entry核operation与payload关联。不改SandboxState通用_perform/_inspect/_receipt、member或messenger，不给其它Backend补默认可信，不发明正式provider。

仅补 `tests/test_trade_business.py::TradeBusinessTests::test_seller_partial_sale_is_sourced_and_cannot_touch_others` 具名阳性的本票显式adapter，保留原越权与seller_report断言，不修改全局Backend默认。既授 `tests/test_trade_reply_routing.py::ReplyRoutingTests::test_backend_value_error_settles_unknown_until_inspected_and_manually_retried` 改为正常公开业务准备合法sale后注入execute的ValueError，保留unknown→原动作未执行核实→同键人工retry；不直接调私有_sold，不以手工无proofqueue绕门禁，原不可靠库存另保零execute拒绝。bridge具名旧预留缺batch_id只能安全读取，不伪造来源。此为精确兼容范围，不授权全沙盒或其它旧测试重构。

## 状态回执、核对和重试

execute及自动/人工inspect统一核对实际 `payload.operation=mark_sold`、scope、原action_key、卖家/群、精确商品/数量/all_sold与预期版本。回包坏结构、错动作/目标、仅accepted/submitted、权限错误、超时/中断不能确认效果。原始execute与每次inspect的有限安全依据按现有不可变audit保留，不能后续核对覆盖最初未知回执。

unknown/submitted/中断不重复execute，GET不隐式inspect或写平台。人工核对沿用正常operator/CSRF/expected_version/原因；只有严格同动作明确未执行且provider明确允许仍用原键重试，才开放受控retry并再次核当前权限/数量/版本。消息 `definitely_not_sent` 不能授权平台写重试；换key、重启、改目标或重新启用均不能绕过。应用投影一次，部分/冲突保留其有限真实状态，不把整个范围写成功。

正常事项/动作页面按operation区分会员同步与报售，读原帖/原发布、卖家、商品、报售量/剩余量、提交与同动作核实、来源和回执历史。报售不冒充订单成交，不新增任意卖家/商品/数量平台写面板。

## 公开验证与交付

先主成功红绿：合成SCRM卖货callback→持久原文/outbox→标准full→08正常受控复核唯一原帖商品→本人带明确原帖关联的报售callback→既有业务生成mark_sold→可信合成平台实际应用但回unknown→connected正常动作inspect→严格同动作confirmed→重启/重复核对效果一次。不能预建publication、调私有_sold/_dispatch或构造后替换service作为主链。

配对覆盖部分及全部报售、错作者/群/原帖、显式publication/product冲突、多件/歧义、单claim零execute、排队后库存/数量/版本/归属变化、共享stock、坏回执/错目标和消息未发证明拒重试；合法未执行同键retry阳性保留。只跑专项及必要旧报售/桥接/09共享回执、05原帖零写接缝，不机械重跑全仓或12全矩阵。最终同产品实际Orca浏览器使用 `ORCA_CONNECTIVITY_SOLD_BROWSER=1` 和核实的 `ORCA_BROWSER_WORKTREE`，正常页面核原帖关联、未知/核实与安全历史；随机回环、临时库、密码stdin，finally关自建页/服务，不focus、不碰受管端口。

交独立票分支commit/push、完整基线/产品/交付SHA、精确远端读回、全范围、首次红例/修正、真实测试分列和正式外缺。CI豁免不查/触发/重跑/等待，提交带 `[skip ci]`；不合main、不部署、不启真实规则、不读正式凭据/库、不真实写平台或外发。正式provider报售含义、原子版本/权限、部分操作、幂等/inspect/重试合同及真实效果另留缺项。主控独立验收、串行集成、必要接缝/push读回后解锁。

2026-12-05固定候选与测试纠正：产品/永久测试冻结为 `80f9837408bc07faebeb73f30cb9ce7812f0d19b`，完整12文件均在上述授权范围。主控固定archive独立65 passed、1 failed，147.86秒；作者同一矩阵65 passed、1 failed，失败均为 `test_effect_before_timeout_is_inspected_after_restart_without_executing_again`。实际确认、效果和execute各一次断言已通过，冻结合成时间使两条audit按随机ID次序返回。仅允许该用例重启前推进合成时钟1秒；随后暴露的尾断言 `{}` 与既有Timeout捕获后安全归一 `{"state":"unknown"}` 不符，也仅精确纠正该断言并保留首次unknown/未关联与最终confirmed证明。两次原失败XML保留。产品不变，新增浏览器测试及说明可另提交；产品若再变必须重新冻结、独立验收。主控尚未集成或解锁。
