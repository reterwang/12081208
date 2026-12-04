# 23：Sol独立验收

日期：2026-12-04，Asia/Shanghai。阶段：开发整票已验收集成，复验和push已读回。授权仅开发/隔离验证，不是25真实链路验收。

## 固定版本、范围和来源

- Run `run_9a35a14b3d78`；原Task `task_6967578bb7ad` / Dispatch `ctx_48dfd84a3a07`。
- Sol用正式远端`ls-remote`和fetch读回`refs/heads/connectivity-23-scrm`为`ad58e82a26ca8ac7237d01841a2d1cf920ce07db`；认可基线`7b966275e951391075f541aed812a1f01e550a13`为祖先。未按Worker自报SHA直接关闭。
- 交付完整八文件差异均在23授锁范围内；无01/shared setup/主控账本改动。`git diff --check`通过。
- Worker同版产品`b5575fa52f110e137c3ee698a4ad8de2ba268877`到交付SHA仅增加证据文件；`git diff --exit-code`核对integrations/tests/middle_platform为空。后续本机测试用完整交付SHA的git archive快照，而非脏目录或变动中的Worker检出。
- 本机独立Python3.12.13 venv及固定源码快照位于Git忽略的`runtime/connectivity-acceptance/`；临时SCRM目录/DB/空env及pytest临时目录完全独立，fixture拦截真实网络/模型/发送，不启动默认服务，不接触受管端口和数据。测试使用自建回环临时监听，关闭自身tab和监听。

## 独立命令和结果

所有python替换为`runtime/connectivity-acceptance/venv/Scripts/python.exe`，cwd为交付SHA快照。测试报告XML仅留本机忽略目录，不提交含临时机器细节的原始输出。

| 检查 | 实际结果 |
| --- | --- |
| `python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_scrm_trade_inbox.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_scrm_local_test_quote.py`，显式`SCRM_ORCA_BROWSER_TEST=1` | 首轮99 passed、1 failed、0 skipped；失败仅因Sol误设`ORCA_ENVIRONMENT=local`触发Orca远端浏览器selector校验，发生在创建tab前，未执行提交 |
| 清除上述测试进程的`ORCA_ENVIRONMENT`/`ORCA_PAIRING_CODE`，同SHA重跑`python -m pytest -q tests/test_workbench_connectivity_scrm_recovery.py`，仍显式启用浏览器 | 1 passed，0 failed/skipped/cancelled；未修改测试或产品。实际SCRM登录、图片/原生引用读回、跨群持久草稿、partial/unknown、人工核对不重发、恢复持久入站与零自动外发断言全部通过 |
| `python -m pytest -q integrations/scrm106/test_trade_inbox_legacy.py integrations/scrm106/test_wecom_customer_service_ui.py integrations/scrm106/test_scrm_message_media.py` | 68 passed，0 failed/skipped/cancelled |
| `node --check integrations/scrm106/trade_inbox_assets/inbox.js`、固定差异`git diff --check` | 通过 |

独立覆盖168个不同用例，当前无未闭环失败；保留早期1次测试调用路由失败，不将重跑掩盖为“全程从无失败”。Worker自测30+70+68与本机独立结果一致但不累加为更多测试数。

## Standards

并行只读标准/安全实现审查固定`7b966275…ad58e82a`，无确认新增bug或规则违反。IndexedDB提交前持久待核，保存失败不请求；作用域改变关闭当前群；逐项发送重验登录、租约、绑定及目标；未知停止后续项；迟到来源只增加recovery判据，不改稳定标识。未提出为抽象而抽象的smell修复。

## Spec

独立规格轴无阻断：正常SCRM认证页面而非工作台替代聊天页；合成回调→原文及outbox→bridge→正常持久入站→connected状态读回真实贯穿；草稿和不明状态隔离持久，恢复不补人工消息或旧运营任务。未把替身提交声称真实送达。

两轴结论：Standards 0阻断，Spec 0阻断；Sol复核并结合独立测试作接纳决定，不把静态审查代替行为验证。

## 适用CI和真实依赖边界

- Sol通过GitHub连接器读回交付SHA的push工作流`47324683891`：4个任务均completed/success，分别Ubuntu workbench/core和Windows workbench/core；job IDs为`145012689351`、`145012689656`、`145012689801`、`145012689773`。未请求测试日志计数，不猜测通过/跳过总数；CI默认显式浏览器跳过，独立浏览器另验。
- 本机只读核对`weiling-api`的API.docx提取目录：11029为conversation_id/content文字，11030为conversation_id/file图片；当前正式SCRM handler使用上述既有字段和bound_only客户端，不新造协议。资料来自本地既有API文档，不等于已验证当前生产提供方版本。
- 已验证的是正式SCRM代码/HTTP/UI在隔离依赖下的人工提交与恢复；未验证当前生产通道、原生生产媒体、独立收件人可见性或受管部署/回退。提交与送达分开，启用仍需正式依赖和授权，25保持needs-info。

## 集成门禁

Sol以`9209516203de019dd4c0819e92e19aafcb017c58`串行merge交付，无冲突；核对integrations/tests/middle_platform及main-switch与独立验证的ad58e82a…无差异。集成树运行`python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_scrm_trade_inbox.py -k 'persists_outage or revalidates or separates_partial'`，4 passed、25 deselected、0 failed/skipped/cancelled；JS及diff检查通过。仅推获准开发分支，`ls-remote`精确读回92095162…；至此释放23整票锁。

首个产品集成后已建立唯一draft总PR #10，未合main。新集成SHA的push CI `47326836235`当前in_progress，与交付SHA CI分开跟踪；最终24还须同版全回归与全分支代码审查，不能以本票168通过代替整个程序完成。
