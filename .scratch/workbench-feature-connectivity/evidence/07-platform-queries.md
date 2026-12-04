# 07 平台查询接通证据

- Run：`run_9a35a14b3d78`；交付只进入既有总 PR #10，不新建 Worker、Run 或 PR。
- 票树：`C:\Users\admin\orca\workspaces\自动化群运营系统\connectivity-local-07`。
- 原基线：`ad9c94359404de897cf554239e127ef509420cdc`。
- 冻结产品及永久测试：`f421ead08596e9cb0c50f66a0ed6a184d39565d9`，提交消息带 `[skip ci]`；该版本交主控归档独立验收。
- 本票只用离线合成数据与获准 Orca 随机回环浏览器。不访问正式平台、真实模型、真实群或在用 SCRM，不部署、不合主线、不查询或等待 Actions。

## 实际改动

严格查询合同绑定实际查看者、原始归一化条件和显式卖家/群范围，保留可核验源版本、覆盖及安全未知原因。标准 `full` 实际 `TradeRecognizer` 工具与业务查询都消费该合同；普通查询继续全部授权货源，优先群仅排序和群小计。只有完整且有权的明确空数组可作为无匹配；普通数量不可靠的已知匹配继续保留且不报精确数量。

原引用只读核对原文字面链接、原集合商品 ID、实际查看者、卖家、群及当前覆盖，不搜索相似库存。Scoped JSON、指纹固定本机 JSON 与 Sandbox 返回自身实际枚举和版本证据；源观测时间不明保留空。Workbench 合法 `example.local` 别名同时回显嵌套原引用，不放宽严格合同。

标准消息批次保留 `adapter_approved_mapping`，明确其不等于正式身份认证；身份集和商品库存集分域，不比较二者 dataset ID。正常求购与发布详情、运行链路及历史展开显示实际查询范围、来源、覆盖、我方时间、源观测缺项和安全未知原因。条件及关联历史沿用原审计库，以实际版本及完整安全回执构造稳定身份，保留早返回分支和人工关联的真实查询事实。

## 红测与兼容修复

公开标准链采用合成 SCRM 回调、原文及 outbox 持久交接 → 正常 `create_app(settings, trade_adapters=...)` full 工厂 → 实际 TradeRecognizer 目录和只读工具 → connected 工作台。仅模型接口与实际平台适配器边界受控，不直接写需求/发布制造成功主链。

1. 缺 `products`、真实工具无绑定回执、原引用未保存源证据、映射上下文冲突、仅嵌套合成来源误标平台及 UI 缺查询依据等，先公开红测后逐项修绿。保留权限、来源冲突、分页、分支不全、空/未知、数量不可靠、模型范围覆盖拒绝和零外发断言。
2. 历史专项首次有效红测：7 failed / 30 deselected，13.36s。同一受控时刻三个不同空集条件丢中间回执；普通发布完整空、歧义、价格冲突、未知四种早返回没有不可变查询证据；人工关联缺真实查询审计；原引用纠正仍保留旧回执。修复后七例在83例专项中全部通过，没有推进测试时钟掩盖碰撞。
3. 引用历史 UI 首红 `历史查询依据` 缺失，修正正常运行链路展开后 `tests/test_workbench_platform_queries_ui.py` 3 passed，1.02s。历史区按条件/关联版本展示查询与原集合回执，所有值经过转义。
4. 较早相邻大集合实际为 401 passed、11 failed、1 skipped，140.21s。11失败均为本机样本：本票错误地把身份 roles dataset 与库存 dataset 等同，主控独立无07基线43 passed；已在产品内去掉跨域比较，不改原权威身份夹具。最终43样本专项均通过。
5. Workbench 原有合法引用与部分/全部报售用例先实际1 failed / 25 deselected，1.56s；获准仅修 `WorkbenchBackend.resolve_product_reference` 的嵌套原引用映射，最终同一旧阳性通过。
6. 主控确认原无07基线的 `test_trade_group_priority.py` 五个旧跨群/私聊合并假设失败；本票仅按已验收04/05同人同群所有权更新夹具。原跨授权群查货、源条件、总量、群排序及正确跟进边界继续断言；子任务先5失败后5通过，再19 passed，最终大集合中该文件全过。未恢复产品跨群隐式合并。
7. 冻结前精确兼容三例实际1 passed / 2 failed，5.26s：旧测试包装只改flat来源而与新增真实嵌套证据冲突。获主控授权，仅移除 lifecycle 两处多余flat source覆盖，并使 reply 单个样本包装同步其真实sample域/库存集且保留原源ID、版本、覆盖；不放宽产品来源冲突校验，不删旧阳性或零发送断言。

## 最终已执行验证

Python：协调机现有隔离环境 `workbench-connectivity-sol/runtime/connectivity-acceptance/venv/Scripts/python.exe`，`-B -m pytest -q`。运行前清理继承的 TRADE / WORKBENCH / WECOM / SCRM / MIDDLE_PLATFORM / Q13 / AUTOLOOP 环境项及 NODE_OPTIONS；不清理明确授权的 ORCA 浏览器标志。

冻结产品前实际 83 passed / 26 deselected，80.64s：

```text
tests/test_workbench_connectivity_platform_queries.py
tests/test_workbench_platform_queries_ui.py
.scratch/workbench-main-switch/test_sample_inventory.py
tests/test_workbench_runtime.py
-k 'not actual_connected_browser and (not WorkbenchRuntimeTests or test_supplier_reference_partial_and_all_sales_refresh_the_live_catalog)'
```

其中平台36例、UI3例、样本43例、既有runtime原引用部分/全售1例。实际浏览器用例在此命令被明确排除，不把它计作通过；25个不相关runtime用例同样排除。

最新 UI 历史原引用增量后另实际3 passed，1.02s。精确测试包装修复及审计相邻引用正例共实际6 passed，6.84s：

```text
tests/test_workbench_connectivity_demand_lifecycle.py::test_normal_persistent_scrm_source_reaches_standard_full_connected_and_survives_restart
tests/test_workbench_connectivity_demand_lifecycle.py::test_normal_full_multiple_accepted_models_share_quantity_and_recheck_structured_facts
tests/test_workbench_wecom_reply.py::test_connected_preview_keeps_the_vendor_message_id_and_rejects_stale_or_ambiguous_evidence
tests/test_trade_inbound_references.py::test_price_conflict_rechecks_the_original_link_on_catalog_change_and_resolves_issue
tests/test_trade_inbound_references.py::test_operator_can_correct_a_description_using_the_same_original_link
tests/test_trade_inbound_references.py::test_repeated_valid_share_reuses_publication_and_sold_reference_cannot_revive_it
```

主控从冻结产品 `f421ead08596e9cb0c50f66a0ed6a184d39565d9` 独立归档后执行平台/UI39、样本43、既有runtime原引用部分/全售1及精确 lifecycle/reply 接缝3，共实际 **86 passed、1 deselected、0 failed、0 skipped，86.12s**。已读取主控 `runtime/connectivity-acceptance/07-f421ead-sol.xml` 核对 tests=86、errors=0、failures=0、skipped=0；实际浏览器明确排除，另行执行。

`git diff --check` 通过。没有将较早大集合的11失败或浏览器跳过记录改写为通过；修复后只重跑受影响样本与接缝，不机械重复大矩阵。

## 实际浏览器

三次实际运行均使用冻结产品 `f421ead08596e9cb0c50f66a0ed6a184d39565d9` 和明确标志 `ORCA_CONNECTIVITY_PLATFORM_BROWSER=1`，运行于主控已核实的 worktree 浏览器容器、随机回环端口，禁用外发。不触碰受管19483/19484、18082或SCRM18079；原日志与失败JUnit全部保留。

1. 产品冻结提交直接运行：**0 passed、1 failed、0 skipped，30.19s**。正常登录、匹配详情、截图及链路成功；测试在技术详情未展开时读取 `innerText` 而失败。finally 的旧位置参数 `tab close <id>` 不合CLI合同，自建服务已关闭，随后用 `orca tab close --page 912d6e50-166b-465a-88c7-f4846506112a --environment local --json` 实际关闭遗留页并读回 `closed=true`。获准仅修测试助手：正常点击展开技术详情，关闭页使用 `--page`，提交 `194a4e69767fb74750d0ae2f3fecbcd6244da986`。
2. 助手提交194a4e6运行：**0 passed、1 failed、0 skipped，84.36s**。实际完成匹配、完整空集、缺覆盖/无权/超时/来源冲突四种未知及卖家显式范围；重启后发布助手错误要求整个数据库只有一条发布，实际上前后两条发布均应保留。finally 日志 `command=tab / closed=true / error=null`，正常清理。获准严格按实际接受SCRM回执的 `batch_id` 或 `source_batch_ids` 唯一选中对应发布，不按列表顺序猜选；新增永久无浏览器共存回归先 **1 failed，4.62s**，修后 **1 passed，3.54s**，提交 `f95fefb85aea4f78abac4741b0d06fcd31e0d263`。两次助手提交均只改 `tests/test_workbench_connectivity_platform_queries.py`，主控独立审查无阻断，产品保持冻结。
3. 助手提交f95fefb最终实际运行：**1 passed、0 failed、0 skipped，106.60s**。经正常持久SCRM入口、真实识别器和full装配，从connected页面查看匹配、全部授权范围和源版本、完整空集、四种未知及脱敏原因、卖家限定查询和原商品集合回执；正常点击展开技术详情后读取可见 `innerText`。同一完整数据库重启保留两条发布和原引用，重复SCRM事件不扩大证据/查询或产生外发。机器回执记录独占页 `1b4c0bd2-bda4-4c63-8e56-b7d4440afe9a` 和随机源 `http://127.0.0.1:9166`；日志末项为 `command=tab / closed=true / error=null`，结束后核对9166监听数为0。

所有实际工件均在主控树的忽略目录，绝对根为 `C:\Users\admin\orca\workspaces\自动化群运营系统\workbench-connectivity-sol\runtime\connectivity-acceptance`：

- 第一次：`07-platform-browser-f421ead/platform-browser-log.json`、`07-platform-browser-f421ead.xml`。
- 第二次：`07-platform-browser-194a4e6/platform-browser-log.json`、`07-platform-browser-194a4e6.xml`。
- 最终：`07-platform-browser-f95fefb/platform-browser-log.json`、`07-platform-browser-f95fefb/platform-browser-receipt.json`、`07-platform-browser-f95fefb.xml`。
- 最终三张实际截图已从Orca临时截图路径原样复制至最终目录并逐一核对SHA-256：`01-matched-demand.png`、`02-unknown-demand.png`、`03-original-reference-history.png`；已目视检查正常匹配、来源冲突未知与原引用链路，无凭据出现在页面。

最终截图SHA-256分别为 `D3B3CE1CFB9F577E95E27C1EDBE31095777F728D5CD0ED4074A5A21EB112BA3E`、`F983C5118AFC2897333EB52644C7CD203B03EFD267A871E2FF9E7503E46EFA3F`、`5EB75A360FDA18E448ED385C1C9BEEF71E80E773EAE65ED72F74635DF9D80451`。测试助手修正不将前两次失败改写成通过；最终通过不代表正式平台或真实群验收。

## 仍需独立验收的外部边界

本方 `/v1/trade/*` 语义合同不是已核实的提供方接口；正式查货提供方、正式原商品集合和原生买家入口/身份仍属独立接入任务。群商品原帖覆盖与普通库存 `product.group_id` 不同，07不代替08原帖证据。正式身份、真实模型/SCRM、原生@引用、买家原生跳转及收件人读回没有在这些合成结果中冒充通过。不开启任何生产开关，不部署或更新受管实例。
