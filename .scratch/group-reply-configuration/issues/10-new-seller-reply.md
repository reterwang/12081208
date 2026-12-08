# 10：新卖家曝光消费配置并可选艾特卖家

Status: ready-for-agent
Execution status: not-started
Type: task
Blocked by: 03（共享配置与发送接缝验收通过）
建议承担：候选 laptop32 原任务释放后的独立场景执行者，派工前重查；配置及装配接入错峰。
规模／难度：中／中。

**What to build:** 满足既有扶持条件的新卖家发布新商品帖后，S08 按独立配置曝光，默认只引用本次新帖；运营人员可开启独立艾特段，目标为卖家本人。配置、资格、实际消费者、两段证据和工作台读回贯通。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 通用渲染与四组合可用，预先取得配置 UI／轮询装配写锁；复用入群与首帖完整历史、首单证据、首帖日期窗口、推荐资格和一次机会，不重新设计规则。
- 默认第 4–14 天从首帖日期起算，不改成入群日起算；已配置参数保留。

## 允许范围及停止条件

允许 S08 独立配置及原 mention=False 的消费扩展、实际装配、回执和 UI。不得默认开启新卖家触达或额外取得名单／首单数据权限；既有证据缺失仍待核。

## Acceptance criteria

- [ ] S08 可独立配置两段正文、开关、来源并预览；启用后的默认组合为只引用、艾特关闭，备用艾特正文保留。
- [ ] 引用本次可推荐新商品帖；若开启艾特，原生目标由该帖确定为卖家本人，名称变量不能改变身份。
- [ ] 既有历史完整性、首单证据、首帖日起窗口、时窗与一次机会保持，已成交或证据不足不误曝光。
- [ ] 四组合符合公共合同；关闭群消息不删除资格判断／台账，不借配置修改补发旧扶持机会。
- [ ] 实际消费者装配通过现有两步能力和协议替身，配置不是只在预览生效；不再把离线 provider 当真实通道。
- [ ] 逐段结果与未发原因可读，未知不重试，刷新／并发／重启不重复占用或提交同一次机会。
- [ ] P-SELLER、P-CONFIG、P-SEND、受影响 P-ADAPTER 及 UI 回归通过。

## 交付与验收边界

覆盖 S08，T01–T04、T07、T11、T13、T14、T17。交付准确 SHA 和扶持资格／消息组合证据；真实验收前再核首帖与首单事实，本工单不靠造真实历史或改库制造资格。

## Comments

- 2026-12-08：拆分已批准，正式发布；未启动。机器占用仍为上一轮快照，后续按实际预检和已验收 PR 准确 head 接棒。
- 2026-12-09：asus16（`ZZ-20241028SWYS`，`zz-20241028swys\administrator`）在 Run `run_e9a05746c0a5`、Task `task_40c53ced0d51`、Dispatch `ctx_96a483c7a3ad` 上核对了干净基线 `ff68ba4d3e05fe1e922dbe31b9df85ef25c16df2`、双父和 tree `49a39c51daa4e221cb7555a2e012c6444d21b501`。原 origin 后台无交互读取及独立分支 dry-run push 成功；固定 Python 3.12.13、Node 24.22.3、`pip check` 和 `requirements-dev.txt` 无网只读预检通过。最初缺 Git 作者／提交者身份，先停报；Sol 只授权该次提交进程使用既有的透明机器 Worker 元数据，无持久 Git 配置写入。
- 本单只实现 S08：同次入站冻结；授权规则和 state 读回；原生逐段及实际 `create_app → FreshPurchaseRunner → WeComNewSeller → SCRM` 离线闭环。最初 Local 四组合测试先后暴露合成测试会话过期、模型替身错误提供空价格、证据替身漏 `original_status`；负例初轮发现替身把覆盖变旧与出货事实注入得比最后复核迟。修正替身及测试后重跑，未放宽识别、覆盖、成员、工作窗、机器授权或旧 echo 的安全断言。默认无真实历史／首单读方、Local 和 SCRM 专用开关默认关闭，真实收件、已读、部署或上线未验。

最终源码修改后，运行以下完整验收（`python`、`node` 为已核对的固定版本），三组分别 **274、214、687 passed**，各组均是 **0 failed、0 skipped、0 cancelled**，两次 Node 语法检查和 `git diff --check` 都通过。不把前期定向检查计入总计。

```text
python -m pytest -q tests/test_workbench_wecom_new_seller.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_group_product_evidence.py tests/test_workbench_group_product_posts.py tests/test_trade_business.py tests/test_group_posting_compliance.py --tb=short -ra
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_configured_patrol_outbound.py tests/test_workbench_posting_counts_ui.py tests/test_workbench_remote.py --tb=short -ra
python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_purchase_quote_mention.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_scrm_local_test_quote.py .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

- 2026-12-09 返工：asus16（`ZZ-20241028SWYS`、`zz-20241028swys\administrator`）沿用实际 Worker Run `run_e9a05746c0a5`，新 Task `task_bfb57e396ad6`／Dispatch `ctx_cae86261f52e`，与 Sol 协调 Run `run_d892ced028a8` 分开。预检工作树干净，准确 HEAD `85fe25872b707a8e03b5a78026aa4703fae9ebd7`、唯一父 `ff68ba4d3e05fe1e922dbe31b9df85ef25c16df2`、tree `7bf30cbcfbc0fb46963d094e68cb3b49214fc6a2`；原 origin 非交互独立分支读取和 dry-run push、提交进程透明身份、固定 Python 3.12.13／Node 24.22.3、`pip check` 均核对。
- 最终复核读到拒绝事实时，旧 `qualified=True` 被字典合并错误继承，发送虽已拦截，工作台却仍报告通过。本机先在未修生产代码上运行当次新增断言，结果 7 passed／14 failed（其中 13 例继承旧 True，另 1 例尚未核过为 null），21.48 秒。资格事实现在显式默认 False，历史缺快照及受支持的证据异常也明确 False；完整业务资格通过而仅配置全关或无效仍为 True。27 项修后定向检查通过（31.39 秒）；测试通过 native 和实际 Local runner 证实先完成资格、占位，再在末次复核引入拒绝事实，保持零发送及如实状态／授权规则读回。
- 最终源码修改后，以固定 Python／Node 顺序重新运行上方代码块中三条完整 `python -m pytest` 命令、两条 `node --check` 及 `git diff --check`；三组结果分别为 **277 passed**（222.73 秒）、**214 passed**（31.31 秒）、**689 passed**（575.71 秒），均 0 failed／0 skipped／0 cancelled，两项语法检查和 diff 检查通过；返工提交另核对 `git diff HEAD^ HEAD --check`。不累计原交付或定向回归；真实历史／首单读方默认仍无，Local／SCRM 专用能力默认关闭，真实收件、已读和上线未验，待 Sol 独立签收。
