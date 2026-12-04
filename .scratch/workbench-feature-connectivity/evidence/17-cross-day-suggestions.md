# 17 跨日人工建议、当前证据与期限收紧

## 基线与产品冻结

- 唯一 Run：`run_9a35a14b3d78`；唯一总 PR #10。本机接力 owner `/root/implement_17`，没有新造 Orca Run、Task、Dispatch 或 PR。
- 执行树：`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-17`；票分支 `codex/connectivity-local-17`。
- 固定产品基线：`d9bf61143202bdcf365aaaae39c37e1800a2fa7b`。
- 产品与测试冻结：`b3a0e0400b1123b5a5edf4df41a9c7da55666027`，提交带 `[skip ci]`。本证据和业务说明稍后单独提交，不改变该产品对象。
- 原授锁4产品：`middle_platform/wecom_group_arrivals.py`、`middle_platform/runtime_readiness.py`、`middle_platform/web/workbench/group-arrivals.js`、`middle_platform/web/workbench/admin.js`。主控因已公开的期限复活红例，窄授第5产品 `middle_platform/wecom_group_rules.py`，仅在保存缩短时同步收紧已有未跟进建议期限。
- 测试范围：新增 `tests/test_workbench_connectivity_cross_day_suggestions.py`、`tests/test_workbench_cross_day_suggestions_ui.py`，精确相邻更新 `tests/test_workbench_wecom_group_arrivals.py`。说明仅 `docs/wecom-group-arrivals.md` 与本证据。
- 没有修改09或其它票的 business、contracts、runtime、app、推送、平台适配器、08原帖产品或 `docs/integrations.md`；程序状态由主控唯一写入。

## 贯通行为

正常 connected 策略页可保存默认12小时或自定义跟进时限，并分别从现在启用求购查货与到货跟进。持久合成SCRM求购经过标准 full，取得覆盖充分的 empty 后，本群合规新原帖在北京时间跨日首次使其 matched，形成有时限的人工建议。普通库存变化、未知变有货、重复或历史事件均不伪造该归因。最新有效求购原消息的时间是期限起点；参数不是求购生命周期。

建议读回保留原触发 match，另提供有限的 `current_candidate`、`current_purchase`、`deadline` 和 `eligibility`。页面分开显示「触发时命中原帖」与「最近一次核实」，后者消费08持久化投影的原帖、推荐、认领/发货、源观测和我方读取时间、订单/认领覆盖、复核版本及缺项原因。未读取、失败、旧观测或冲突为待核，已认领、下架等排除推荐；已处理的操作者、时间和处置期限保持历史，当前资格变化仍可见。

GET和刷新不读取商品、订单或群货盘证据源，不写建议、证据、业务动作或相关业务审计。明确保留08已有的白名单目录安全维护：目录撤权时可信目录检查可撤销周期并产生独立的 `wecom_group_whitelist_changed` 审计，未授权建议隐藏但原记录不删除。没有为17绕过或重构这一安全维护。

需要重新核实时，从建议页固定链接进入08正常本群原帖页，沿用服务器原帖的具名显式复核及版本合同，不新增自由查询API，不把GET变成读源。人工跟进先短事务检查资格，在事务外权威读取并独立保存08投影，最后短事务只比较本地版本、期限与暂停状态再CAS记录；最终写事务没有外部 reader 或08公开投影/hash/current调用。真实独立连接可在读取期间修改求购，跟进拒绝且不会回滚已经生效的修正。

参数缩短时，规则保存的同一事务收紧该路由尚未跟进的建议期限。放长不延寿或复活，重复相同值不写建议；已跟进的处置期限保持历史。旧行缺创建期限字段时沿用其既存上限，不虚构此前参数历史。

基础设置在既有 arrivals 观测下分别显示 `manual_suggestions` 和 `same_day_push` 的开关、群、依赖及缺项。人工建议不绑定自动发送开关、原生消息能力和自动工作窗口；同日自动到货保留其独立外发依赖。子功能不新造执行阶段或独立心跳。

## 公开红绿与保留失败

工件均在本票忽略目录 `runtime/connectivity-acceptance/`，没有把失败改记为通过。

| 工件 | 实际结果 | 暴露问题或修正 |
| --- | --- | --- |
| `17-red-projection.xml` | 1 failed，3.36秒 | 正常建议缺少当前原帖证据投影 |
| `17-green-projection.xml` | 1 passed，3.53秒 | 触发与当前投影分离，GET无商品/订单/群货盘读取 |
| `17-red-follow-race.xml` | 3 failed，6.59秒 | 读源中改条件、暂停或精确到期后仍记录跟进 |
| `17-green-follow-race.xml` | 3 passed、1 failed，9.00秒 | 最终守卫有效，但外层事务使人工修正随拒绝回滚；随后改为三段事务 |
| `17-red-runtime.xml` | 5 passed、1 failed，15.92秒 | 竞态含独立Thread写者通过；运行状态缺人工/自动子功能 |
| `17-red-ui-green-runtime.xml` | 1 passed、2 failed，4.38秒 | 运行状态通过；UI缺触发/最新核实区分与期限文案 |
| `17-core-adjacent.xml` | 28 passed、2 failed，31.80秒 | 精确旧断言未反映新增当前资格与08冲突投影，见下文 |
| `17-red-deadline.xml` | 36 passed、1 failed，52.43秒 | 2h→4h→1h→精确到期→2h会复活旧建议，主控批准保存时持久收紧 |
| `17-deadline-control.xml` | 9 passed，24.54秒 | 期限、重复保存、重启、跟进历史、数量/条件/来源/启用周期、撤群与目录安全审计通过 |
| `17-final-matrix-fixture-red.xml` | 81 passed、1 failed、1 deselected，120.09秒 | 新unknown测试误以为新原帖立即完成08证据复核；完整原XML保留 |
| `17-unknown-explicit-recheck.xml` | 1 passed，3.38秒 | 仅修该测试为unknown→08具名显式复核→recommendable，建议始终为空 |
| `17-final-matrix.xml` | 82 passed、1 deselected，111.12秒 | 同一产品最终专项及必要相邻矩阵无失败；实际浏览器另行执行 |

两个旧测试只精确更新公开返回断言，原输入与负向结论保留：

1. `test_cross_midnight_suggests_immediately_even_outside_work_hours`：已跟进后到期，原操作者/时间/状态不变，新增 `eligibility=expired` 是当前资格，应随正常GET读回；没有重新执行跟进或延长历史。
2. `test_follow_requires_current_evidence_and_authorized_saved_route`：同源同观测时间从可售突变下架，08正确保存 `conflicting_observation`；原跟进仍409，建议应为needs_review，随后求购完成仍inactive；没有放宽覆盖、改观测时间或去掉拒绝。

最终夹具失败的完整nodeid为 `tests/test_workbench_connectivity_cross_day_suggestions.py::test_unknown_purchase_never_claims_a_later_arrival_as_its_first_match`。原断言 `assert original["recommendation"]["state"] == "recommendable"` 得到 `unknown`。从未取得empty的求购不会因原帖事件启动arrival权威查货，因此原帖尚未复核正应unknown。最小修改是先断言unknown，再通过既有 `case.recheck(original)` 走08公开具名单帖POST、验证200和recommendable，并继续验证建议为空、重启和重放也不生成、零外发。产品未因这个失败改动，GET未增加reader，unknown未被改为阳性。

最终矩阵命令（使用主控隔离venv，运行前清理继承的 `SCRM_*`、`WECOM_*`、`TRADE_*`、`MIDDLE_PLATFORM_*`、`AUTOLOOP_*`、`Q13_*`、`WORKBENCH_*` 和 `NODE_OPTIONS`）：

```text
python -m pytest -q --tb=short tests/test_workbench_connectivity_cross_day_suggestions.py tests/test_workbench_cross_day_suggestions_ui.py tests/test_workbench_wecom_group_arrivals.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_connectivity_reply_text.py::test_new_arrival_keeps_empty_facts_after_unrelated_reply_version_changes tests/test_workbench_connectivity_pause_resume.py::test_native_arrival_after_resume_can_use_a_purchase_from_before_pause tests/test_workbench_connectivity_pause_resume.py::test_native_arrival_waiting_for_work_window_cannot_cross_resume tests/test_workbench_wecom_group_rules.py::test_admin_rules_page_smoke -k "not actual_connected_browser" --junitxml=runtime/connectivity-acceptance/17-final-matrix.xml
```

保留所有同日到货测试及03有效文案、02恢复的必要接缝，没有机械重跑已验收前置票全矩阵。`git diff --check` 和两个修改JavaScript的 `node --check` 均通过。

## 实际 Orca 浏览器证据

- `runtime/connectivity-acceptance/17-browser/browser.xml`：1 passed，66.90秒；与冻结产品相同的5个产品文件。
- gated测试：`test_actual_connected_browser_configures_follows_and_rechecks_after_restart`，仅显式设置 `ORCA_CONNECTIVITY_CROSS_DAY_BROWSER=1` 执行，不因普通pytest触发浏览器。
- 浏览器使用主控指定的 `ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`；服务使用本票临时目录和随机回环 `127.0.0.1:6764`，没有使用受管19483/19484/18082/18079。
- 实际操作：正常登录→策略页保存2小时→分别从现在启用→合成持久求购full empty→北京跨日新原帖首次matched→建议页读回与刷新→实际按钮记录人工跟进→正常08原帖页显式复核下架→服务重启→正常建议页保留处理历史并显示当前失效→基础设置查看人工与自动依赖。
- 页面断言包括触发/最新事实、当前条件/剩余量、两类时间、时限、缺项及处理历史。人工处置前后求购详情完全不变。
- `cross-day-browser-receipt.json`：reader_calls=3、catalog_calls=4、settings_hours=2、group_sends=0、platform_writes=0、closed=true。这是全场景总计；普通GET的零业务读写另有精确快照断言。
- `cross-day-browser-log.json`：0 error；finally关闭本次自建页、服务与线程；结束后核实6764没有监听。
- `pending.png`、`followed-after-restart.png` 均已保存并目视核验：前者区分原触发及最近可推荐；后者重启后仍显示已人工跟进，同时最近证据显示商品已下架、排除推荐。
- 口令仅stdin传入CLI，运行清理继承外部业务配置，没有输出或提交凭据，没有改变焦点或操作原受管工作台。

## 验收边界与交付下一步

CI依用户决定本轮明确豁免；未查询、触发、重跑或等待，没有宣称CI通过。没有合入main、部署、启用真实规则、读取正式库或凭据、调用真实模型、平台写入、飞书通知或群外发。正式商品/订单来源、平台权限、原生组合动作与真实收件效果仍是独立外部合同和后续验收，不因本票合成闭环而宣称已启用。

产品冻结已经交主控独立审查。仅在主控确认后合入其精确指定的纯协调tip `3ee4030c17908d01d9a136a02718c4f647698a74`，核对5产品仍等于冻结对象，然后推送本票分支、精确远端读回。禁止自行追latest、合入其它票产品、新建PR或更新受管实例。最终交付SHA、实际远端读回和主控验收结论由相应回执补记，不把候选冻结当作已验收。
