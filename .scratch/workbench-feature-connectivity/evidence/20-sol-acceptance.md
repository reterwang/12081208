# 20 逐群巡检与计数：主控独立验收

Updated: 2026-12-05 22:32 Asia/Shanghai

当前状态：首候选`bf905c6035006445a509b1c16feab66015f207e2`已固定，parent精确f47；19文件blob与作者冻结清单逐项一致，提交后clean。主控专项含actual headless Chrome 175P；公开同集合重新确认反例1F/1P及规格轴末次外读2F已确认，均返原owner最小修正。同集合修正已有作者15P，但尚未固定最终产品SHA，不计最终独立接受。未接受、集成或释放完整票锁。代码集成仍20票，整票关闭仍7票。本文不将作者自测、派单或准备计为主控独立验收。

## 固定基线与边界

- 产品基线：`f47d613194c1f310b5b351a757f897fa120c75e2`，16最终24f已独立验收并串行集成；本机20建树时HEAD/clean已核。
- 独立树：`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-20`；分支`codex/connectivity-local-20`；完整owner `/root/followup_prepare`，只在授权范围内分配不重叠文件。
- 本票实际范围及验收合同见`dispatch/20-patrol-counts.md`。不用Orca，不读取真实源、凭据或在用库，不调用真实模型、平台、通知或群；06强阻塞冻结，21能力未交付时提醒准确拒绝启用且不改变已保存状态。
- CI经用户豁免，不查询、触发、重跑或等待，不计通过。仅开发分支交付，唯一总PR #10；main合并、受管更新和25真实验收不在本票内。

## 作者首红与实施中结果

以下为作者来信报告，主控尚未在固定产品上独立复验；保留为实施历史，不计最终通过数。

- 首个真实红例：`tests/test_workbench_connectivity_patrol.py::test_connected_reconfirmation_completes_before_classifier_and_prevents_late_finding`，标准工厂`create_app(..., trade_adapters=...)`及真实回环connected前台，classifier被事件闩暂停时，员工重确认PUT不能在0.8秒内返回；1 failed / 2.62秒。失败不是404或夹具缺项。
- 后续将公开并发扩为`test_connected_revocation_completes_before_classifier_and_prevents_late_finding[disable/reconfirm/whitelist_off]`。作者报告三种PUT及GET读回均能在classifier放行前完成；同时有正常`/api/workbench/state`请求占住原API/Remote完整HTTP锁；放行后零posting_record、issue和reminder。此处仅记录首轮专项的三项阳性，不代表最终整票通过。
- 同轮专项另有name投影、21缺项原因被通用503折叠、重启夹具按哈希顺序选错route三项失败，作者报告已修，待最终固定版独立核实。UI首红为3 passed / 3 failed，仍在实施；持久SCRM回调/outbox、计数、正常页面误报和actual headless Chrome尚待最终收据。

## 首固定候选的独立结果

- `bf905c6`主控以作者同组必要命令、`CONNECTIVITY_PATROL_BROWSER=1`及独立basetemp执行：**175 passed / 46.02秒，0失败/错误/跳过**。报告为协调忽略`runtime/connectivity-acceptance/20-sol-bf905c6.{xml,log}`；完整actual headless闭环在该次运行内真正执行，截图/trace在票树`runtime/patrol-sol-bf905c6/test_persistent_scrm_callback_0/`，主控已看最终误报截图。此结果只对应首候选，不代表未提交修正版或最终全量。
- 主控另以正常connected GET名册→原epoch/原员工集合明确PUT→GET配对测试确认缺口：同集合PUT返回200，version仍1且未更新确认时间；修改集合阳性增版。结果**1 failed / 1 passed，1.83秒**，报告`runtime/connectivity-acceptance/20-reconfirmation-bf905c6.xml`，独立探针`runtime/20-root-bf905c6-probe/test_reconfirmation.py`。违反dispatch第3项“相同员工集合也可重新确认增版”；不能以175P覆盖。原owner已获`posting_roster.py`及本票专项最小返修范围，legacy同值行为保持。
- 规格轴在固定base→bf905c6独立审查确认另外两个P2，探针为`runtime/20-spec-bf905c6/test_final_reads.py`，原始日志`probe-results.txt`，**2 failed / 3.51秒**。末次目录读取闩住时，正常connected关闭PUT须等目录放行才返回200/version2；末次名册读取撤去可信route时，公开控制已无该route，仍新增1条`publication_link_missing`违规和1条issue。报告`runtime/20-spec-bf905c6-review.md`。两项均属可修产品问题，不归为正式外缺或06跳过项。
- 标准轴固定审查19文件：文档标准硬违反0项；判断性smell两项，分别为名册跨读白名单/巡检跨读名册内部结构的Feature Envy，及`identity`与`role`重复确认判据的Duplicated Code。均非阻断，不为本票引入额外重构；报告`runtime/20-standards-bf905c6-review.md`。

## 原owner最小返修

- 同集合修正作者已冻结三文件，HEAD仍bf：managed明确确认每次经CAS写新版本/确认时间/audit，legacy同值no-op保持。作者窄回归**15 passed / 6.84秒**；新测试首次因GET含routes而PUT响应不含routes的夹具整对象比较失败，修正比较形状后通过，产品版本/时间断言首次已过。尚未commit/push、未覆盖首候选证据。
- 末次外读修正仅授原`posting_compliance.py`、`posting_roster.py`、本票专项及证据，保持business/store/whitelist只读。managed巡检检查路径以现名册`routes()`在写事务外读可信目录，再核精确route及纯本地来源；不通过`trade.wecom_source_current/group_work_current`把目录外读包进写事务。先完成最终identity/名册外读，再完成最后目录核对，最终短事务仅核`_source_local`、`_gate_current`、`identity_current`及落盘。legacy及原发送语义保持；21单独接力。
- 必须补公开connected目录阻塞期间disable+GET先返回且零迟到，及末次名册读撤route不新增违规/issue；保留合法阳性、同集合和三种classifier并发回归。取得冻结变化blob后由主控固定新SHA，原反例独立复验及两轴增量后再验收。

## 待独立验收

取得修正版冻结路径/blob并固定新产品SHA后，完成两轴增量、原反例配对及必要专项/实际headless复核。重点核正常connected的三层锁接缝、短写事务外的可信读取和末次本地代次核对、白名单epoch与员工重新确认、两群独立默认关闭、计数/误报、旧队列和重启不复活，以及具名名册与显式CLI装配。

最终结果须按候选SHA分列，历史失败不覆盖；作者大矩阵不代替主控独立结果。正式名册/商品链接判据、21独立整改用途及真实效果仍另列，不把缺项或合成成功写成正式已开启。
