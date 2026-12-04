# 01 完整运行入口：隔离交付证据

- 执行机 `laptop32` (`125b28b5-44c1-402d-a8b1-90fc79ae363a`)，运行身份 `zz-20260807wmkk\admin`，Run `run_9a35a14b3d78`，Task `task_65d1f932e136`，Dispatch `ctx_0887d0f6282d`。实际 Worker 读到既有 Magpie provider 和正式私库分支，不改登录、模型或凭据。
- 干净固定基线 `582912bc620f471688fa1adbfbab32ab2487c848` 已验证为祖先；已合入 23 验收集成 `9209516203de019dd4c0819e92e19aafcb017c58`。发布产品树 `b9954958f084b1673505dd024aa50a5acac0cdb5`，分支 `refs/heads/connectivity-01-runtime`。随后提交只含补充回归和证据，不改产品文件；由 Sol 独立验收、集成。

## 可观察行为

- `python -m middle_platform.run_business` 与正常 `python -m middle_platform.workbench --mode connected` 组成独立正式入口。后端同一 `TradeService.run` 接受经认证的 `/internal/run`，无 Autoloop 时才启动本地轮询。既有 Autoloop 和通知线程读回各自执行记录。`legacy`、验收收件、样本求购和历史运行保留入口没有继承完整轮询。
- `tests/test_workbench_connectivity_runtime.py` 在 connected HTTP 保存群白名单及业务策略，使用现有 SCRM 11041 回调与正式 inbox 探针路径保存一条新求购原文，转交同一持久账本。原文重复回调只保留一件，配置的 4 秒静默实际决定到期；轮询启用期间并发调用两次现有 worker 接口，仍为一个事项和一次合成消息提交。合成会员维护输入以现有稳定键只执行一次 `sync_membership`；另一条 SCRM 输入生成站内待办，合成 Feishu 端点回传消息 ID，页面读回 `submitted`，不等于送达。重启后策略、白名单、首查等待、群窗口及全局暂停均从原账本读回，不重复提交。另测首查异常不阻断到货检查或独立消息，错误文本不进入运行状态。
- 原生发送在原持久占位和提交事务内复核实际业务触发。首查取求购；同日到货取到货触发，原购买证据仍由现有门禁检查；巡检取整改触发消息；新卖家取当前触发原帖。引用目标不是触发。合成重启用例中，旧求购即使以后才完成首查也不提交；重启后新求购能以同条 `@` 和引用提交既有核实卖家原帖；重复与再重启不增加提交。recovery、未知/缺失/歧义和中断占位均不提交。没有更改事件、时间、来源或回执契约。
- 合入 23 后，从同一正式 SCRM bridge 实例在 full mode 模拟断连：排队后恢复交接、迟到回调均保留原来源时间并标记 recovery；白名单生效前原消息只保留去重凭据，不进页面或识别。恢复后的合成澄清动作持久取消为 `wecom_recovery_no_send`；待办保留但外部通知取消；消息、Feishu、SCRM 提交次数不增长。另核对只读环境值为 1 时 formal handoff 探针不启用，unset 才用正式 inbox 配置执行上述用例，没有把只读路径接到 full mode。
- 浏览器：在独立临时目录分别启动合入 23 前和之后的产品，最终页面读回 `b9954958f084b1673505dd024aa50a5acac0cdb5`，后端 `127.0.0.1:26741`、前台 `127.0.0.1:26742`，未注入真实服务或正式凭据。按 Orca 浏览器引用在后台打开 `/#settings`、用临时本机管理员登录；快照显示「完整业务入口 · 合成」、完整版本、北京时间、前端资产与后端发布快照匹配、本地轮询和通知线程近期心跳，以及平台、识别、名册、原生通道、飞书等缺项和未独立验收说明。后端源码指纹 `04297a211dff627593e1741cfb84e6f232d31f755f7e427c5611ac5a1394ef00`。关闭测试页与两个本票进程；未占用受管端口。

## 运行命令与结果

以下 `python` 均使用 `%LOCALAPPDATA%/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe`。测试进程先清理 SCRM、WeCom、Trade、Middle Platform、Autoloop、Q13 及工作台环境覆盖；使用临时账本、真实服务禁止的替身或本机回环。

- 首次新增公开状态红测：缺 `runtime_mode`，1 失败；实现同一用例后 1 通过。初轮联合回归 279 通过、1 失败（旧模式没有修改历史的策略默认值不再跟随部署值），修复旧模式兼容后对应单测和 5 条新增行为测试共 6 通过。
- `python -m pytest -q tests/test_workbench_connectivity_runtime.py tests/test_workbench_runtime.py tests/test_workbench_connected_api.py tests/test_workbench_bridge.py tests/test_middle_platform_api.py tests/test_wecom_acceptance_workbench.py`：修复后 172 通过，无失败或跳过。
- `python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_trade_business.py tests/test_workbench_end_to_end.py .scratch/workbench-main-switch/test_main_backend.py .scratch/workbench-main-switch/test_local_reply_backend.py`：109 通过、1 失败（并行运行时既有回环端到端 3 秒超时）；该失败用例单独复跑 1 通过。两项专项入口全通过。
- `python -m pytest -q tests/test_workbench_connectivity_runtime.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py tests/test_trade_notifications.py`：合入 23 前的原生引用、同日到货、新卖家及通知补充回归 101 通过，无失败或跳过。
- `python -m pytest -q tests/test_workbench_connectivity_runtime.py tests/test_wecom_workbench_ingress.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_scrm_trade_inbox.py`：合入 23 后首轮复验 34 通过、1 跳过（23 的按需浏览器用例，不以本票工作台浏览器代替）；无取消。
- 扩展上述 01 合成测试覆盖真实生产谓词的 full mode 恢复、迟到及时间边界：初轮新增断言失败于合成澄清文本未命中已有安全问句规则；改为合规询问后 `python -m pytest -q tests/test_workbench_connectivity_runtime.py` 5 通过，无失败、跳过或取消。
- `node --check middle_platform/web/workbench/admin.js` 和 `git diff --check` 通过。

## 缺项与边界

本票接线不代替后续功能逻辑或正式适配器：04/05/06 的完整意图/卖货/媒体，07–11 的平台身份、权限、原帖、订单和买家证据，12–15/18/19/21 的正式普通消息、原生引用或同条组合通道，16 的普通跟进暂停恢复复核，17 的人工建议证据，19 的卖家入群/发货覆盖，20/21 的巡检计数和整改通道，22 的通知交付验收，24 的同版整体验收。已合入 23 的正式 inbox / recovery 隔离产品交付，不等于真实群验收。未核实原生能力、平台协议、飞书目的地与授权时对应模块不宣称正式可用；没有任何真实模型、真实 SCRM、真实消息、平台写入或正式通知调用。25 未获授权，不执行受管更新或收件人可见性核对。

## 代码差异

相对已同步集成 tip，本票文件：

```text
.scratch/trade-group-automation/wecom_acceptance_workbench.py
.scratch/workbench-feature-connectivity/evidence/01-runtime-readiness.md
.scratch/workbench-main-switch/local_reply_backend.py
.scratch/workbench-main-switch/main_backend.py
README.md
middle_platform/business.py
middle_platform/config.py
middle_platform/run_business.py
middle_platform/runtime_readiness.py
middle_platform/server.py
middle_platform/web/workbench/admin.js
middle_platform/wecom_group_outbound.py
middle_platform/workbench_api.py
middle_platform/workbench_bridge.py
tests/test_workbench_connectivity_runtime.py
```
