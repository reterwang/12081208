# 03 Sol独立验收

日期：2026-12-04，Asia/Shanghai。Sol为本程序唯一协调/集成写入者，Run `run_9a35a14b3d78`；CI本轮经用户明确豁免，不触发、重跑或等待Actions，不计CI通过。25、main合并、部署及真实业务未授权。

## 首交付版本与范围

- 原Worker Task `task_5e52001a0c72` / Dispatch `ctx_21fa2e95e77a`，通过`msg_960216120040`回报succeeded。Worker自报516 pytest passed、0 failed、1独立SCRM按需浏览器skipped、0 cancelled，两个Node语法/diff通过及同版connected浏览器；这些不自动等于Sol验收。
- Sol实际`git ls-remote origin refs/heads/feat-03-effective-copy`精确读回`232fad0c6fbc3071bdee25d5723c1f803ff738ce`并fetch，固定基线`ed4289e54f690e996c2328b3fb641882c957e5fd`祖先成立，diff --check通过。交付提交消息含`[skip ci]`。
- 累计10文件均在03已授完整锁内：6产品、3验证及Worker证据。产品为`wecom_inventory_reply.py`、`wecom_group_rules.py`、`workbench_runtime.py`、`web/workbench/admin.js`、`web/workbench/app.js`及`sample_inventory.py`；验证为03新增专项、bridge既有测试及本地样本实际提交测试。没有改SCRM、运输适配器、事件/动作键或主控正式票。
- 主控tip `a04f027b1f58c84b90c43b7da697e5f9369a71ae`相对固定基线仅协调文档，按派单合同无需无限追赶纯文档；未将它冒充Worker产品祖先。当前未集成232fad0，03全部锁仍保留。

## Sol隔离验证

- 由精确Git对象archive至忽略目录`runtime/connectivity-acceptance/03-232fad0`，不checkout/覆盖任何Worker或原脏目录。Python为本机独立开发venv的3.12.13，环境清除SCRM/WeCom/Trade/Middle Platform/Autoloop/Q13/工作台及NODE_OPTIONS覆盖。
- `pytest -q -rs tests/test_workbench_connectivity_reply_text.py .scratch/workbench-main-switch/test_local_reply_backend.py --junitxml=../03-232fad0-specific.xml`：43 passed，0 failed/skipped/cancelled，18.03秒。包含正常配置→新触发→隔离实际正文、继承/覆盖、决策后改配置拒旧动作且保key。
- 本机Node `v24.15.0`，两份修改JS的`node --check`均通过。其余原派单17个测试文件独立矩阵473 passed、0 failed、1 skipped、0 cancelled，440.15秒，报告`runtime/connectivity-acceptance/03-232fad0-neighbor.xml`。合计43＋473＝516个不同用例通过，1个独立SCRM浏览器按需跳过（`test_workbench_connectivity_scrm_recovery.py:15`），没有把工作台页替代该跳过。
- 相邻矩阵实际包含inventory_reply、workbench reply/rules/bridge/connected API/remote、sample_inventory/main_backend/local_admin_ui、test_purchase_quote、group_replies/arrival_push/new_seller、02暂停/01运行时/23恢复及end_to_end；未重复累加之前已跑的03专项和local_reply_backend。矩阵通过不覆盖所有配置变化后的跨消费者组合，不能抵消下述动态P2反例。
- 规格/行为轴及实现/安全轴分别只读审固定diff和必要上下文，均动态确证下述同一P2，其余未发现新增阻断。确证产品问题已交原Worker返工；未减少精确SHA、独立代码审查、必要测试、同版浏览器或集成复验门禁。
- Sol尚未对本候选版启动浏览器或集成服务，不沿用Worker浏览器结果冒充独立验证；若审查确认缺陷，优先修复最终版再独立浏览器验收。正式平台、真实通道/收件人及SCRM独立浏览器分别记录，不由本票connected页面替代。

## 首交付不接纳：P2跨消费者回归

- 实现轴动态确证新增缺陷位于`wecom_group_rules.py:642–645`：首查文案版本检查进入公共`_review_before_send()`，被`WeComGroupArrivals._verified()`用来核实旧empty事实，导致无关配置变化阻断合法新到货。
- 固定ed4289e与232fad0禁网/临时库六例对照：无配置变化，两版均首查已submitted、新到货transition=1且native离线call=1；仅改new_seller_text或followup_hours 12→13，empty_text保持，旧版仍1/1，新版变`unknown/first_reply_text_changed`、transition=0/call=0、arrival_push缺失。不是将已提交旧首查重放，也不是要求03承接18运输。
- Sol不接纳、不集成、不解锁；原03完整锁仅增加`middle_platform/wecom_group_replies.py`，限首查文案freshness在自身原准备事务内复核，不得污染独立新到货/建议的资格门禁。原动作键/未知不重试/01–02未来起点、样本完整预览校核及有效文案版本不减。返工文件`dispatch/03-rework-first-reply-freshness.md`。
- 标准规格轴的六个独立故障探针已通过：matched/empty继承全局后决定到提交间改配置拒旧正文、override不受无关全局变化影响、旧全局两字段迁移/版本、旧长正文及等旧默认覆盖、迁移后旧写409、库存/成员失效unknown；这些不覆盖上述新到货反例，不能以已绿矩阵抵消确证回归。
- 规格轴另独立对照新到货：无配置变化1 transition/1隔离提交，仅改分群new_seller或empty继承时仅改全局matched，都在empty正文/模式不变时变unknown且0/0，旧首查action保持。两轴证据相互印证；不是正常403/CSRF或unknown输入被误当缺陷。
- 一次`orca orchestration send --environment local --to dispatch:ctx_21fa2e95e77a --type handoff --body-file dispatch/03-rework-first-reply-freshness.md`成功，Orca `delivery=reopened`、`followUpOf=ctx_21fa2e95e77a`，当前返工Task `task_e106bc71f832` / Dispatch `ctx_984395a55594`、state=ready、agent=codex，仍原houndshark工作树。无重复Run、替代Worker、模型切换或旧提交重写；后续只接受本返工最终回执，旧232fad0迟到消息不自动集成。
