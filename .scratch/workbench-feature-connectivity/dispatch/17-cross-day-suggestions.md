# 17 跨日建议与人工跟进：完整接力准备合同

当前结果：返修产品8ac5845、最终交付740ded24已独立验收，串行集成4433b2064b623dc308418aec8fc080d3a881bc92后5项接缝通过并push精确读回，完整代码锁释放。正式前置外缺保留，见 `../evidence/17-sol-acceptance.md`；下文为原开工与返工合同历史。

主控已授本票完整写锁。沿用 Run `run_9a35a14b3d78`、唯一集成分支及总 PR #10；04/08所需代码已独立验收集成，完整接力基线 `d9bf61143202bdcf365aaaae39c37e1800a2fa7b` 已push精确远端读回（产品8f17ca65）。主控已创建并核对干净票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-17`、分支`codex/connectivity-local-17`，owner `/root/implement_17`。本机续办，无新远程Task/Dispatch；正式平台/订单外缺继续传递。准备笔记 `runtime/17-19-local-preparation.md` 的静态风险不算已复现失败。开工再核HEAD与干净状态。

## 方法与最小范围

复用现有 WeComGroupArrivals、原帖转折、规则设置、建议公开 API 及 connected 页面，不新建调度器、库存、证据库或发送入口。保留首次可信 empty→matched、本群新原帖归因和最新有效求购原消息起算的期限，默认12小时；保存不重置已保存值，不改变求购完成量。

GET/展开/刷新只消费已持久的触发快照及08最新核实投影，不调用商品/订单/catalog证据reader，不写建议、证据、动作或相关业务审计。既有可信白名单目录刷新及安全撤权的独立wecom_group_whitelist_changed审计继续保持，不为本票重构或弱化授权维护；它不表示原帖已复核。不以读取页面时间假装源观测时间，不发明 TTL，也不将旧触发匹配称为当前仍有货。清晰显示触发时事实、最近一次核实的候选/来源/观测、覆盖缺项和失效原因；从未核实或最新读取失败为待核。若需重新核实，沿用08具名单原帖受控 POST 与 recheck_revision；只给出服务器原帖的链接或在本页调用同一已授权入口，不新造自由商品查询或改 GET 为读取源。

记录人工跟进前仍通过已有权威再核，核对当前求购条件/剩余量、期限、路由/epoch与认领/订单/可推荐事实；途中变化应拒绝并读回原因。已跟进的操作者和时间保持历史，不能因后续失效消失。人工建议本身不依赖消息通道、自动发送总开关或自动工作窗口。运行状态应在现有到货观测下区分人工建议与同日自动到货的依赖，不新建执行阶段或伪造心跳。

公开红例已确认follow读取期间的条件/暂停/到期竞态。最小事务方法为短事务读取/授权快照→事务外权威证据及路由核实并独立持久→最终短事务纯读重核row/version、条件/剩余量/期限、route/epoch/暂停及08本地证据版本后CAS登记。最终段不再调用外部reader、_lookup/before_send/public/revision或whitelist._current；失败不得回滚读取期间已经生效的人工决定/负向证据。保留实际并发写者接缝，不改通用store或业务事务。

固定候选b3a0e04的独立审查又以公开双连接writer实证：即使follow外层已出事务，原rules.before_send内部仍把成员权威读取包在BEGIN IMMEDIATE中，商品reader对照通过而member reader连续3秒阻塞人工纠正。主控据此窄扩rules锁，允许提取既有复核判断体并增加仅供人工follow的具名事务外复核入口；自动before_send及原_review_before_send的事务/双守卫保留，创建/捕获不顺带重构。成员、回复及商品权威读取均须在无外层业务写事务时完成，实际决定/08投影各自持久后，再走既有最终本地版本CAS。不改通用store，不放宽真实并发断言；永久覆盖product/member/reply reader。此为已复现产品返工，不把b3候选82项、主控25项或浏览器通过当成修复版验收。

期限显示使用当前有效配置和已有持久期限上限的较早值；不能保存更长值就延长既有建议、重新启用补历史建议或改变求购生命周期。公开反例明确为创建2h→缩到1h→再配2h，既有建议仍1h且到期不复活。主控批准在既有rules.save实际缩短followup_hours时，同一短存储事务调用arrivals具名薄方法，按精确route把未followed的已有建议expires_at收紧到已存上限与原求购时间+新小时的较早值；不扫描审计、不外部读源、不改求购/activation/动作。延长只作用后续新建议，相同值零副作用，已followed保处理历史。若实际08投影不足以只读表达候选状态，先将具体公开反例和最小必要字段交主控决定，不读取未验收树或为抢锁拆票。

## 完整产品锁预准

```text
middle_platform/wecom_group_arrivals.py
middle_platform/wecom_group_rules.py
middle_platform/runtime_readiness.py
middle_platform/web/workbench/group-arrivals.js
middle_platform/web/workbench/admin.js
```

允许新增 `tests/test_workbench_connectivity_cross_day_suggestions.py`、`tests/test_workbench_cross_day_suggestions_ui.py`，精确相邻修改仅 `tests/test_workbench_wecom_group_arrivals.py`。现有库存变化后follow拒绝、权限、到期、跨午夜、重复和恢复阳性保留。其它测试先只读运行，具体兼容失败交主控；不批量放宽 fixture。

说明仅 `docs/wecom-group-arrivals.md` 与本票 `evidence/17-cross-day-suggestions.md`，不占用并行09的 `docs/integrations.md`。rules仅窄扩上述save期限持久收紧和已实证的人工follow事务外复核接缝，不改14等待/回复/运输；business、API/remote/bridge/runtime/app、08产品及18推送文件默认只读。具体现有公开接缝不足时先最小扩锁。主控已重核新增rules与并行09所有文件含说明/测试不重叠，仍为完整票并行。

## 验证和交付

按已获准公共边界逐项红绿：connected保存自定义期限/启用→合成持久SCRM求购→标准full完整empty→北京时间跨日合规新原帖经05/08首次促成matched→正常建议读回→人工记录→重启。全链零群发送、零平台写，求购进度不变；发送禁用、无native通道和自动窗口外仍可产生建议。

覆盖准确期限/午夜、最新人工条件及剩余量、普通库存变动不触发、unknown不归因、已认领/订单/下架后的显式复核与正常GET只读、撤群和暂停、follow竞态、已跟进/过期/失效各自历史。先专项及必要旧arrival、03有效文案/02恢复接缝，不机械重跑已验收票全矩阵。最终同产品实际Orca浏览器使用独立 `ORCA_CONNECTIVITY_CROSS_DAY_BROWSER=1` 和主控核实的 `ORCA_BROWSER_WORKTREE`；随机回环、临时库、密码stdin，finally关自建页和服务，不focus、不碰受管端口。

仅独立票树/分支commit和push，交完整基线/产品/交付SHA、精确远端读回、实际范围、首次红例/修正及真实passed/failed/skipped。产品变化才按影响追加验证。CI豁免，不查询/触发/重跑/等待，提交带 `[skip ci]`。不合main、不部署、不启真实规则、不读正式库/凭据、不调真实模型/平台/飞书/群。主控独立验收、串行集成、必要接缝/push读回后解锁。
