# 05 卖货与报售识别整合：本机完整票

当前 Codex Desktop 为唯一主控和集成写入者，沿用 Run `run_9a35a14b3d78`、集成分支 `codex/workbench-feature-connectivity` 与总 PR #10。04及22已独立验收、集成和push精确读回；本票现正式授予下列完整产品与测试锁。

- 固定开工SHA：`1c4f20ca7306828453c24e0961f3b6c48b614aaa`，含已验收01/02/03/04/22/23及12隔离代码。正式远端集成分支已精确读回一致。
- 唯一票树：`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-05`，分支`codex/connectivity-local-05`。主控已创建并核实HEAD与基线一致、树干净。
- 执行者：`/root/review_04_final`，本机直接接续，无新Orca Task/Dispatch，不冒用旧sender；只有主控写集成分支、正式票、状态与总PR。

## 必读与完整范围

读取根 AGENTS、GLOSSARY、tracker、docs/integrations.md、父 spec、issues/05-seller-intake.md、CI豁免决定及 `.scratch/workbench-feature-connectivity/runtime/05-local-preparation.md`。原脏目录仅作经核对的方法参考，不reset/clean/switch、不整提交cherry-pick、不整包迁入。

产品完整锁预准：

```text
middle_platform/seller.py
middle_platform/recognition.py
middle_platform/business.py
middle_platform/group_product_posts.py
middle_platform/web/workbench/app.js
middle_platform/runtime_readiness.py
middle_platform/web/workbench/admin.js
```

新增测试允许 `tests/test_seller_intake.py`、`tests/test_workbench_connectivity_seller_intake.py`、`tests/test_workbench_seller_intake_ui.py`；必要既有测试允许 `tests/test_trade_inbound_references.py`、`tests/test_workbench_group_product_posts.py`、`tests/test_catalog_purchase_trade.py`。文档仅 `docs/seller-intake.md` 与本票 `evidence/05-seller-intake.md`。其它相邻测试只运行；范围不足须先把反例和最小扩锁交主控。

04验收后应已由标准server加载目录并保持通用 `TradeRecognizer`；先核实固定SHA再复用，不另造求购→卖货专用包装器，不改正常启动入口。05不迁 `GroupMessageSupplies`，不把自报库存变成可匹配平台库存，也不做10报售状态执行。

## 最小实现方法与必须行为

1. 在04通用主干的sell分支增加卖货schema、逐原消息证据及目录核验。继续保留buy/revise/cancel/complete/sold/customer_service/clarify及answer；失败卖货只转相应待核，不能吞掉同批其它已验证意图。
2. 每件自报商品保留型号/版本、报价、数量、机况原话、原短链和原生来源。两原帖不串链接、规格和价格，目录候选不能代替商品身份或补造用户条件。模型输出和原话不一致、来源错绑、未唯一机型或目录失败均有持久理由和可见待办。
3. 处理已核对的静默丢弃缺口：`GroupProductPosts.collect`当前要求一原消息恰好一个sell mapping，而business在collector接管后直接返回；一帖明确多件不能processed但无候选/待核。可保留一条原帖及多份逐商品提取证据；若当前平台证据只支持一个商品，则保持候选待核及原因，不降低可推荐门槛或伪造多个平台商品。
4. 将 `seller_intake`、目录摘要、原始提取、有效处理和逐项失败落到同一个batch/来源详情与审计。缺链接、来源不足和识别异常正常页面可见；卖货不是“不求购”的静默成功。
5. 本人sold/报售继续核对稳定卖家、群和唯一事项，多个候选、跨群/他人、数量不明不误改。显式publication_id与product_ids必须彼此一致，不能只因另一件商品也属于同卖家同群就扣其库存并改本事项；主控已通过既有公开ingest/run复现，最小反例见`../evidence/05-sold-ownership-probe.md`，归本票关联保护。只承接识别与关联证据；不能把原帖、认领或自报售出当平台订单。保留既有安全执行行为回归，新增状态写入归10。
6. 正常批次、待办、货源/原帖详情展示每件证据、原话、目录和待核原因，明确这是自报提取；实际库存/可售/平台价格单独核验。目录实际加载情况和缺项在现有运行状态读回，不建设新阶段或新后台。
7. 用合成SCRM回调→持久原文/待交接→正常标准full（不替换recognizer）→connected→实际Orca页面联验；重复事件和恢复不重复事项/候选/动作，重启保留来源与决定。保持01/02/03/23已有起点、暂停、有效文案和仅补入站语义。

标准装配可参考已集成22的`trade_adapters={"clock": ...}`及04通用识别HTTP夹具；主成功链不要在构造后给service补装目录、recognizer或runner。旧seller校验只保证数值合法和原文包含，不证明报价/数量/机况含义及逐商品归属；保留跨帖互换报价、数量和属性的公开反例，只核明示证据，不能以目录替用户补齐字段。

## 旧成果复用与边界

原目录 `seller.py` 的schema/源证据和 `.scratch/seller-intake-connection/` 的反例可选择性适配；原 `CatalogTradeRecognizer` 仅purchase→seller，不能迁入。旧文档中的本地结构化库存/人工核库不自动成为本票范围。先核对具体源字节和当前改动，禁止整包或把历史测试结果计为本轮结果。

正式模型、当前目录、商户/原生群身份及平台证据分别报告依赖；本票可做完整隔离成功接线，不能凭替身宣称正式就绪。07/08真实平台、06图片、10执行及25真实外发各守原边界。

## 验证与交付

按tdd先复现上述公开入口缺口，再最小实现。先新增专项，再相关原帖/归属/目录和04接缝；不重复12已通过的全矩阵。建议：

```text
python -m pytest -q -rs tests/test_seller_intake.py tests/test_workbench_connectivity_seller_intake.py tests/test_workbench_seller_intake_ui.py
python -m pytest -q -rs tests/test_trade_inbound_references.py tests/test_workbench_group_product_posts.py tests/test_workbench_group_product_evidence.py tests/test_posting_publication.py
python -m pytest -q -rs tests/test_catalog_purchase_trade.py tests/test_workbench_connectivity_demand_lifecycle.py tests/test_trade_business.py tests/test_trade_target_ownership.py tests/test_trade_media.py tests/test_workbench_connectivity_runtime.py
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```

正常实际Orca页面检查成功、多帖/一帖多件、缺项待核、原生来源及报售关联边界；复用已核对浏览器容器，URL指向票源码临时回环服务。本票新增用例采用独立`ORCA_CONNECTIVITY_SELLER_BROWSER=1`与`ORCA_BROWSER_WORKTREE=path:C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol`；不要使用会被SCRM夹具清除的`SCRM_*`开关。不focus，密码stdin，finally关闭页及fixture。Node假DOM不替代该步。

CI用户豁免：不触发/重跑/查询等待Actions；未运行不记通过，适用commit带 `[skip ci]`。不合main、不更新受管实例、不用真实模型/飞书/平台写入/群发送，不读取正式凭据或库。

只在票分支提交，交付最终完整SHA、完整diff、基线关系、实际命令与passed/failed/skipped、首次失败/修正和剩余正式缺项。产品新版本须先合入票分支并验证，不为纯主控文档无限追赶。不改正式票/程序状态/总PR。主控独立验收、串行集成、接缝和push精确读回后才释放整票锁，不自行接下一票。
