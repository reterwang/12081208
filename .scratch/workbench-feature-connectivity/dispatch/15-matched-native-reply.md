# 15 有匹配同条原生引用与 @：完整接力准备合同

主控已于2026-12-05 11:11正式整票授锁。开工基线 `f31a44dd882a74162be053caccc1c5036c569522` 已独立验收集成并push精确读回，13完整锁释放；独立树/分支 `connectivity-local-15`、owner `/root/implement_17`，开工HEAD/clean已现场核实。沿用 Run `run_9a35a14b3d78`、唯一集成分支和总 PR #10，无新远程Task/Dispatch。下列完整10产品及具名测试/说明锁生效；只用固定已验收代码，不追协调latest。正式成员映射、组合契约及08覆盖外缺继续传递，隔离开发不计正式能力开启。

读取根 AGENTS、GLOSSARY、tracker、父 spec、issues/15、CI决定、08/13/14最终验收，以及主控忽略笔记 `runtime/15-18-21-local-preparation.md`、`runtime/15-target-wiring-preflight.md`。后者固定aa43258核对19后的具体装配/两份proof接缝，仍非13最终API。只消费开工时指定的已验收代码，不从其它票可变树取实现。

## 已确定的方法

复用14具名中台客户端与 SCRM 机器边界、13当前买家寻址、08严格本群原帖及认领/订单证据、03有效文案。仅为首次查货 matched 开放独立用途的 `native_mention_and_quote`，每条动作单一买家 @ 与一件卖家原帖引用同在一条消息。empty沿14单独引用，unknown不套任一已知结果模板；不借单独 @、单独 quote 或人工公告推断组合能力。

“最新最多三件”在**首次持久计划之前**按当前可信本群 matched 结果排序、按商品去重，选择最多三件并冻结原帖/商品/顺序。判定后计划前的新帖必须参与这次选择；首次持久计划后不重新选帖、换键或补足整批。逐条提交仍核对被冻结目标当前可推荐、条件/剩余量/原帖/认领/订单、当前成员/route/epoch/暂停/晚到有效回复；失效的原目标不提交，也不拿新帖替代。

买家与卖家可以不同，保留普通 merchant 模式的本人业务映射与唯一当前可 @ 技术成员；不能改用 member-only 绕过业务权限。引用保持卖家完整原文与原短链，平台全局库存不变成本群原帖，claim虽非成交仍排除推荐。双端分别核对当前绑定/client、用途、operation、原帖和目标。

Sol目标装配决定：在既有server工厂增加显式 `native_target_reader=None`，使用与13相同的本方 `{route, roster, mentions}` 只读证据合同，但保持自动用途与人工operator授权独立。构造具名native channel时显式提供该reader、同一个 `adapters['backend']` 及与TradeService一致的构造期clock；不把新键塞入TradeService的trade_adapters，不借manual manager或构造后换对象。完整route/当前epoch与业务资格仍由既有trade/whitelist守卫，channel仅核自己负责的当前技术/可@及本方有限目标proof。复用13最终实际纯归一入口；函数/API须在13固定版重核，不能按准备笔记虚构接口，也不为未来消费者要求13先泛化。

已固定核对13排序产品92b7f585及其d7同产品快照的实际入口：中台 `workbench_group_send.target_technical_evidence(value, route, now)` 返回完整members、permissions及stable技术投影；`normalize_target_mapping(raw, route, member_id, backend_source, now)` 保留严格approved/merchant及source，配合 `stable_target_source(value)`、`target_digest(value)` 构造有限稳定投影。15只读复用这些纯函数，在自己的自动消费者中执行必要完整两轮及按member_id排序比较；不调用含人工operator/manager/白名单读取的ConnectedGroupSends._targets，也不复制或改动该类来授自动权限。SCRM同组件的 `scrm_manual_group_send._technical_target(value, route, now)` 返回members、permissions及stable技术子投影，可由native执行器只读调用；它不读取业务backend或借用人工许可。以上入口所属13文件保持只读，不为导入改名、抽模块或新增公共框架；正式授锁前仍核13最终集成对象的这些入口未变。

在具名native分支加入当前roster时，运输capability/contract与目标proof必须分别保存；现outbound会把capability变量覆写成roster后再取contract，直接放开mentions会丢失原运输合同。保持原三字段预期contract绑定和14/19的GET-only，不要求技术名单携带运输contract，不因名单时间更新换动作；名单、权限或业务映射稳定修订变化仍拒绝原目标。新增matched用途、operation及许可独立默认关闭，不能借13单@权限自动开放组合。

同一有效 renderer 用于预览/计划/实际正文，保存并比较03实际来源及适用版本。prepare 在 capability/roster/源读取前后都检查当前业务授权，读期间撤权、换成员、晚到回复或文案变化阻断原动作。保留14独立持久 unknown 占位、原业务键、同入站事务与中断恢复防重，不创建另一队列/runner/权限后台。

正常页面按每件读回源求购、商品/卖家帖、买家/原生成员、实际正文/版本、用途/运输来源和有限原始回执；区分 submitted、failed、unknown、not_sent 与 plan_not_completed。读页只读，submitted仅表示受理，未知或部分失败不重发整批。原动作只读核对消费14已有边界。

## 2026-12-05 Sol 补充决定：组合请求与双来源

沿用顶层精确 `{purpose, action, decision, contract}`；action仍仅含 `action_key, route, operation, mention_member_ids, quote, text`。仅 `first_lookup_matched` 与 `native_mention_and_quote` 的严格decision新增 `target`，精确字段为 `merchant_id, member_id, membership_id, target_epoch, target_revision, target_proof`；target_proof沿13五字段 `roster_source, mentions_source, identity_source, roster_digest, mentions_digest`。不把运输contract放入目标proof，不把仅前进的observed_at变成动作修订，不放宽empty或new_seller的decision形状。

SCRM matched用途使用独立provider、verifier、contract、target reader，默认None。除当前技术完整名单、membership代次和明确可@外，还必须将target.member_id及唯一mention绑定同route持久买家求购源的原生sender；引用卖家可以是另一人，不能以引用卖家替代买家来源，也不能接受请求自报但未持久的买家。双来源均沿既有raw/messages/outbox、交接与当前会话身份核对。SCRM不读取业务mapper；完整业务批准、业务epoch及同backend有限两轮稳定映射末轮仍由中台负责。

同键已持久原动作及重启/中断先读原request和回执，保持GET-only，不要求当前reader或mapper恢复后才读。首次计划保存逐件冻结元数据；尚未建立动作也在原10产品范围内展示 `plan_not_completed`，不得借展示重选、补位或POST。

11:22主控恢复时已重核协调HEAD/远端为a611767602eb2817fdc6260721e73ac1d9934b9d，15开工基线仍为f31，不追本次文档tip。作者已回报标准full与持久SCRM一件主成功首次红例 `15-red-01.xml`：1 failed、3.15秒，断在尚无matched独立Settings开关；这是作者阶段证据，尚非主控验收，不增加完成票数。实现继续遵守原完整锁；固定产品/测试SHA、两轴独立审查和最终同产品浏览器待收。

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

开工按13/14最终代码删除无须写的项；共享文件仅补本用途/组合与当前读回，不提前开放18/21。business、API/remote/bridge/runtime、app、08/13其它产品默认只读；确有公开断点先向主控申请精确扩锁。

新增 `tests/test_workbench_connectivity_matched_native_reply.py`、`tests/test_workbench_matched_native_reply_ui.py`；精确相邻修改限 `tests/test_workbench_wecom_group_replies.py`、`tests/test_scrm_wecom_group_native.py`、`tests/test_workbench_connectivity_reply_text.py`。其它旧测试先只读运行，不批量放宽 fixture。说明仅 `docs/integrations.md`、`integrations/scrm106/README.md`、本票 `evidence/15-matched-native-reply.md`。

## 公开验收与交付

先红后绿：connected保存等待/窗口/有效文案并启用→合成持久SCRM卖家原帖/outbox→标准full识别与08复核→买家新求购及等待→当前 matched 首次计划→具名双端组合机器链→合成 provider 捕获→持久逐件回执及正常页面。主成功分别覆盖1/2/3件、第四件/同商品新帖和完整原文/短链；零普通消息替代、平台 execute 与真实网络。

配对覆盖计划前新帖重排与计划后不换目标、逐件中晚到回复/条件/剩余量/认领/订单变化、文案继承/覆盖版本、错route/成员/绑定、独立用途拒绝、部分 submitted/failed/unknown、并发/重启/中断。保留既有首查静默不补发、最新三件、普通merchant模式、其它消费者用途隔离阳性。只跑专项和必要规则/文案/恢复/native接缝，不机械重跑全仓。

最终同产品实际Orca浏览器使用 `ORCA_CONNECTIVITY_MATCHED_REPLY_BROWSER=1` 及核实的 `ORCA_BROWSER_WORKTREE`，正常配置和逐件回执；随机回环/临时库、密码stdin、finally关自建页与服务，不focus、不碰受管端口。只票分支commit/push，提交带 `[skip ci]`；CI不查/触发/重跑/等待，未执行不计通过。

交完整基线/产品/交付SHA、精确远端读回、范围、首次红例/修正和真实测试分列。正式同条组合请求/原帖命名空间/受理verifier缺失则默认拒绝，不能猜opcode/code=0；成员/route机器权限、08完整覆盖和25独立收件效果分别未就绪。不合main、不部署、不启真实规则、不读真库/凭据、不调用真实模型/平台/群。主控独立验收、串行集成、必要接缝及push读回后解锁。
