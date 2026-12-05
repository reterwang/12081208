# 18 同日到货一次推送：作者交付证据

本票沿 Run `run_9a35a14b3d78`、唯一集成分支和总 PR #10，由 `/root/implement_17` 在原18票树接续完整实施。没有新 Orca Task、Dispatch 或 PR。CI 按用户决定完全豁免，未查询、触发、重跑或等待，不计通过。

## 固定产品和范围

- 精确开工基线：`e1727eb270e24d64064ae2595229702b8f97260b`，开工时 HEAD、分支和 clean 已核对。
- 工作树：`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-18`；分支：`codex/connectivity-local-18`。
- 候选产品及永久测试：`cdbaf8ee3866d68959c2ebf85aad5723bd697793`，提交含 `[skip ci]`。
- 实际产品8文件：中台 `config.py`、`runtime_readiness.py`、`wecom_group_arrival_push.py`、`wecom_group_channel.py`、`wecom_group_outbound.py`、`web/workbench/admin.js`，SCRM `scrm_wecom_group_native.py`、`wecom_customer_service_demo.py`。
- 永久测试4文件：新增 `tests/test_workbench_connectivity_same_day_arrivals.py`、`tests/test_workbench_same_day_arrivals_ui.py`，以及精确相邻 `tests/test_scrm_wecom_group_native.py`、`tests/test_workbench_wecom_group_arrival_push.py`。
- `wecom_group_arrivals.py`、`server.py`、rules / replies / business / API / remote / bridge / app、08 / 13其它产品未改。说明范围仅 `docs/wecom-group-arrivals.md`、`docs/integrations.md` 与本记录。

## 主成功、冻结与隔离

主专项使用持久合成 SCRM 回调、accepted/outbox/messages/raw、标准 full `create_app`、正常 connected 配置和规则启用。正常完整可信 empty 后，合格新卖家原帖经原识别和08复核第一次造成 empty→matched，再由既有业务运行入口调用到货 native 机器用途；不注入预构造 service、不后换 manager/channel、不手工写 transition 或已完成行。普通消息、平台 execute、真实模型和真实网络均不参与。

到货独立 `purpose=decision.kind=same_day_arrival`、组合 `native_mention_and_quote`，中台和 SCRM 默认双端关闭。SCRM 独立四槽默认 `None`，不借14 / 15 / 19许可。严格四字段 body、六字段 action 和六字段 arrival decision；condition_version 拒 bool、reply_text_version 严格 `{group,global}`、target 沿15六字段及五字段 proof。中台原求购 P / 首次归因 A / 选中引用 Q 分别持久核，SCRM 从自身证据独立核三个角色及当前 session 和 pending 引用；Q 可以不同于 A，甚至早于 P 或为前日原帖。仅 P < A <= now 且 P / A / now 同一北京时间自然日。

采用03当前有效 matched 文案和共享 renderer，不将旧首查 gate、旧 empty 文案或整体历史 settings 版本倒灌为到货资格。首次持久计划冻结最新最多三件不同商品的完整 action、原帖、商品和顺序；逐件核当前求购、剩余量、晚到回复、期限、文案、成员、route/epoch、A / Q 当前资格。最后 lookup 后捕获唯一 `{A,Q}` 的既有本地商品投影，在最终完整目标及本票 gate / epoch 复核后只做本地比较。arrival 不使用旧 `identity.trigger=Q` 字段；P / A IDs 加 transition.match 保留各自角色，outbound 另核 A accepted/current。

静默且其余资格完整才 waiting，due 是开窗 / 到期 / 午夜的最早边界。原完整 waiting 计划开窗时先核整批 P / A / 文案 / route / epoch，再以原 action 和原键进入逐件 prepare：仅 Q 被认领拒绝 Q，A 仍有效可提交一次；A 失效整体终止。仍静默时不提前 attempt。缺本用途、恢复来源或终止动作不因后来补许可而复活。跨日仅原条件下人工建议。

原 unknown 占位和逐件有限回执保留。完整 plan 后首占位前中断保持 `plan_not_completed`，后续更晚新帖不替位；实际 provider 已持久但中台硬中断后，只按原 action key GET 核回，即使用途 / provider / target 被撤销也不重发。GET 和页面刷新只读，不外部核源、写动作、改变求购数量或延长期限。readiness 的 `same_day_arrival_contract` 只认本用途、当前 purchase_followup routes 的正式观测；native synthetic 不消除正式合同缺项。

验证使用协调树已存在的隔离 venv，清除进程业务环境，设置 `PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`，不安装依赖。测试证据仅保存在本18树 ignored `runtime/connectivity-acceptance/`。不触受管端口 `19483 / 19484 / 18082 / 18079`、真库、凭据、真实模型、平台、通知或群。

## 红绿与保留失败

以下工件分别记录当次真实结果，不把不同阶段或重复用例的通过数相加。组件产品在其最终专项之后保持相同 blob；主控另对固定候选 archive 独立验收。

| 工件 | 当次结果 | 说明 |
| --- | --- | --- |
| `18-red-01.xml` → `18-core-01.xml` | 1F / 3.02s → 1P / 4.34s | 正常 full 主链先在缺少 arrival Settings 字段处红，再完成持久 empty、新帖归因、双端组合和有限回执。 |
| `18-scrm-red-01.xml` → `18-scrm-green-01.xml` | 1F / 2.53s → 1P / 1.93s | arrival 原生机器 GET 从不支持变为独立用途可核。 |
| `18-scrm-arrival-matrix-01.xml` | 45P / 1F / 47.59s | missing reader 的 ChannelExecutionError 继承 ValueError，被统一折成403；显式原抛后保留503语义。 |
| `18-scrm-native-final-01.xml` | 120P / 121.40s | SCRM 新到货矩阵及原 quote 原用例全部通过，含 strict wire / 三来源 / 买家绑定 / 当前自然日 / 末纯DB检查 / 原GET。 |
| `18-scrm-legacy-seams-01.xml` | 7P / 20.62s | 15主成功及占位后4种撤销、19正常成功和严格机器 / 原键接缝；后续未再改SCRM产品。 |
| `18-matrix-01.xml` | 47P / 4F / 62.62s | 三个失败为多帖正常隔离batch却仅供一组识别响应；另一个是原recovery测试仍期望waiting。失败工件保留。 |
| `18-batch-script-probe-01.xml` | 4P / 22.82s | ignored只读夹具诊断，确认每intent一组lookup/finish、统一advance/run能完成1 / 2 / 3 / 5件；不计正式主专项。 |
| `18-core-matrix-02.xml` | 28P / 106.58s | 修正常批次夹具后，主链、最新去重、文案、缺许可、静默/跨日、部分回执、A / Q末目标配对通过。 |
| `18-adjacent-final-01.xml` | 48P / 1F / 47.77s | arrival_push / 03文案 / 02恢复 / 01 full 接缝；唯一失败为旧waiting跨resume已零发送但未建冻结项仍显示plan_not_completed。 |
| `18-terminal-snapshot-green-01.xml` | 3P / 2S / 2.82s | snapshot继承整批终止原因后，原02精确断言和两项Node通过；两个actual因未开显式开关跳过。 |
| `18-final-boundaries-01.xml` | 14P / 21 deselected / 54.36s | 增补完整plan首占位前中断、更晚帖不补位、provider后中断原GET、最终目标读取中条件 / 剩余量 / 晚到回复 / route / member，以及A / Q与readiness精确配对。 |
| `18-waiting-final-01.xml` | 20P / 2S / 29.24s | 最终开窗逐件分支：冻结[Q,A]仅Q认领则Q拒/A一次；另含原waiting10、recovery、02两项、waiting文案两项和Node2；两个actual显式未开。 |
| `18-ui-page-red-01.xml` → `18-ui-page-green-01.xml` | 1F → 4P | 正常到货回看逐件展示从红到绿。 |
| `18-ui-runtime-red-01.xml` → `18-ui-runtime-green-01.xml` | 1F → 7P | 独立arrival用途、依赖缺项及既有正常页面接缝。 |
| `18-ui-purchase-red-01.xml` → `18-ui-purchase-green-01.xml` | 1F → 7P | 正常到货页面原求购完整消息 / 买家展示；green另有6 deselected，2.21s。 |
| `18-ui-browser-01.xml` | 2 Node P / 2 actual F / 101.23s | 未冻结历史：单件实际submitted后浏览器夹具误读公开post.product_id；三件为上述批次响应不足。只修夹具，失败证据和清理记录保留，不计actual通过。 |
| `18-browser-cdbaf8e-01.xml` | 4P / 0F / 0S / 156.12s | 固定cdb产品，两项Node与两场实际Orca浏览器全部通过；单件静默开窗、三件部分回执、刷新及重启GET。 |

原具名 recovery 测试的断言升级已经 Sol 独立核原输入并明确批准：保留 recovery 事件，要求 capture 即时 `not_sent/wecom_recovery_no_send`，后续fresh原帖或开窗不建动作、零 channel/provider；不再允许recovery进入waiting。`capture` 只做本地恢复来源检查，未增加外部读取。

最终产品提交前 `git diff --check`、`node --check middle_platform/web/workbench/admin.js` 均通过。未执行全仓测试。

## 实际 Orca 浏览器

固定产品 `cdbaf8ee3866d68959c2ebf85aad5723bd697793`，仅最终两场：单件 inherit 静默 waiting → 同日开窗 submitted；三件 override 营业逐件 submitted / failed / unknown。显式 `ORCA_CONNECTIVITY_SAME_DAY_BROWSER=1`，已现场核对 `ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol` 登记和开测前tab为空；源码、服务、临时库均来自本18固定产品。密码 stdin，无focus，随机回环、独立数据、finally关自建页及服务。

最终运行工件为 `18-browser-cdbaf8e-01.xml` 和 `18-browser-cdbaf8e-01/`，4P / 0F / 0S / 156.12s，包含2 Node和2 actual。子目录 `waiting-1-submitted-inherit` 保存单件完整empty、静默waiting、同日09:00开窗一次submitted与重启原回执；`open-3-partial-override` 保存营业三件 submitted / failed / unknown 及重启原回执。两场各自arrival sender调用1 / 3次，原empty sender调用0 / 1次，普通发送均0，`receiver_visible=false`、`read_only_refresh=true`、`restart_get_only=true`。实际正文分别为global_default / group_override及实际适用版本。

浏览器命令各50 / 45条全部ok。两份cleanup均 `closed=true`、`server_thread_alive=false`、`cleanup_errors=[]`，现场核随机回环8030 / 2592均无监听，登记工作树tab list为空。已目视单件waiting和三件partial重启截图；原求购、可信empty、完整触发帖、逐件原生组合目标、合成合同、正文来源及版本在正常规则页可见，长行完整内容同时由真实DOM断言核对。浏览器结束后精确产品及永久测试与cdb提交无diff，未再重跑15四场或全仓。

## 交付边界

产品及本记录、两份说明分别在原18票分支提交；本记录不自报包含自身内容的提交SHA，说明提交以后续实际Git回读为准。未push或merge协调tip，等待 Sol 独立双轴、固定archive验收及精确交付tip。未合 main、未部署、未启真实规则、未读真库 / 凭据。正式组合请求、消息命名空间、提供方受理 verifier、当前权威成员 / 业务映射、08完整认领 / 订单覆盖以及25独立收件效果仍为外缺；合成成功不表示真实链路就绪。
