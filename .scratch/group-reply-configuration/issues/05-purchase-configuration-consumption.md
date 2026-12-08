# 05：求购首查消费统一作用范围与消息组合

Status: ready-for-agent
Execution status: not-started
Type: task
Blocked by: 03（共享配置和四组合合同验收通过）
建议承担：候选 asus16 公共配置执行线，实际派工前重查环境，与 04 错峰。
规模／难度：中／中。

**What to build:** 现有求购首查有货／无货在实际业务和当前样本／Excel 消费路径使用统一有效配置与四种组合；配置来源、预览和实际正文一致。继续保留既有查货语义和兼容文案，不在此单设计新的首查文案或模板改版。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 复用 02 的首查继承、可选艾特和只读核实，以及现有等待、真人回复跳过、生效条件、货源覆盖、原求购及身份核验、启用代际与时间门槛。
- 当前 Excel 专用正文不能继续绕过有效配置；不同样本消费者不能互相代替验收。

## 允许范围及停止条件

允许 S01／S02 的统一作用范围、消息段开关、已有正文的兼容映射、预览／实际消费者、回执和配置 UI 接入。不得将首查 unknown 变成无货，不新增文案承诺、跨群查货、主动追问或新首查专属模板规则。

## Acceptance criteria

- [ ] 首查两个结果各自的全局／本群来源和消息组合可配置、可读回，保持旧设置不重置。
- [ ] 有货／无货预览与实际计划使用同一有效配置，实际 Excel 消费者也接通，不只改另一个样本入口。
- [ ] 四组合提交预期段；引用原求购、艾特该求购者；仅艾特不要求先提交引用，全关仍完成匹配和后台事项。
- [ ] 当前条件、匹配证据、真人已回复、取消／暂停、过期及 unknown 各门禁保持；unknown 不套无货文案。
- [ ] 保存无需重启，新触发用新值；旧消息、旧单引用、已预留动作不迟补艾特或改写正文。
- [ ] 首查正文新鲜度不误阻其他场景；借用历史正文不被当成新文案已确认。
- [ ] P-CONFIG、P-SEND、P-ADAPTER 和相关首查回归通过，覆盖当前实际消费路径与前端读回。

## 交付与验收边界

覆盖 S01／S02，T02–T04、T07、T11、T13、T16、T17。04 若已包含在本次选定已验收 head 中，同时检验变量；尚未包含不构成固定正文验收的阻塞，14 负责最终组合。未进行真实群验收时明确记为待验，不重发历史求购。

## Comments

- 2026-12-08：拆分已批准，正式发布；本单 `not-started`，本轮不派 04+。最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取。
- 2026-12-09：laptop32 `ZZ-20260807WMKK/admin`，执行机 Run `run_2e917e7d019c`、Task `task_4da5a74eb045`、Dispatch `ctx_67a479e3f178`。从干净的 `2aebaac5dd6105eae9b7b732c87fda9a559ad932` 执行，后台原 origin 可读、独立分支 dry-run 可推；交付 `codex/group-reply-05-purchase`，完整提交 SHA 见 Worker 回执。唯一 PR #13 的分支未修改，本条不代表已合入或由 Sol 签收。
- 通用首查、CSV／群货源、LocalSampleRules／FreshPurchaseRunner 和 Excel 各自消费同一计划。有货／无货各四组合，原消息与原作者保持独立于正文；配置按场景及精确路由继承，角色、CSRF、审计、双版本与本群备用值保留。配置全关或缺可信字段无需外发，后台查货和事项保留。协议兼容原 `mention_author` 指纹，新配置逐段提交；已存快照与 unknown 不重放，inspect 不续发。合成 Excel 测试经真实装配及 SCRM 执行器的禁网协议替身验证，并回读 state／事项详情与 SKU／版本／哈希。两条多商品引用旧断言仅按 Sol 授权替换为原求购引用与提交前真实入站复核。
- 指定 Python 3.12.13／Node 24.22.3：派单三组完整 `pytest -q … --tb=short -ra` 分别 184 passed（配置／UI／首查）、269 passed（协议／echo／巡检）、317 passed（两个 `.scratch` 测试根），均 0 failed／skipped／cancelled。追加群货源和热保存 unknown 专项 9 passed；最后的无改动预览兼容校对后再跑配置/API/UI 与 Excel 相关用例 14 passed。两项 `node --check` 和 `git diff --check` 通过。先前中间运行发现旧全局文案读取接缝、Excel 兼容商品证据、旧 UI 标题三个差异，已修正后复跑；没有放宽 echo 期限或修改既有 echo 测试。
- 所有业务验证只使用合成数据、临时 CSV／XLSX／SQLite 和禁网的发件替身；未读真实货盘或聊天，未启动、部署、重启、接管在用实例，未真群发送或补发历史。收件可见、受管环境和 14 全场景验收仍待另行授权。
- 补充回归：`pytest -q tests/test_group_message_supplies.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py --tb=short -ra`，147 passed，0 failed／skipped／cancelled。
- 2026-12-09 最小返工：laptop32 `ZZ-20260807WMKK/admin`，Run `run_2e917e7d019c`、Task `task_6ddb74c34d63`、Dispatch `ctx_e533287e9795`。从干净的 `be27a65fa514997fb02493e89ab96d92a800a545` 恢复 S01／S02 对运营文字中未经核实的数字、链接和可售承诺的保护，覆盖保存、预览和实际冻结计划；错误通过连接桥及 UI 读回，旧非法有效配置仅阻止外发，不改变查货结果。恢复原已核验群货源协议用例末尾的 `forbidden.assert_not_called()`，未调整协议、期限或 echo 测试。
- 返工定向回归：`pytest -q tests/test_workbench_wecom_group_replies.py tests/test_workbench_reply_configuration.py .scratch/local-excel-mock-data/test_excel_connection.py tests/test_wecom_test_purchase_quote.py -k 'rejects_operator_stock_claims or allows_verified_evidence or structured_purchase_validation_error or linked_post_enters_supply' --tb=short -ra`，9 passed／190 deselected，0 failed／skipped／cancelled，定向与完整组不累计。全程仅用合成事件、临时文件和禁网替身；没更新总分支或 PR、没部署、没重启、没真群外发或补发。
- 最终代码按原派单使用绝对路径 Python 3.12.13（测试进程前置 Node 24.22.3）完整复跑三组 `python -m pytest -q … --tb=short -ra`：配置／UI／首查 191 passed，协议／echo／巡检 269 passed，`.scratch/workbench-main-switch .scratch/local-excel-mock-data` 318 passed；三组均 0 failed／skipped／cancelled。`node --check middle_platform/web/workbench/admin.js`、`node --check middle_platform/web/workbench/app.js` 与 `git diff --check` 均通过。返工提交保留 `be27a65fa514997fb02493e89ab96d92a800a545` 为直接父提交，离线全绿不代表真实收件或 Sol 签收。
