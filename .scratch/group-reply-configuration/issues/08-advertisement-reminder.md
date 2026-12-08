# 08：明确广告／引流单独整改，正常交流不误计违规

Status: ready-for-agent
Execution status: not-started
Type: task
Blocked by: 03（共享配置和提醒接缝验收通过）
建议承担：候选 laptop32 原任务释放后的巡检执行线，派工前重查，与 06／07 串行整合。
规模／难度：中／中。

**What to build:** 适用群规明确禁止的独立广告／引流使用 S06 独立两段配置；从旧混合非交易分类中分开议价、正常交易交流和售后求助，后者不触发本期整改、不新增违规计数。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 独立配置与发送接缝可用，取得分类／台账／配置接入写锁；复用既有结构化判断及原文证据校验，不给旧 non_trade 桶换文案就当分流完成。
- 06 若已包含在选定已验收 head 中，复用多命中结构；尚未包含时使用约定公共接缝，14 验证组合，不额外增加业务硬依赖。

## 允许范围及停止条件

允许明确广告／引流识别、正常交流排除、S06 独立配置、两段消费、后台判据和次数展示。不能把所有非商品消息定义为违规，也不新增正常聊天回复或自动售后／议价能力。

## Acceptance criteria

- [ ] 明确独立广告／引流有适用群规与原文判据，进入 S06，引用该消息、按配置艾特发言商户。
- [ ] 议价、正常交易交流、售后求助不进入本期整改，不新增有效违规计数；原有后台处理与人工入口不撤销。
- [ ] 证据不足仅待核；商品介绍或正常商品链接不被误识别为独立引流。
- [ ] 独立两段正文、四组合、全局／单群来源、预览和实际消费者一致；新增场景不自动开启。
- [ ] 计数仍按原消息身份一次，关闭消息不停止台账；配置变更和重启不补发旧记录。
- [ ] P-PATROL、P-SEND、P-CONFIG 及相关 UI 回归通过；更新旧混合 non_trade 断言，不保留正常交流误报来迁就旧测试。

## 交付与验收边界

覆盖 S06，T01、T04、T07、T08、T11、T14、T17。交付对照样本、完整读回、准确 SHA 与结果；这里只增加已确认类型，不自动恢复闲聊整改、处罚或欢迎场景。

## Comments

- 2026-12-08：拆分已批准，正式发布；未启动。机器占用仍为上一轮快照，后续按实际预检和已验收 PR 准确 head 接棒。

- 2026-12-09：Worker 在 asus16（`ZZ-20241028SWYS\Administrator`）的独立工作树实施，Run `run_e9a05746c0a5`、Task `task_230ff31847f1`、Dispatch `ctx_391d740f0610`。干净基线 `29e83dfd7067dbc7bed9b880a382c7db2544ee27`，双父与 tree 与派单一致；原 `origin` 不变，正式仓库 `reterwang/12081208` 的后台读取与独立目标分支 dry-run push 通过。无名单旧巡检按 Sol 在本 Run 的裁定提前执行同一入站已登记检查，只向业务暴露三个本单精确判定；再次确认无名单 S06 无外发资格。
- S06 普通 native 贯通 `WeComGroupOutbound` 的逐段 SQLite 账本；Local 贯通配置 API、合成原生回调、实际本地装配与 `WeComTestPostingCorrectionExecutor`、SCRM SQLite、state／详情及 Node UI，仅底层原生命令以禁网替身执行。覆盖四种配置组合、非法来源、入站冻结、缺值互斥、未知引用停止艾特和精确回传；保持提交、本机回传和收件可见的区分。启用普通发送和回复规划的首轮回归覆盖有名单／无名单、正常交流和旧桶新事件、逐意图转人工、纠正及重启、混批独立求购和独立广告不进入货源；没有 waiting 澄清或假成功审计。
- 最终验收使用固定 Python 3.12.13、Node 24.22.3，`pip check` 通过；Node PATH 只向测试进程临时前置。以下命令中的 `python`、`node` 均由固定工具绝对路径调用：

```text
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_workbench_wecom_group_replies.py tests/test_configured_patrol_outbound.py tests/test_workbench_posting_counts_ui.py tests/test_workbench_remote.py --tb=short -ra
python -m pytest -q tests/test_group_posting_compliance.py tests/test_trade_group_patrol.py tests/test_posting_publication.py tests/test_wecom_workbench_ingress.py tests/test_wecom_patrol_native_contract.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_purchase_quote_mention.py tests/test_trade_business.py --tb=short -ra
python -m pytest -q tests/test_group_message_supplies.py tests/test_workbench_group_product_evidence.py tests/test_workbench_group_product_posts.py tests/test_workbench_group_csv_inventory.py tests/test_workbench_wecom_new_seller.py .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

- 最终结果按命令顺序为 248 passed（50.79 秒）、428 passed（410.12 秒）、479 passed（258.18 秒）；三组均 0 failed、0 skipped、0 cancelled。两个 Node 语法检查和 `git diff --check` 通过。
- Worker 交付目标仅为 `codex/group-reply-08-advertisement`，完整提交 SHA 随 `worker_done` 回报；未合并、未部署、未启动受管工作台／SCRM、未触及真实数据／群／凭据或历史补发。独立验收、唯一 PR #13 的集成和准确 head CI、真实收件验证均不由本单离线结果代替。
