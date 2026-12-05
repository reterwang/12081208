# 04 主控独立验收

当前状态：最终交付已独立验收，串行集成、必要接缝及push精确读回通过；04完整写锁已释放。

## 版本与范围

- 唯一集成树：`workbench-connectivity-sol`，当前主控文档基线 `d11dabab09e55a7742d7f1a042b58aa98b72dcdd`。
- 已验收前置产品：`daecad524e3297d70100292d06dfd86941fd55cd`。
- 初次固定04产品：`c02cbd4e9fbdd897999c68f8339b5334033fe19d`，来自04提交 `24b1688164a48c37a24887464f5cdc7e836e5eb8` 正常合入12已验收版本。
- 主控实时核对票树干净、19份实际变更均在原04产品/测试/说明范围及单独批准的 ingress 精确字段断言范围内。未移动原脏工作树，未改正式运行实例。

## 独立反例及返工

1. 只读验收代理在标准 `create_app` full 构造及公开HTTP复现：正常新购经人工完成后，对原已处理来源batch执行不带 `recognition` 的 `resume`，返回200并增加识别版本；再次运行生成同来源的新active求购。`continue`、不带替换识别的 `correct/associate` 以及关联issue递归同样可绕过。旧实现只在携带替换识别时检查已登记/人工决定。已返原作者要求统一所有重排入口的守卫，同时保留未登记批次的正常暂停恢复。
2. 主控在现有CSV群货盘夹具、合成公开群入站及原生引用认领上复现：A机型3台、有两条同商品原帖；B机型1台；引用A原帖认领后，以A/B任选且共享总量3查询。`_lookup` 返回 `matched`，实际匹配只剩B的1台。数量在CSV按商品排除前累加，保留了已排除A的3台。零外发。已返原作者要求从最终有效匹配汇总去重库存，保留不同原帖来源。

反例探针仅使用临时目录、离线夹具和网络拦截；首次主控探针因夹具没有 `.service` 属性而未执行查询，改为读取 `case.client.application.extensions['trade_service']` 后复现第二项，不计首次探针为通过。

## 验证口径

作者在c02报告核心111、目录137、相邻267及接缝242通过，另有1项Windows符号链接跳过；实际Orca浏览器1通过。以上保留为c02历史结果，不能代替返工后的最终版验收。

## 返工固定版

- 新固定产品 `cd31a1ae7fac4244b46bdedf5804843a4f9c9028`，直属父提交c02。主控核对树干净，增量只有 `business.py`、`wecom_group_rules.py`、本票永久回归和条件说明，`git diff --check`通过。
- 重排守卫统一覆盖无替换识别结果的所有分支；未登记批次正常暂停恢复保留。作者另经标准full公开HTTP复现已确认澄清消息可重复发送，同处修复禁止已确认消息及已有本机回声的提交消息换处理版本重放，原动作仍可只读核对。
- CSV共享数量在全部认领排除后、最多三件展示截断前汇总。主控独立复现过修复中间版的四件各1台、总需4却empty反例；最终保留四台总量和三件展示，需求5仍不匹配。
- 主控在cd31实际运行两个CSV永久用例：`test_csv_model_options_count_only_final_products_after_a_claim_excludes_repeated_posts` 与 `test_csv_model_options_total_is_not_limited_by_three_display_recommendations`，**2 passed，0 failed/skipped**，6.07秒。`node --check middle_platform/web/workbench/app.js`通过。全部离线、零真实外发。
- 独立验收代理在cd31对原4个batch决定入口及自动生成issue递归入口逐一核实409：batch、demand、issue、actions、audit均不写入；继续运行仍只有原已完成事项、零发送。未登记批次公开pause/resume正常200，随后processed并生成一条正常澄清事项。前后SHA一致、树干净，限定审查无遗留可复现P1/P2。
- 作者cd31最终核心135通过；业务/群规则/CSV221通过；实际Orca浏览器1通过、76未选中。另增跑原04派单外的 `test_workbench_controls.py` 后，接缝组122通过、4失败，均为旧跨G01/G02共用事项断言。本票明确按群归属，主控审阅后批准最小单文件测试扩锁：两个独立事项分别保留来源及原G01条件，G02继续工作；原暂停、额度、历史动作及无补发断言全部保留，不回退产品。c02独立归档复现同4失败，获准调整后controls整文件及暂停恢复26通过、0跳过；产品仍固定cd31，不因此重复核心或同版浏览器。

## 最终交付与集成

- 最终交付`1485d915b3c363854fb2a75e84e1fce41fbaf375`及正式远端`codex/connectivity-local-04`精确一致，票树干净；基线d618、已验收12和cd31产品均为交付祖先。cd31到tip只有获准controls测试及完整本票证据，产品差异为空。
- 独立reviewer复核controls保留全部原控制/blocked batch/额度/旧动作无补发断言，证据无待补占位，原始日志、结构化浏览器及3张截图均存在且计数一致。主控实际查看重启后的已结束事项截图；没有为纯测试和证据提交重复浏览器。
- 唯一集成分支串行merge为`509369609df9869236d862853a59df024592fc9a`，无冲突；相对交付tip的`middle_platform/integrations/tests/docs/.scratch/workbench-main-switch`全部diff为空。未合main，未部署。
- 同集成版必要接缝：正常持久SCRM入站→标准full→connected、恢复和重启；关联issue的旧batch恢复拒绝；控制恢复不从现库存重建旧回复，共**3 passed，0 failed/skipped**，6.44秒。Node语法与diff检查通过。
- 开发集成分支普通push成功，`git ls-remote origin refs/heads/codex/workbench-feature-connectivity`精确读回5093696；至此释放04全部锁。22已从该精确已验收SHA在独立票树接力，无需用户追加批次命令。

```text
python -m pytest -q -rs tests/test_workbench_connectivity_demand_lifecycle.py::test_normal_persistent_scrm_source_reaches_standard_full_connected_and_survives_restart tests/test_workbench_connectivity_demand_lifecycle.py::test_normal_full_batch_requeue_without_replacement_cannot_recreate_a_human_ended_demand[complete-issue-resume] tests/test_workbench_controls.py::test_resume_does_not_rebuild_queued_initial_reply_from_current_catalog
node --check middle_platform/web/workbench/app.js
git diff --check
```

全部命令使用隔离Python3.12.13，清除继承的运行参数及按需浏览器开关，临时数据与合成依赖，无真实网络或外发。完整作者证据见[04-demand-lifecycle.md](04-demand-lifecycle.md)。

CI依用户明确决定豁免，未执行且不计通过；正式模型/目录/平台、受管部署及真实群独立验收没有执行。本轮不以合成证据宣称全部开启或正式就绪。
