# 16 普通跟进与无回应暂停：完整接力准备合同

主控准备，尚未授锁、建树或指定开工 SHA。沿用 Run `run_9a35a14b3d78`、唯一集成分支和总 PR #10；01/02/04/08/12所需代码先独立验收、集成、push精确读回。正式11029回执/权限及08覆盖外缺继续传递，不增加13/15组合能力业务前置。

读取根AGENTS、GLOSSARY、tracker、父spec、issues/16、CI决定、前置最终验收，以及主控忽略 `runtime/16-local-preparation.md`。按最终08重核managed需求分流，不能凭旧笔记认定已经可跟进或把群规则独占的求购重复交给普通跟进。

## 已确定的方法

复用01正常full followups/dispatch、connected现有策略/控制、02/04起点/暂停/人工条件、07严格查询和08本群证据。保留已有聚合间隔、北京时间窗口/日额度、无回应上限、真实目标/多事项聚合、quota reservation及pending_notification；不新建定时器/队列/通知规则。

每次派发核最新人工条件/剩余量、当前货盘及认领/订单、当前route/epoch和上级控制。自动窗口只限制自动动作，收件/查货/人工处理继续独立。达到阈值须显示实际 `paused/pause_reason=no_response`、计数/限制/版本，并直接提供现有有权限的resume，按已有语义重置计数；不要求先手工pause。恢复不补发旧排队/静默动作。

e172独立只读核实两个业务断点，均在本票原锁内：已有automation_after且非human_paused的自动no_response需求会命中decide的resume幂等早退，后续恢复分支也只给人工暂停推进起点；本票应最小允许真实no_response直接恢复，并按原控制合同持久新起点、清原因和重置计数。页面两个仅看human_paused的恢复判定同步修正，用正常达到阈值→直接恢复→再次达到阈值→再次恢复证明，不能只造暂停状态或只加按钮。自动dispatch及公开人工inspect_action的definitely_not_sent分支均漏原quota释放；两处须在原动作严格核对并settle成功后沿现有pending_notification原键及held→released一次释放，unknown/submitted不得释放。开工按实际18/06接力SHA再核行号与行为。

当前SCRM `/v1/channel/send` 的企微分支仅接固定群规文字，不能拿它伪装已支持普通跟进。复用12文字请求构造、双端持久占位、锁顺序、有限回执及只读核对，在现有运输模块增加具名automatic_group_followup用途/机器路径和标准装配；仅接原有合法普通群文字跟进，人工公告端点保持原严格合同。

正常公开阳性来自当前route未开启purchase_lookup时由正常回调生成的普通需求；_refresh/_dispatch已有群规独占来源保护保持，不篡改group_rule_source/group_rule_routes凑成功。标准server得到实际adapters后再具名包裹其messenger，仅拦截完整managed route、conversation_id=group_id且followup严格为true的普通跟进；其它send/inspect委托原依赖。来源需覆盖聚合中每个entry对应真实需求批次及原始accepted事件，不能只取首项payload.batch_id。最小wire命名、来源绑定字段及数量上限仍待Sol开工前冻结；准备依据为runtime/16-wire-sol-preflight.md及16-wire-independent-preflight.md，不提前授实施锁。

自动用途两端独立enable、机器key和完整route/业务来源授权，默认关闭；不能调用人工submit、伪造operator或复用人工凭据来绕自动窗口/暂停。正常跟进的稳定action key、原商户/事项、完整四维route、正文及来源事件绑定后持久保留；SCRM再核其当前binding/client、获准群和已接受来源。其它已有message/私聊/非managed语义由原路径处理，不为了凑11029改目标或降级需要原生能力的动作。

最外部普通文字请求沿已核实11029请求形状，正式受理verifier仍默认None；不能借HTTP200、通用code=0或本地action key证明已提交。execute前独立持久unknown占位，同键重投先核原目标/正文/来源，不重新选目标。超时/中断/unknown/submitted后仅核原动作；明确未执行才沿既有受控证明释放一次额度，不能换键或恢复重发。

读取、保存、启停及刷新动作GET不发送/核对。页面按真实用途区分普通跟进、首查/到货及人工公告，显示实际参数/版本、自动暂停原因、配额和有限回执。submitted只表示受理，不表示独立收件人可见；缺能力准确阻塞，不吞其它独立模块。

## 完整产品锁预准

```text
middle_platform/business.py
middle_platform/workbench_runtime.py
middle_platform/workbench_group_send.py
middle_platform/config.py
middle_platform/server.py
middle_platform/runtime_readiness.py
middle_platform/web/workbench/app.js
middle_platform/web/workbench/admin.js
integrations/scrm106/scrm_manual_group_send.py
integrations/scrm106/wecom_customer_service_demo.py
```

运输文件共享实现但不共享授权，保留12人工入口；默认不改contracts、API/remote/bridge、08产品和旧SCRM通用executor。若现有send/inspect组合确需具名薄文件或公共接缝不足，先交主控具体公开反例/最小范围，不创建通用provider加载器或顺带重做所有发送。

新增 `tests/test_workbench_connectivity_followup.py`、`tests/test_workbench_followup_ui.py`；精确相邻可改 `tests/test_trade_followup_clock.py`、`tests/test_trade_business.py`、`tests/test_workbench_group_send.py` 和 `tests/test_scrm_manual_group_send.py` 的具体受影响运输接缝。最后一项为f31现场核对的12实际11029/持久占位/恢复测试文件，替换准备稿中不存在的manual_group_notice测试路径，不扩大产品锁。其它旧测试先只读跑，兼容失败先申请最小扩锁。说明限 `docs/integrations.md`、`integrations/scrm106/README.md` 和本票 `evidence/16-followup-auto-pause.md`。

## 公开验收与交付

先红后绿：正常connected策略保存自定义间隔/窗口/日额度/无回应上限及范围→合成持久SCRM原文/outbox→标准full合法普通跟进→受控时钟→具名双端自动文字边界→合成provider一次实际11029→页面真实no_response暂停→正常resume→新合法触发。不能预造计数/已完成动作、构造后换service或用人工公告假装自动成功。

配对核窗口前/内/末端、北京时间跨日、不同群独立/同商户聚合、条件/剩余量/库存/认领/订单/上级控制变化、达到阈值直接恢复、额度明确未执行只释放一次、submitted/unknown/中断与重启防重、恢复旧任务不复活。首查/到货/普通跟进来源和key独立，不能重复同通知；保留12自动静默期间人工公告仍可用阳性。

只跑本票专项及必要followup/01/02/04/08/12接缝，不重跑无关全仓。同最终产品实际Orca浏览器用 `ORCA_CONNECTIVITY_FOLLOWUP_BROWSER=1` 和核实的 `ORCA_BROWSER_WORKTREE`，正常参数/动作/自动暂停与恢复；随机回环/临时库、密码stdin、finally关自建页和服务、不focus、不碰受管端口。

只票分支commit/push，提交带 `[skip ci]`；CI不查询/触发/重跑/等待、不计通过。交完整基线/产品/交付SHA、精确远端读回、范围、首次红绿及真实测试分列。正式11029受理、自动用途机器权限/route及08完整覆盖缺项则真实功能未就绪，不能借人工授权或组合票状态掩盖。25独立收件效果另验。不合main、不部署、不启真实规则、不读真库/凭据、不调真实模型/平台/通知/群。主控独立验收、串行集成、必要接缝/push读回后解锁。
