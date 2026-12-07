# 验证记录

日期：2026-12-07。基线：`ecaabd2dd9bb18712d1f2544b09989631227795d`，独立 detached 工作树。Terra 执行 SCRM 修改；Sol 审查并修正原生元数据判断、实现工作台核对与展示、执行独立验收。

所有测试使用临时 SQLite、合成回调及受控传输，不启动真实服务，不加载在用凭据。命令均使用父仓库 `.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider`。

| 验收范围 | 结果 |
| --- | --- |
| `tests/test_scrm_quote_reconciliation.py`，最终版本完整重跑 | 92 passed |
| `tests/test_wecom_test_purchase_quote.py tests/test_scrm_local_test_quote.py tests/test_wecom_workbench_ingress.py .scratch/workbench-main-switch/test_local_reply_backend.py` | 147 passed |
| `tests/test_workbench_quote_reconciliation.py`，最后参数化补充后 | 25 passed |
| 追加的工作台并发核对用例 | 1 passed |
| `tests/test_workbench_wecom_group_rules.py`，含 Node 页面渲染检查，与初版工作台核对用例同跑 | 20 passed（该次合计 42 passed） |

合计 285 个不同用例通过。先前中间版本的重复运行不重复计数。最终 SCRM 用例覆盖同步 unknown/submitted、原生包装、原始响应保留、来源和路由反例、原生引用目标、完整正文、歧义、时间、重复、并发、重启，以及实际 HTTP inspect 到工作台读回。

Sol 另以 `mode=ro` 和 `PRAGMA query_only=ON` 读取原问题已持久化的求购/回传，仅调用最终代码的纯核对 helper：成功关联；原动作仍为 unknown/none，行前后相同；发消息函数替身禁止执行。真实标识、原文、凭据及原始 verification 文件未复制到工作树或提交。

`git diff --check` 通过。主工作区及其已有和并发产生的改动未纳入修复。本次仅源码与本地提交，未部署、重启服务、推送远端或补发消息。在用页面不会因本地提交自动更新；引用加 @ 配置及发送接入不属于本提交。
