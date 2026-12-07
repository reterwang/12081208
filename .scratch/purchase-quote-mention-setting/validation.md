# 求购引用与可选 @ 验收记录

基线：`3087ad0afb81245375c1403df83011be6505c11c`。在独立工作树实施，未修改主工作目录、受管实例、运行服务、真实群或私有数据。

## 行为验收

- 管理员按群保存「引用回复时是否 @ 求购人」，默认否；旧设置读取不写库，缺字段按否。非布尔值被拒绝，沿用管理员、CSRF 及操作员只读权限。
- CSV 有货与已核实无货、SCRM 本机机器接口、本机样本运行器均消费同一参数。选是时先引用，随后单独 @ 同一原生求购作者，昵称不能改变目标；选否保持只引用。
- 每步独立持久占位，核对命令与客户端回执。引用超时或回执不明时不 @；@ 超时、回执不明或门禁撤销时保留部分完成，两步结果分别可见。
- 重复请求、并发请求、进程中断和重启不重发、不补 @。参数在判定与发送之间改变时不发送旧预览；向旧只引用动作追加 @ 的请求指纹冲突被拒绝。
- 原生引用回传核对保留原接口 `submission`；即使引用回传已核实，@ 未提交或结果不明仍分别保留，不认定对方收到或已读。
- 管理界面以布尔值保存是 / 否，并显示引用和 @ 各自结果、部分完成和原回执。旧回执缺少分步依据时不能显示“引用与 @ 均已提交”。

新增 49 项离线参数化用例，另扩充既有管理界面交互用例。所有验证使用临时库、合成回调与通道替身，禁止真实网络与普通发送。

## 验证命令

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m pytest -q -p no:cacheprovider tests/test_wecom_purchase_quote_mention.py tests/test_wecom_test_purchase_quote.py tests/test_scrm_quote_reconciliation.py tests/test_scrm_local_test_quote.py tests/test_workbench_quote_reconciliation.py tests/test_wecom_workbench_ingress.py
python -B -m pytest -q -p no:cacheprovider tests/test_workbench_wecom_group_rules.py tests/test_workbench_group_csv_inventory.py .scratch/workbench-main-switch
python -B -m pytest -q -p no:cacheprovider tests/test_wecom_purchase_quote_mention.py -k echo
git diff --check
```

通道与引用回传回归：270 passed。工作台、CSV 与本机适配器回归：209 passed，1 项基线已有失败。最终补充“引用回传后继续只读核对 @ 后续回执”的检查：3 passed，35 deselected，其中 1 项为新用例，2 项为针对最终调整的重跑。共 480 项不重复用例通过，1 项基线已有失败；`git diff --check` 通过。

## 基线已有失败

`.scratch/workbench-main-switch/test_patch_scrm_release.py::test_real_workspace_source_can_be_patched_in_temporary_files_only` 的旧部署补丁模板未同步先前增加的 inspect 入口导入及路由，匹配不到完整文本锚点。此工具及 SCRM 入口本轮均未改动。

在未修改的 `quote-receipt-ecaabd2` 工作树、同一基线 `3087ad0` 单独执行该用例，复现同一 `result.count(after) == 1` 断言失败。本轮不修改该旧工具，不将它用于部署或把失败计作通过。

## 运行实例边界

当前完成源码、合成离线验收及本地 Git 提交，尚未推送、合并或更新运行实例。运行中的 Excel 测试适配器需在另行获准的实例更新时，保留其既有 Excel 读取和数据目录，接入同版群规则与发送器；SCRM 需同时包含 `scrm_wecom_quote_mention.py`。默认否不改变既有只引用行为；新消息的真实 @ 可见性仍需部署后由接收端验收。
