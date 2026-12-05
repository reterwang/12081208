# 14 首查等待、有效回复抑制与无匹配引用：完整准备合同

主控已授本票完整写锁。沿用Run `run_9a35a14b3d78`及唯一总PR #10；01/03/04/08代码及17规则共享边界已独立验收集成。固定开工 `a15bd45032a520dbbc835511bc84207c12b04478` 已push精确读回（产品4433b206）；主控已创建并核对干净票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-14`、分支 `codex/connectivity-local-14`，复用原17 owner `/root/implement_17`。开工再次核HEAD/干净状态。与10完整5产品/测试/docs/seller-intake无交锁；无新远程Task/Dispatch。正式主动引用协议缺项继续传递，不能凭本合同或替身成功关闭真实能力。

## 必读和已作方法决定

读取AGENTS、GLOSSARY、tracker、父spec、issues/14、CI决定、docs/integrations.md及最终01/03/04/08证据。只读准备在主控忽略的`runtime/14-local-preparation.md`与`runtime/channel-contract-preparation.md`；旧SHA及行号不能代替开工时源码。

另读17-sol-acceptance；保留已验收人工follow事务外reader/最终纯本地CAS、期限收紧与原自动before_send事务及白名单双守卫，不回退已闭环P2。不得在本票把自动运输或等待的改动扩入17人工建议。

2026-12-05中断收口：主控已核原outbound.attempt先独立占位、后在submit事务末保存action；外部已执行后进程中断会使后事务回滚，留下缺原动作的unknown。允许仅本票具名native分支在独立占位时，持久保存由原已接收求购、判定gate及contract导出的完整预期action，准备本身不外发。已有key先读原占位，后续同入站事务内prepare逐字段等于保存预期，仍保留原双guard、source/current及submit同锁；冲突零POST。不扩通用store/队列，不开放其它用途。重启只GET保存的原action核实，不能从新lookup/新名录重造目标或POST补发。须以具名合成SCRM外部已提交后不被Exception吞掉的中断使中台事务回滚，公开验证重启原unknown/action保留、仅GET核回及POST/效果一次，保留修前红例。

2026-12-05独立Spec返工：候选dca产品/61说明尚未验收。公开正常链反例已证实最后capabilities后、POST前切换SCRM合同会按新source/version调用sender，而中台旧合同动作仅在回执阶段降为unknown。原owner在本票锁内最小修正：具名POST携带原占位预期contract的完整source/domain/version，两端严格验证；SCRM占位前、第二次当前来源/会话核验后及sender调用前都须与预期相同，不得先执行再以回执拒绝补救。首次冲突零provider调用，已持久原动作继续只读GET核对；不因换合同重造动作/重发，旧回执仍按保存的原合同读回。永久配对覆盖source/domain/version变化、占位后变化及原合同阳性，保留本次原红证据。新产品必须另冻SHA，经独立增量复审和固定反例绿验收后才可集成；不机械重跑未受影响矩阵或CI。

正常规则参数/启停API、remote/bridge及标准full已有接线，复用而不重做。通过已有`group_rule_outbound`和明确的标准工厂装配接入一个具名SCRM原生引用边界；不新增runner、通用插件系统、独立发送队列或权限后台。源、占位、防重、控制起点和recovery继续复用已有契约。

保留现有等待语义：在正常首查运行时消费当前已保存的等待参数，不借补版本把它改为登记时冻结。waiting和最终判定读回实际使用的等待、有效配置版本及到期依据。默认5分钟只用于未保存默认值，不覆盖当前设置。保存、读页、启停或重启不直接提交；启用前消息不回放。

## 完整产品锁预准

```text
middle_platform/wecom_group_rules.py
middle_platform/wecom_group_replies.py
middle_platform/wecom_group_outbound.py
middle_platform/wecom_group_channel.py
middle_platform/config.py
middle_platform/server.py
middle_platform/runtime_readiness.py
middle_platform/web/workbench/admin.js
integrations/scrm106/scrm_wecom_group_native.py
integrations/scrm106/wecom_customer_service_demo.py
```

两个具名新文件仅承担本票所需回环客户端和SCRM机器边界。新增测试可写`tests/test_workbench_connectivity_first_lookup.py`、`tests/test_workbench_first_lookup_ui.py`、`tests/test_scrm_wecom_group_native.py`；必要旧测试允许已存在的`tests/test_workbench_wecom_group_rules.py`、`tests/test_workbench_wecom_group_replies.py`和`tests/test_workbench_connectivity_reply_text.py`。说明限`docs/integrations.md`、`integrations/scrm106/README.md`、本票`evidence/14-first-lookup-quote.md`。

business、workbench API/remote/bridge/runtime、app.js、08/13产品以及到货/新卖家/巡检消费者默认只读；具体公开失败确需扩锁时先交主控。不提前把后票重构并入14，不拆半票绕共享文件锁。

## 必须贯通的行为

1. 正常页面保存等待、窗口、完整四维群范围及启用，从新起点进入标准full首查；页面与后台使用相同有效参数和版本。按当前求购、人工条件、剩余量、可信原生来源和08本群货盘证据区分matched、empty和unknown。
2. 同群准确引用本人该条求购、稳定不同商户且有可信可售匹配证明的回复才抑制。客套、无货、另一条求购、错群/错作者/不明原文和模型自报均不抑制；晚到已接受入站在提交前再次核对，不等识别批次。正常SCRM若提供受控的“引用原文＋回复正文”形状，用已有原文严格核对接通，不放宽为任意带1或有货的字符串。
3. 已核实empty仅引用该次买家求购，mention列表为空，采用03有效文案及实际版本；unknown显示安全原因，不使用无匹配模板。matched可正常查货和回看，正式@加引用推荐保持15未就绪，不能降级其它消息。
4. 公共outbound保留独立持久unknown占位、同入站事务下prepare和提交前后双守卫。重复事件/轮询/编排/重启/中断/不明均不再次提交；使用原动作的只读回执核对，不换键或补发整批。
5. 具名SCRM边界独立机器鉴权、默认关闭，与入站/人工公告/样本/操作员凭据分开；复核部署允许四维route、当前绑定/客户端和本SCRM持久的精确求购原生消息。浏览器或模型不能提供授权、作者、群或引用正文替代服务端依据。现有SCRM人工图文与12人工公告不受自动窗口误伤。
6. 按具体用途和来源授权，不仅按operation判断。14仅允许已核实empty的首次查货引用；共享native_quote不能顺带开放19新卖家或其它业务，native_quote不能推出native_mention_and_quote。各消费者在自己的票接入、授权和验收；当前默认缺项分别读回。
7. 当前提供方主动引用命令、源消息命名空间、请求和受理判据未核实。正式发送函数/回执verifier必须默认缺失并拒绝，不能设置猜测opcode、字段或通用code=0/HTTP200成功解释器。仓内11068主动样本与本地11068回调文档相冲突，只证明资料不足；不能作为正式实现，不放宽full禁止样本的既有保护。允许在具名外部边界注入明确合成provider验证本方链路，准确标合成。
8. ready和正常规则页区分配置、实际装配、route/operation/用途合同、提交结果和独立真实效果；回读原引用event/message/作者、正文及版本、有限脱敏回执/来源，submitted不显示送达。不把离线channel非空当正式引用及组合均已就绪。

## 公开验收与交付

按已批准接缝逐条红绿：合成SCRM回调→持久原文/outbox→标准`create_app(settings, trade_adapters=...)`full→connected正常参数/启用→受控时钟等待→empty正式边界的合成原生quote→持久回执/页面。不能只用预构造service、直接私有observe、HTTP手工构造已完成动作或Node假DOM当主成功。

配对验证匹配/完整空集/缺覆盖unknown、正确货源回复与客套/错引用、提交前晚到回复/条件/剩余量/库存/成员/路由/暂停变化、工作窗口端点、重启/断连恢复及未知防重。保留既有离线matched一至三件与其它消费者阳性，同时保证新具名正式适配不会提前开放15/18/19/21。只跑本票专项、必要规则/文案/08送前接缝，不重跑无关整仓或12全矩阵。

同最终源码实际Orca浏览器核对正常配置、等待、抑制、empty、unknown和原动作回执，开关`ORCA_CONNECTIVITY_FIRST_LOOKUP_BROWSER=1`及主控核实的`ORCA_BROWSER_WORKTREE`，随机回环、密码stdin、finally关页/服务、不focus；保护受管19483/19484/18082/18079。

CI按用户豁免，不查询/触发/重跑/等待Actions，未执行不计通过，commit含`[skip ci]`。不合main、不部署、不启真实规则、不读真库/凭据、不调真实模型/平台/通知/群通道，保护原脏树。仅本票分支commit/push，交完整基线/产品/交付SHA、精确远端读回、完整范围、红绿和实际passed/failed/skipped分列、正式缺项。主控独立验收、串行集成、必要接缝/push读回后释放锁；正式协议缺失时保留整票阻塞，不自行关闭。
