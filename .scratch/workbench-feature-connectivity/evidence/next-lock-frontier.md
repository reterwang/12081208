# 23验收后的下一票整锁判断

日期：2026-12-04。只读分析基于48adb626…及23产品集成92095162…（23未改以下工作台文件）。01仍持有dispatch/01全部文件，含outbound单文件扩锁；23已settled且验收集成，不继续写入。

业务frontier为02/03/04/05/07/12/20/22。04/05/07按批准位置属于当前忙碌的laptop32；asus16的02/03/12/20/22没有一票能避开01整锁完成，不为维持并发拆前后端或运输半票。

| 票 | 必需闭环与01冲突 |
| --- | --- |
| 02 | app.js全局暂停入口当前固定paused=true，恢复需app/admin；workbench_api/remote/bridge/runtime及business/outbound均持锁。不能仅测已有HTTP恢复替代正常全局入口 |
| 03 | 全局/分群模板的继承、来源/版本、预览与实际统一需admin/API/remote/bridge/runtime；只改未锁sample_inventory硬编码或渲染器不构成整票 |
| 12 | 公告UI/权限/API/remote/bridge及server注入均持锁；group_send当前严格OfflineGroupChannel且bridge未接运输，仅补SCRM文字运输不构成整票 |
| 20 | 每群巡检启停及规则读回需admin/app/API/remote/bridge/business/config；现有全局部署布尔值和名册/次数页不能冒充每群持久启停。业务前置仍None，不新增07 |
| 22 | 正式运行通知循环与状态/回执读回需app/bridge/server/config/main_backend，均持锁；仅新增飞书后台适配器不能关闭整票 |

这是调度锁等待，不是业务或外部Blocked by。01验收、串行集成、复验、push后释放时，Sol先在实际最终SHA重审02所需全票UI/API/bridge/执行/测试清单，再一次性授锁并在asus16继续；不能在旧基线提前开工。02优先，其后每次重算全图。

02重点：bridge.control和runtime恢复目前可能即时run/刷新due任务，必须通过捕获实际适配器动作验证暂停叠加、恢复不补历史/过期/recovery/未知/已提交动作；区分合法新触发重新判定，避免全局破坏已有控制语义。浏览器须同版connected验证四层控制、权限/CSRF/版本冲突和重启读回。精确允许文件和命令在01最终版本审核后才正式派发，不在此预授权。

## 01完成后按实际产品741356a重审

01已于20:08前完成独立验收、串行集成、相邻复验及push读回，集成SHA`1f8d9d0a22f6d799051d645954b4d6351c1de90f`；全部01锁释放。02完整范围/命令现在正式写在`../dispatch/02-pause-resume.md`。

- 02只需app/admin、workbench API/remote/bridge/runtime、business、既有native outbound及专用test purchase quote接缝和对应测试。无需默认占run_business/runtime_readiness/server/config或样本启动脚本。
- 01的`runtime_send_after`是进程起点，不等于pause/resume起点；02必须按适用作用域持久复核未来触发，不靠改变全局进程起点来做分群恢复。native按业务触发区分purchase/arrival/source/trigger，不能误拒绝新到货引用旧求购。
- 受限样本引用直接走专用端点，`wecom_test_purchase_quote._block()`为LocalSampleQuotes共用接缝，一并纳入02全锁，避免样本路径穿透控制。
- laptop32的04/05整票必须修改business及正常UI；07现有`business._snapshot()`未传精确group，持久snapshot丢提供方覆盖/时效信息，app将零结果直接视作empty。仅做recognizer或adapter不能交付整票，三者均与02锁相交，因此串行等待。没有为了表面并发拆票，也没有伪造业务依赖。
