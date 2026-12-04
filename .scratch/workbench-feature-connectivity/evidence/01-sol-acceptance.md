# 01：Sol独立验收

日期：2026-12-04，Asia/Shanghai。当前阶段：独立开发验收、串行集成、相邻复验及push读回均通过，整票锁释放。不是25受管部署或真实业务验收。

## 固定版本与范围

- Run `run_9a35a14b3d78`；原Task `task_65d1f932e136` / Dispatch `ctx_0887d0f6282d`，laptop32。
- Sol从正式远端读回并fetch `refs/heads/connectivity-01-runtime@741356a378009c89cc7f3fc7f65ddcb1a5fd67c5`；首派基线`582912bc620f471688fa1adbfbab32ab2487c848`和23已验收产品集成`9209516203de019dd4c0819e92e19aafcb017c58`均为祖先。
- 相对23的完整15文件差异均在01整票锁及19:09单文件扩锁内；未写SCRM、交接事件结构、来源标识、recovery标记或原时间语义。`git diff --check`通过。
- Worker浏览器产品版`b9954958f084b1673505dd024aa50a5acac0cdb5`到交付741356a仅变更本票证据和增强测试，产品文件无差异。Sol全部行为验证使用交付741356a的`git archive`隔离快照，而非Worker变动中的检出或原脏目录。

## 独立命令与结果

解释器为本机独立Python3.12.13：`runtime/connectivity-acceptance/venv/Scripts/python.exe`。pytest的cwd为`runtime/connectivity-acceptance/01-741356a`。测试进程清除真实SCRM/WeCom/Trade/Middle Platform/Autoloop/Q13/工作台环境覆盖，独立SCRM目录、DB、空env和临时数据；fixture禁止真实网络，未启动默认服务或接触受管端口。

| 检查 | 结果 |
| --- | --- |
| `python -m pytest -q tests/test_workbench_connectivity_runtime.py tests/test_trade_notifications.py` | 20 passed，0 failed/skipped/cancelled |
| `python -m pytest -q tests/test_workbench_runtime.py tests/test_workbench_connected_api.py tests/test_workbench_bridge.py tests/test_middle_platform_api.py tests/test_wecom_acceptance_workbench.py tests/test_wecom_workbench_ingress.py tests/test_trade_business.py tests/test_workbench_end_to_end.py .scratch/workbench-main-switch/test_main_backend.py .scratch/workbench-main-switch/test_local_reply_backend.py` | 277 passed，0 failed/skipped/cancelled |
| `node --check middle_platform/web/workbench/admin.js`及固定完整差异`git diff --check` | 通过 |

共297个不同pytest用例通过，未把Worker自测或后续复验重复累加。原始XML仅留Git忽略的本机验收目录，不提交机器私有输出。

新增完整链路验证通过正常connected HTTP保存白名单、等待、窗口和暂停；现有SCRM回调保存原文和outbox、正式bridge持久入站、同一full runner生成求购与维护、合成消息和Feishu受理结果读回。重复/并发、重启、迟到与recovery保持原时间、去重及零恢复外发；新求购允许引用已核实的旧卖家原帖。旧模式及本机历史hold/样本专项相邻回归通过。

## Standards与Spec

标准/安全实现轴核对完整固定diff，无确认新增阻断：可选原生提交门禁在原事务内执行，默认旧模式保持；模块异常隔离，错误状态不泄露异常正文；线程存活、执行时间、版本/源码/资产指纹来自实际观察，声明与独立验收分开。

规格轴最初提出通知取消扫描与下一次排队间可能越过恢复禁发。Sol与第二轴追到正式`store.action_guard → workbench_bridge.action_allowed → _runtime_notification_allowed`在`store.claim`事务内的复核；原发现撤销。Sol在自己的741356a快照重跑确定性插入反例：取消扫描后、第二次`_queue_open`中才创建待办，保留正式bridge绑定。recovery及重启前来源各零合成notifier调用、attempts=0；合法新来源阳性对照一次submitted、attempts=1。无须修改产品或扩大notifications写锁。

两轴最终均0阻断。Sol结合完整diff与独立行为证据作接纳决定，不以静态审查或worker_done单独关闭。

## 同版工作台浏览器

- Sol从同一741356a快照创建仅本机回环的合成backend及正常connected前台，随机未占用端口11491/11492，临时凭据和数据在忽略的`runtime/connectivity-acceptance/01-browser/`内。发送、巡检和飞书开关关闭，不注入真实服务。
- Orca浏览器正常登录`/#settings`，读回“完整业务入口 · 合成”、完整741356a版本、北京时间、源码指纹`04297a211dff627593e1741cfb84e6f232d31f755f7e427c5611ac5a1394ef00`、前后端资产匹配。
- 页面真实区分本地轮询和通知线程的近期心跳、内部执行入口尚未观察、已载入但待核验的合成适配器，以及群货盘、原帖、名册、原生通道和飞书缺项。刷新后完成时间从19:57:41推进到19:58:24，不以配置布尔值冒充心跳。页面明确实际通道尚未独立验收、账本受理不等于送达。
- 首次3个浏览器动作因PowerShell未引用`@eN`参数在CLI参数解析阶段被拒，未执行页面动作；引用参数后同页正常完成。不是产品测试失败，不隐瞒工具调用纠正。已关闭本票tab；合成服务进程已exit=0，两个自建监听均关闭。

## CI与边界

- 交付741356a的push CI `47328092316`已completed/success；Ubuntu/Windows × workbench/core四任务全部success（jobs `145024361404`、`145024361620`、`145024361799`、`145024362002`）。未取日志计数，不虚报CI用例数；显式Orca浏览器由本机另验。
- 23集成92095162的CI `47326836235`也已完成，四任务均success，原in_progress跟踪项闭环。
- 21:27再次按精确集成SHA `1f8d9d0a22f6d799051d645954b4d6351c1de90f`核实push CI `47330795416`为completed/success；Ubuntu/Windows × workbench/core四任务均success（jobs `145033602374`、`145033602715`、`145033602717`、`145033602759`）。原集成CI in_progress跟踪项闭环，未冒用交付版结果或虚报CI测试计数。
- 01交付完整运行入口与准确状态，不代替04–22的业务逻辑、正式平台/原生通道/图片/飞书契约。新增能力不开启，不声称真实提供方已就绪；未调用真实业务、未合main、未更新受管工作台/SCRM，25继续待授权。

## 集成门禁

Sol串行merge741356a得到`1f8d9d0a22f6d799051d645954b4d6351c1de90f`，无冲突。核对middle_platform/integrations/tests、main-switch、trade-group专项及README与固定验收快照产品树一致。集成树运行`python -m pytest -q tests/test_workbench_connectivity_runtime.py tests/test_wecom_workbench_ingress.py tests/test_scrm_trade_inbox.py -k 'connected_full_runtime or persists_outage or revalidates or separates_partial'`，5 passed、29 deselected、0 failed/skipped/cancelled；diff检查通过。正式开发分支push并精确读回1f8d9d0a…后释放01全票锁。接力02使用该精确已验收产品SHA，唯一总PR继续为#10，不另开PR。新集成SHA的CI另行跟踪，不能冒用交付版结果。
