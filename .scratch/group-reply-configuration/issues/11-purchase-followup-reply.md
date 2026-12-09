# 11：群求购后续跟进引用原求购并艾特求购者

Status: ready-for-agent
Execution status: not-started
Type: task
Blocked by: 03（共享配置与发送接缝验收通过）
建议承担：候选 asus16 货源变化执行线，实际派工前重查，与 09／12 同一执行者错峰。
规模／难度：中／高。

**What to build:** S09 对已推荐货源发生降价或增库存、原求购仍有效的群求购，按独立配置引用原求购并艾特求购者。将目前被通用刷新／发送排除的群规则求购正确适配到既有跟进资格、时窗和额度，实际消费者及读回贯通。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 共同配置／渲染／计划接口可用，群跟进／额度／运行装配写锁无冲突；复用变化 token、聚合时窗、每日额度、无回应暂停和额度回收，token 包含新 stock 不代表放宽到任意新增匹配。
- 09 不是硬依赖；两者共同启用的验收等待 12，避免把排除路径当去重实现。

## 允许范围及停止条件

允许 S09 配置、群规则求购的刷新／计划／发送适配、引用原求购及成员核验、既有额度接续、实际装配和 UI。不能简单删除所有群排除条件，不新增“还要不要”的定时追问，不创建第二套额度或改发私聊。

## Acceptance criteria

- [ ] 从 S09 保存两段正文、四组合及作用范围后，预览和实际跟进消费同一生效配置。
- [ ] 仅已推荐货源降价／增库存且需求有效时进入本期跟进；仅出现 token、价格上涨、已取消／结束／暂停或无可信变化不误发。
- [ ] 既有聚合、工作窗口、每日上限、无回应暂停及额度回收保持；消息关闭／校验失败的占额行为有准确既有规则和回归，不新增额度账本。
- [ ] 引用原求购，艾特原求购者，来源和目标可核实；全关不停止当前条件和后台事项更新。
- [ ] 群规则求购通过明确业务适配进入该路径，不让旧普通文本与新两段路径重复发送；不跨群或私发兜底。
- [ ] 实际消费者装配、协议替身、台账及工作台逐段读回通过；未知不重试，旧已预留动作／历史变化不重放。
- [ ] P-FOLLOWUP、P-CONFIG、P-SEND、受影响 P-ADAPTER 和群跟进增量行为回归通过。

## 交付与验收边界

覆盖 S09，T01–T04、T07、T11、T13、T14、T17。只证明 S09 单场景完整路径；与到货重叠后的统一裁决由 12 验收，不为了让 T10 有样本而扩大 S09 资格。

## Comments

- 2026-12-08：拆分已批准，正式发布；本单 `not-started`，本轮不派 04+。最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取。

### 2026-12-09：laptop32 Worker 开发与离线回归

- 执行身份 `ZZ-20260807WMKK\admin`，environment `125b28b5-44c1-402d-a8b1-90fc79ae363a`，repoId `50442dbd-a55f-4999-978b-ed3bb769c1a2`；Worker Run `run_2e917e7d019c`，协调 Run `run_d892ced028a8`，Task `task_f13643d16c82`，Dispatch `ctx_c0e73a16920d`。固定基线 `4f3427b1d21c8edf301d045599049ef520e4496a` / tree `a5cefa5bd1c50e9d91a207c6f2f03855db6458d7`；仅交付 `codex/group-reply-11-followup`，未开 PR、未合并。
- 固定 Python 3.12.13、Node 24.22.3；`pip check` 和 `requirements-dev.txt` 已安装项核对通过。最终三组分别为 **624 / 493 / 445 passed**，每组均为 **0 failed / 0 skipped / 0 cancelled**。附加 API 与临时文件发布补丁用例 25 passed、0 failed / skipped / cancelled。`node --check middle_platform/web/workbench/admin.js`、`node --check middle_platform/web/workbench/app.js`、`git diff --check` 通过。
- 早前非最终运行保留在本机临时日志：首组曾有 16 failed（15 个合成 Excel 回调用例未进入预期执行段、1 个固定导入锚点失败）；下一轮为 623 passed / 1 failed（同一导入锚点），最终只在已受发布补丁跟踪的执行器函数内引入新守卫，保留原锚点和旧断言。非最终轮与定向用例不累计入三组结果。
- Native 验证同源 catalog 降价；Excel 验证同 SKU 在原报量内增库存，使用认证事件、真实工厂/识别器/消费者与临时 SQLite 及禁网协议替身。Excel 无可信动态降价合同，JSON links 或证据缺失时不发。并发、中断和代际变化的所有交叉排列未各自新增纵向用例，不把单机合成回归当作跨平台 CI 或 Sol 独立验收。
- `purchase_followup` 两段及 Local/Native/SCRM 能力独立默认关闭。未使用真实货盘、群或在用数据库，未上线；技术提交不证明真实收件或已读。09/11 仲裁留 12，人工补艾特留 13，07 事实缺口未关闭。

最终执行命令（未筛选根）：

```sh
python -m pytest -q .scratch/workbench-main-switch .scratch/local-excel-mock-data tests/test_group_message_supplies.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_group_product_posts.py tests/test_workbench_group_product_evidence.py tests/test_wecom_whitelist_enforcement.py tests/test_workbench_posting_roster.py tests/test_workbench_group_whitelist_ui.py --durations=10 --tb=short -ra
python -m pytest -q tests/test_workbench_wecom_purchase_followup.py tests/test_trade_business.py tests/test_trade_followup_clock.py tests/test_trade_demand_continuation.py tests/test_trade_demand_source_fidelity.py tests/test_trade_target_ownership.py tests/test_trade_group_priority.py tests/test_trade_reply_routing.py tests/test_purchase_model_options.py tests/test_workbench_runtime.py tests/test_workbench_controls.py tests/test_workbench_shared_controls.py tests/test_workbench_connected_api.py tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_wecom_new_seller.py --durations=10 --tb=short -ra
python -m pytest -q tests/test_scrm_local_test_quote.py tests/test_scrm_quote_echo_sequence.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_trade_inbox.py tests/test_wecom_purchase_quote_mention.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_patrol_native_contract.py tests/test_configured_patrol_outbound.py integrations/scrm106/test_scrm_outbound_echo.py integrations/scrm106/test_scrm_binding_router.py integrations/scrm106/test_scrm_test_support.py --durations=10 --tb=short -ra
python -m pytest -q tests/test_middle_platform_api.py .scratch/workbench-main-switch/test_patch_scrm_release.py::test_real_workspace_source_can_be_patched_in_temporary_files_only --tb=short -ra
```

### 2026-12-09：laptop32 返工，同原帖两次引用独立归属

- 原工作树与 Worker Run `run_2e917e7d019c`，身份 `ZZ-20260807WMKK\admin`，协调 Run `run_d892ced028a8`，本次 Task `task_781500c197c8` / Dispatch `ctx_ff5b751d8e0e`。本地与原 origin 独立分支的返工基线均为 `ab31376f5ef670298de909928956146ba7133d58`，其直接父 `4f3427b1d21c8edf301d045599049ef520e4496a`、tree `8fca80de410056529fc7ee78350633f9c81d3084`；工具链仍为 Python 3.12.13、Node 24.22.3。
- 原对象定向 **1 passed / 2 failed**：异文对照通过；同文间隔两秒、同文同秒均在 B 的 quote 阶段被阻断（Sol 窄复现错误码 `wecom_test_followup_outbound_unattributed`）。早期夹具一度使用不构成同步成功的替身响应，修正后才记录原对象红灯；后续定向也暴露负例早于入账及 Local 入站端点拒绝出站，最终夹具保留两项原保护。原始日志仅留本机临时目录；最终 10 项定向通过，不累计入全量。
- 在既有 SCRM 动作证据内记录实际 11068 请求前的尝试 token 和原生消息游标；同文后续动作仅在所有先前同源引用已有同步提交和各自唯一精确回调时打开边界。未到调用边界的占位不会重写此前归属；同秒依赖持久顺序，不用时间戳打破平局。跨 purpose、歧义、未知和中断仍不自动续发，缺真实边界的旧证据不升级；严格 inspect 只读，不凭 echo 晋升 S09 回执。
- Excel 真实装配与认证逐段 guard 使用合成 Excel 的同 SKU 库存 1→2→3，SCRM 真实回调分别落 SQLite，Local 严格 inspect 后仍各得原生 ID。两次独立动作各耗一额、推进基线；随后人工原生出站阻断第三次 SCRM 原生命令，Local 对未核实结果按原规则保留待处理，不推进基线。Local `/api/events` 仍限入站；本次验证 SCRM 回调落库与严格读回，不声称自动转发出站到 Local 入站端点。Excel 动态降价合同、真实收件/已读/上线、剩余工单与新跨平台 CI 均未验，默认关闭不变。
- 最后一次源码修改后完整重跑：上节前三条完整命令依次 **625 / 493 / 454 passed**（首组含原发布补丁检查），第四组 `python -m pytest -q tests/test_middle_platform_api.py --tb=short -ra` **24 passed**；各组均 **0 failed / 0 skipped / 0 cancelled**。双 `node --check`（`admin.js`、`app.js`）及 `git diff --check` 通过。仅交付原独立分支，未开 PR、未合并。
