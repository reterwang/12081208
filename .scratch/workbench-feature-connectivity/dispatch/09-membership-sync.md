# 09 会员状态同步及同动作核对：完整接力合同

当前结果：产品6fbbfbf、最终交付1b581a77已独立验收，串行集成3d7746a48109f6445f0cf8d23f04103ea12be5e1后3项接缝通过并push精确读回，完整代码锁释放。正式缺项保留，见 `../evidence/09-sol-acceptance.md`；下文为开工与验收合同历史。

主控已授本票完整写锁。沿用原Run、唯一集成分支和总PR #10；07/08所需代码已独立验收集成，完整接力基线 `d9bf61143202bdcf365aaaae39c37e1800a2fa7b` 已push精确远端读回（产品8f17ca65）。主控已创建并核对干净票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-09`、分支`codex/connectivity-local-09`，owner `/root/review_04_final`。本机续办，无新远程Task/Dispatch；原业务前置及正式依赖保留，见`decision-code-dependencies-2026-12-05.md`。开工再核HEAD与干净状态。

读取根AGENTS、GLOSSARY、tracker、父spec、issues/09、CI决定、07/08最终验收和主控ignored `runtime/09-local-preparation.md`。现有动作核对已贯通正常API/remote/bridge/runtime，复用其权限、CSRF、expected_version、必填原因与公开页面；不新增会员任意改状态的入口、权限体系、动作队列或提供方加载器。

## 完整写锁预准

```text
middle_platform/contracts.py
middle_platform/business.py
middle_platform/workbench_runtime.py
middle_platform/web/workbench/app.js
```

新增测试允许`tests/test_workbench_connectivity_membership_sync.py`、`tests/test_workbench_membership_sync_ui.py`；必要精确相邻修改允许`test_workbench_connectivity_runtime.py`、`test_trade_business.py`、`test_workbench_bridge.py`。说明仅`docs/integrations.md`及本票`evidence/09-membership-sync.md`。其它已存在相邻测试先运行，只有实际兼容失败及明确旧契约才申请最小扩锁，不能批量给所有fixture填verified/complete掩盖缺项。

API/remote/bridge/server/config/store默认不扩锁。08已做两类独立机器凭据，09不重做。若确有服务端来源审计或当前读回缺项、07合同使合成adapter需要兼容，先交主控具体反例和精确文件；不预造正式provider。

## 最小行为与已知断点

1. 只接既有`sync_membership`，保留稳定商户、当前获准群和`remove_group_display_only=true`。可信member机器事件只是变化提示，须用权威读取核对当前joined/left、目标、来源观测/修订与当前权限；不信事件自报状态、source或员工名单，不改库存/售出、不授商户权限。
2. 源时效和乱序以获准提供方事实表达，不发明TTL。排队后到执行前再次核对当前状态/权限；已重入、身份变更、撤权、旧修订或读源失败不提交旧状态。保留full进程起点、恢复不补发、白名单epoch和暂停；来源当前不等于允许重放旧动作。
3. 修正我方`SemanticTradeBackend.inspect()`把`action.kind=backend`误作operation的断点，核对必须携带实际`payload.operation=sync_membership`和本动作关联上下文。我方归一化合同不冒称正式提供方已发布字段或路径。
4. 持久占位和稳定动作键在外部调用前成立；execute超时/中断/unknown/submitted后只做同动作只读核对，不重发。execute、自动inspect和正常页面inspect使用一致的有限状态/同动作及目标关联校验；坏结构、错动作、错目标、无权和超时不确认、不停掉独立模块、不制造未执行证明。
5. 用现有不可变审计保留有限安全原始execute/inspect回执、实际来源/关联和判定历史，再更新当前动作结果。不把本地请求ID或受理当成平台效果已核实，不丢最初回执。
6. 人工重试只在同动作明确未执行且提供方合同明确允许同键重试时开放，再核最新版本、原因、身份/权限和当前状态。消息的definitely_not_sent不能授权平台写入；unknown、重启或换key都不是重试许可。保留消息既有核对/重试旧契约，不顺带重做10报售语义。
7. 正常动作列表/抽屉按payload.operation区分会员同步和货源变更，显示稳定目标、当前来源判断、提交/核实状态、原因及回执。GET只读，不核对或写入；现有核对按钮保持同动作和版本，不新增自由member/state写面板。

主控开工方法收口：仅sync_membership采用具名membership_evidence及严格同动作execute/inspect合同，消息和mark_sold保留原合同交各票处理。源target、当前状态/权限、稳定source_change与同来源单调revision来自权威resolve；现有可信事件只作提示，不新增全入口必填字段，显式提示若存在则逐字段核对。仅同一明确source/target范围内比较revision，不把任意provider版本猜作数字、不以我方read_at造源时效。不同event包装同一权威变更只指向首批次原动作键。01full及test_trade_business的membership阳性可局部具名增强合成权威proof，保留原事件/流程与阳性目的，不给所有Backend默认补可信。

## 验证和交付

先公开红例再最小修复。主阳性是标准`create_app(settings, trade_adapters=...)` full经可信member入口排队→执行已应用但回包不明→connected正常页面inspect→严格同动作confirmed。证明同event重复/冲突、并发、轮询、重启、重复核对不增加execute，不改商品库存/售出、不发群消息；保留原full合法member阳性。失败覆盖旧源/乱序、排队后重入/撤权、缺证据、错关联/坏核对及错误重试证明；正确未执行证明和仍同key的受控重试成对验证。

先新增专项/UI及必要业务/桥接/full接缝，保留相邻消息未知防重与原证明；不机械重跑无关全仓矩阵。同最终源码实际Orca浏览器从正常动作列表/抽屉完成核对/回看，用独立`ORCA_CONNECTIVITY_MEMBERSHIP_BROWSER=1`和已核实浏览器容器，不用会被SCRM夹具清除的标志，不focus，finally关页/随机回环fixture。

正式provider身份/读写/inspect、源时效/修订、目标与动作回执关联、幂等保留和允许重试合同若缺，真实同步保持阻塞；不猜实际API、不试写、不凭合成回执整票关闭。只在票分支commit/push，交完整基线/最终SHA、精确远端读回、完整diff、永久红绿、适用浏览器和实际passed/failed/skipped及缺项。CI豁免不查询/触发/重跑/等待，commit带`[skip ci]`；不合main、不部署、不访问正式凭据/库或真实群/平台。主控独立验收、串行集成、必要接缝和push读回后解锁。
