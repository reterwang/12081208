# 08 Sol独立验收：本群原帖受控复核与认领证据

日期：2026-12-05，Asia/Shanghai。当前状态：固定产品审查、独立测试、实际浏览器、最终交付及串行集成接缝均通过，开发分支已push并精确远端读回，08完整代码锁释放。CI依用户决定豁免，未查询、触发、重跑或等待，不计通过。正式提供方证据保留缺项，不整票关闭。

## 版本与独立范围

- 沿用Run `run_9a35a14b3d78`、唯一集成分支`codex/workbench-feature-connectivity`及总PR #10，未新建远程Task/Dispatch。
- 执行者 `/root/review_04_final`，独立票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-08`，分支`codex/connectivity-local-08`。
- 开工基线 `9cebdd67d680f449c099e0dccd130fbbdae9e206`；冻结产品/首个永久测试提交 `712748826944bed0ee69bbf4dc4f4d7cf6b31477`。
- 主控在独立归档 `runtime/connectivity-acceptance/08-7127488` 核对基线祖先、完整18文件差异及diff规范；10产品和8测试均处授权范围。后续只允许浏览器测试、说明/证据及协调文档，最终仍须核对产品一致性。
- 独立审查者 `/root/review_08_frozen` 从Git固定对象阅读全部产品/测试增量，分别检查Standards与Spec，未发现新增确定阻断或硬规范违规。记录 `runtime/08-frozen-review.md`；审查者未重复测试或浏览器。

## 已核实的隔离行为

正常connected工作台通过具名单帖POST串起API、remote、bridge和service。客户端只能提交服务器给出的复合recheck_revision；角色、CSRF、完整四维路由/当前epoch及原帖关联从服务器核对。旧版本409且零读源；GET、展开及刷新不调用证据reader、不产生外发或平台写。

公共复核按当前route检查已接受的原生引用认领，包括未run批次和已processed但身份/引用仍有缺口的记录。准确引用独立1/１/一显示claimed，不再标为成交或发货；它仍排除推荐并以transaction_claimed抑制新卖家。reader的complete声明不能盖过本地未知引用或身份缺口。

读后再次核对原帖关联/当前route/epoch；途中撤权与重新启用旧帖不能成为当前可推荐。失败、缺orders、错关联、较旧/冲突观测回读unknown，分别记录我方read_at与源observed_at。既有pending/shipment负向事实保留，后续读取失败、空历史或退款不恢复推荐；只有严格shipment为confirmed。

seller待核/一帖多件可读取严格关联的负向事实，继续product_id=None且不提升为可推荐。普通消息/handoff、catalog和membership使用独立机器来源授权；缺配/错类型/消息key自报权限拒绝。仅服务器sandbox_enabled保留旧隔离同key回投，原01标准full合法member accepted→duplicate及实际confirmed同步阳性保留。

正常页面保留原文/原短链，显示推荐、认领/发货各自证据与覆盖、源/我方时间及复核错误；busy防重、409不自动重试、撤权禁用、simulation/reply_admin无执行入口、401重登可再次复核均有永久验证。

## 固定产品验证

以下是各自真实运行结果，不将不同矩阵或重复场景相加为全量数量：

| 运行者及范围 | 结果 | 工件 |
| --- | --- | --- |
| 主控固定archive：新公开证据/UI两文件、事件伪造/可信去重、sandbox回投、原01full member及重启 | 32 passed，0 failed/errors/skipped，73.116秒 | `runtime/connectivity-acceptance/08-7127488-sol.xml` |
| 作者最终8文件专项及相邻回归，同7127488产品 | 185 passed，0 failed/errors/skipped，159.762秒 | `runtime/connectivity-acceptance/08-7127488-final.xml` |
| 作者规则送前/CSV必要接缝，同7127488产品 | 14 passed，0 failed/errors/skipped，11.300秒 | `runtime/connectivity-acceptance/08-7127488-rules-seams.xml` |
| 实际Orca浏览器，最终同产品 | 1 passed，0 failed/errors/skipped，65.689秒 | `runtime/connectivity-acceptance/08-7127488-browser/browser.xml` |

主控已实际解析上述XML；Node检查固定app.js语法通过。未重跑无变化07大矩阵或全仓；没有以CI豁免省略必要独立审查和公开验证。

实际浏览器从正常业务中心展开原帖并点复核，依次验证可推荐、缺orders未知、待发货排除、shipment确认、超时后保留历史、原生１认领与重启读回。主控实读 `group-product-browser-receipt.json` 和44条浏览器命令日志：6次reader、0 error、finally最后closed=true；随机5719端口无监听。主控目视检查recommendable、shipment-after-read-failure、claimed-after-restart三张截图，来源明确为合成fixture。零群外发与平台execute，不代表正式提供方已经就绪。

## 首次失败、精确兼容及修正

- 公开首红缺受控入口，首轮UI缺入口；随后主链和按钮已红绿闭合。
- 作者相邻候选曾71 passed/5 failed，均精确对应旧认领/观测或新卖家断言，未计入最终185项为通过。主控批准保留更强安全后果，并分别更新 `test_unverified_claims_do_not_bind`、`test_bad_association_and_old_status_cannot_supply_a_new_post`、`test_pending_quote_at_submit_persists_claim_and_blocks_reminder` 以及stock两个参数场景。
- 原新卖家不可推荐测试中的quote_status缺失独立1输入完全保留，后续同卖家新帖仍unknown/零外发；另增 `test_verified_non_quote_preserves_quota_for_next_eligible_post`，以明确可信quote_status=none配对证明首帖不耗quota、下一合法帖submitted。没有修改原危险fixture伪造阳性。
- 短审新增三条真实缺口：processed身份未知claim被跳过、reader TypeError/KeyError导致500并保旧正向、401后busy不清。均以公开永久反例修正后冻结7127488，不把早期失败抹掉；最终对应场景已在独立32项及作者最终矩阵中通过。
- 浏览器前第一条PowerShell命令曾拆错junitxml参数，0 tests、未启动服务；改独立参数变量后，首次实际Orca执行即通过。命令组装错误不伪记为一次产品或浏览器测试失败。

## 集成与正式边界

最终票交付 `097fc67fa71ce9e5a2e9214449ebdcac97d2e2a4` 已由主控核对：票树干净，基线9cebdd67及指定协调02c3bc2均为祖先，票分支远端精确一致。相对02c3bc2恰20个获准文件，最终middle_platform与冻结7127488零差异；bf396c5只补浏览器助手、接入说明和作者证据。

唯一集成分支串行合入形成 `8f17ca654b0e7a971bf118f9d2e734bd380286a9`，产品/测试/说明树与交付一致。主控针对该集成版运行正常持久full→connected显式复核、processed未知role认领缺口、撤群/重启旧revision三项接缝：3 passed，0 failed/errors/skipped，7.05秒；XML为 `runtime/connectivity-acceptance/08-integrated-8f17ca6.xml`。开发分支push后 `git ls-remote` 精确读回同一SHA，未合main。08代码锁释放，正式缺项不关闭。

08本方隔离合同可从已验收且push读回的8f17ca654b0e7a971bf118f9d2e734bd380286a9供09/17等下游消费；后续纯协调提交不改变该产品事实。07平台库存完整性不代替08订单/认领覆盖。正式provider身份、原帖/商品/卖家关联、完整订单/认领历史与源时效仍缺具名材料，reader默认未提供，不据合成验证关闭正式复选项。

未合main、未部署或更新受管工作台、未启真实规则、未读取正式库/凭据、未调用真实模型/平台/通知或群。原Desktop脏树只读，25及独立真实链路验收继续需另授权。
