# 10 Sol独立验收：本人报售与同动作核对

日期：2026-12-05，Asia/Shanghai。固定产品、独立两轴审查、具名测试修正、同产品实际浏览器及串行集成接缝已通过；开发分支push精确读回，完整代码锁释放。正式provider写权限、原子库存版本及报售/inspect/幂等合同仍缺，不关闭整票。CI依用户决定豁免，未查询、触发、重跑或等待，不计通过。

## 固定版本与范围

- 原Run `run_9a35a14b3d78`、唯一集成分支及总PR #10；本机owner `/root/review_04_final`，独立树/分支 `connectivity-local-10`，没有新远程Task/Dispatch。
- 开工 `e381ac23a46144fccc801ea5b09d77d260ca6a8b`；产品及永久测试 `80f9837408bc07faebeb73f30cb9ce7812f0d19b`；唯一测试补充 `738ee9ee45ac9f297bf55c5f4d2349cb160ed400`；说明/作者证据 `637a14f4d08370a26ee40098474f6644a9de6197`。
- 最终交付 `646890aeeb576e95d13923b57bf2edb6f7dc902c`，仅合入指定协调 `786ded5b2558d2e894ba13f340f730cc170461dd`。主控实际核对两个parents、基线祖先、普通push及远端精确读回、干净票树。10全部获准产品/测试/说明与637a逐文件一致，17全部产品/测试/说明与指定协调逐文件一致，09保留；没有追latest或覆盖并行14。
- 完整14文件：6产品、2新增测试、4精确相邻测试、`docs/seller-intake.md`及作者证据。Sandbox只改mark_sold具名查询/执行/核对/版本分支，不变更通用state perform/inspect/receipt、会员或messenger。全部原锁及窄扩见dispatch/10。

## 独立核实的行为

05正常卖货仍零publication、零平台写；只有合法本人报售到达才按原文字面短链、同route/epoch/作者唯一原帖、08当前唯一商品和07本人本群库存物化稳定本地报售锚点。显式publication失败不fallback，锚点不能resume为重新发布。单claim、歧义、错作者/群/商品不execute，报售保持seller_report与platform_order=false。

读库存权限不等于写权限；同snapshot显式sale_permission核同权威source、scope、主体/卖家/群/route、精确商品及expected_versions，准备、派发和retry重核。库存实际版本与原帖recheck revision分开，原reservation及共享stock别名保护保留。inspect核原动作效果，不要求已执行后的库存仍为旧版本。

execute与自动/人工inspect统一核operation、原key、scope、卖家/群、商品/数量/all_sold/预期版本、当前attempt及权威效果；有限安全回执追加immutable audit。unknown/submitted不execute，partial/conflict不全量投影，无结论inspect保留submitted。只有同动作inspect明确未执行且允许同键、当前attempt和现权核实才受控retry；消息未发证明无效。正常记录及锚点页面可回看来源、库存、写权限、提交/核实与历史，GET只读，无任意商品平台写面板。

## 审查与实际测试

Spec轴独立报告 `runtime/10-spec-review.md`：固定e381..80f完整12文件，0确定可达遗漏/越界/错误、0 P1/P2。独立Standards轴 `runtime/10-standards-review.md`：同固定差异及80f..738唯一测试增量，0硬规范问题、0需返工判断。主控实际读回报告、完整产品diff和测试增量；两个轴各自保留，不用一个轴代另一个。

工件根为主控忽略的 `runtime/connectivity-acceptance/`，表中不同矩阵不累计冒称全仓或同一最终矩阵。

| 范围与固定对象 | 真实结果 | XML |
| --- | --- | --- |
| 主控80f固定archive两专项/UI | 65 passed、1 failed，147.86秒 | `10-80f9837-sol.xml` |
| 主控738固定archive：具名timeout、共享stock、公开ValueError原键retry、旧seller partial | 4 passed，0失败/错误/跳过，7.70秒 | `10-738ee9e-sol.xml` |
| 作者738最终两专项 | 66 passed、1 opt-in browser skipped，0失败/错误，148.75秒 | `10-final-sold-v2.xml` |
| 作者80f必要旧报售/库存/桥接接缝 | 19 passed，0失败/错误/跳过，30.03秒 | `10-final-seams.xml` |
| 作者738的05原帖、08只读、09共享/UI接缝 | 21 passed，0失败/错误/跳过，34.80秒 | `10-final-public-seams.xml` |
| 同80f产品实际Orca浏览器 | 1 passed，0失败/错误/跳过，51.56秒 | `10-browser.xml` |
| 串行集成23648a5：报售timeout、共享stock、09inspect、05原帖及17人工follow重启 | 5 passed，0失败/错误/跳过，14.09秒 | `10-integrated-sol.xml` |

最初独立1F与作者65P1F均在timeout效果一次、confirmed和原key断言通过之后，由冻结合成时钟同刻audit按ID排序触发。仅具名测试重启前推进1秒；随后旧尾断言空receipt与既有Timeout安全归一state=unknown不符，clock-only再1F保留。主控读catch/归一代码后批准精确改该断言，并增加首次unknown/association_verified=false，永久测试补充738产品零变化。四项独立最终复验通过，不把修前失败抹去或产品变更伪称夹具。其它早期真实红绿见作者证据。

主控实际解析XML、browser日志/receipt：25步骤0error、最后closed=true，随机13841无监听；execution/effect各1、余量1。已目视来源、unknown和重启历史截图；原生SCRM outbound为空。合成密码stdin、随机loopback临时库、finally关闭自建页/服务；没有focus或物理输入。opt-in skip与另行实际浏览器通过分别记录，不计成CI。

## 集成与接力

主控串行集成 `23648a52b1066867379654d548914158224b5921`，产品/integrations/tests/docs与最终交付逐项一致；五项集成接缝、Node语法及diff检查通过。普通push后正式远端精确读回同一SHA，10完整代码锁释放，可从此精确已验收版本接力11。当前13票代码已验收集成，整票关闭仍7/24。

正式提供方报售含义、明确写权限、原子库存版本、部分/共享库存、幂等保留与原action/attempt核对及retry许可仍未就绪；本方sale_permission只是归一合同。未合main、部署或更新受管实例、启真实规则、读正式凭据/真库、调用真实模型/平台/飞书或群外发，25继续未授权。
