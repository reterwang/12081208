# 09只读方法准备：不是实施派单

本文件仅保全Sol与三轴只读预审的当前结论。检查对象为准确 `85fe25872b707a8e03b5a78026aa4703fae9ebd7`，不推定未来接棒基线，不授权09写入或启动Worker。10最小返工、独立验收、唯一PR集成、准确完整CI及执行机自身可取性全部签收后，Sol才以当时实际完整SHA另写自足实施派单并派指定laptop32。默认Codex不改，07及14依赖不放宽。

正式需求、合同和授权分别为 `.scratch/group-reply-configuration/issues/09-arrival-reply.md`、`.scratch/group-reply-configuration/spec.md`、`.scratch/group-reply-configuration/reply-plan-contract.md`、`.scratch/group-reply-configuration/continuation-plan.md`。本文件不修改这些已确认产品要求。

## Sol采用的最小业务方法

- 复用既有 `WeComGroupArrivals` 的此前完整无货、剔除新帖仍完整无货、纳入后首次唯一匹配证明，以及需求身份／条件版本／剩余量、有效回复、暂停、激活代际、同日自动／跨日仅建议和窗口。未知不当无货，不新建取数权限、资格、历史扫描或第二套额度。
- S07一组仅引用该次已证明的首次转变卖家帖，并艾特原求购商户；不再在发送时替换成最新三帖。父动作身份继续承接原路由＋到货触发＋买家商户＋商品的去重维度，两子步骤复用原账本。查货匹配证据及首查三商品展示上限不改；12的S07／S09同次变化裁决不提前实施。
- 在既有新转变 `capture` 的同一持久事务冻结两段开关、最终正文、变量值及来源、配置版本、卖家引用身份和买家目标身份。仅后续新转变读新配置；静默唤醒、热保存、重启和旧无快照记录均不重新渲染、补建或补发。全关或任一启用段缺值不外发，仍保留转变及业务台账。
- `{商户名称}`取原求购目标商户的可信档案，`{原消息内容}`取实际拟引用卖家帖原文，群名取同一可信路由。共享渲染器须显式接收两个真实来源，不通过改写事件sender拼假事件。带源预览使用已存转变定位两来源并核所选路由；文案专用账号仍不能读取业务原帖，未提供事件时保留待事件字段。

## 双身份传输与证据边界

- 卖家 `source_event_id/message_id/sender_id` 保持原义，不能换成买家；新purpose另带买家原求购的 `purchase_source_event_id/purchase_message_id/purchase_sender_id`、上述稳定父动作身份及完整两段配置。不得接受前端任选成员或随机nonce代替业务身份。
- 仅新purpose用独立prefix和默认关闭开关；可在既有执行器添加默认兼容的动作key／mention目标窄接缝。旧目的、字段形状、key、canonical/hash、期限和默认行为保持；新指纹覆盖双源、父动作及正文／开关，expires仍按原规则排除且不得续期。
- native每段及Local机器HTTP前最后业务prepare分别核双方当前可信成员、商户映射、同路由和各自真实来源。仅艾特仍要核卖家来源及买家原求购，关闭引用不豁免身份／业务证据。默认缺catalog或reader仍待核，不以回调昵称／ID补名称。
- SCRM新purpose逐命令分别复用原source校验核双份accepted／raw全文、原生消息、精确路由、client/start、lease和pending；可构造只映射来源三元组的独立验证视图，不改卖家请求。买家早于当前session/start则保守拒绝，不能降低cutoff。SCRM没有中台当前名单／完整业务资格RPC，不声称其逐段复核完整业务历史。
- 两开仍先11068，确定提交或同次精确本机echo后才11069，后者只指向买家；unknown停止。不同买家可合法共享卖家帖和相同引用正文，原生命令／echo没有buyer/action token：新purpose的echo确认须排除同route/client、同卖家源及引用全文的其他已开始引用竞争，包括归属不明的未决回传；有歧义即unknown、不艾特，不能只拆key便声称同次归属成立。旧echo判据与3秒预算不放宽。
- send／inspect严格按新purpose分派；inspect核完整双源、父动作和保存证据，只读不续发。回执分别显示卖家引用目标、买家艾特目标和两段状态，本机echo不是艾特成功、收件可见或已读。

## actual Local／Excel装配的事实与最小顺序

当前JSON样本 `LocalSampleRules._lookup(links=...)` 明确unknown，不能当到货能力。Excel已有可核对原帖、当前商户、SKU／版本／哈希的群货源查货，但现有观察时点和完整空结果来源存在三个接缝：

1. `business._process_batch` 先 `GroupProductPosts.collect`，其内部即观察；后续逐意图 `message_supplies.publish` 才发布并刷新Excel货源。
2. 即使在逐条publish后观察，本卖家批次仍processing，`GroupMessageSupplies.lookup`会正确因pending返回unknown；同批多帖也不能逐条观察而错造首次唯一。
3. 原观察器只认 `complete_group_post_check`，Excel真实空结果reason为 `checked_group_message_supplies`；不能改reason冒充旧来源或接受任意empty。

Sol采用受限的批次收尾方案：仅显式启用的实际Local到货装配让collect返回本次完整new-admitted集合并暂不观察；普通路径默认行为不变。照常完成原卖货资格和全部意图publish／Excel refresh；在处理成功的短收尾事务内重核原批次／白名单代际、写processed，再仅对本次完整集合调用一次既有observe_batch。处理成功必须复用本批次当前识别版本的既有逐意图回执，确认全部拟发布sell意图成功、无缺失或review_required；不能仅凭processed或_process_batch未抛异常推定，因为原代码会捕获逐意图失败后仍标processed。部分失败／待核不造转变，不新增账本。其他pending批次保护不变。转变、capture冻结和收尾一起提交；不把此前所有逐意图publish冒称同一事务。异常／中断未到收尾则不造转变，重复处理没有新admitted集合时不扫描历史补评。

完整空结果判据由可信rules给出确切来源标记或等价窄方法，默认只认原 `complete_group_post_check`，Excel只认其既有 `checked_group_message_supplies`；原empty和剔除新帖后的lookup均验证同一确切来源，并保留实际reason。

在 `excel_reply_backend.create_app` 最终backend／rules／message_supplies替换完成后，显式默认False地绑定同一个到货消费者的Local接缝及原purchase_followup能力。FreshPurchaseRunner处理后调用该消费者；最终资格和持久占位在短事务内，HTTP／echo等待在事务外。不把HTTP对象塞进OfflineWeComChannel，不另建provider或账本，不借S08 purpose，不开启generic sender、全局send或真实业务能力。JSON links仍unknown；默认真实reader保持None。

## 后续派单必须明确的路径与验收

- 核心接缝：`middle_platform/wecom_group_arrival_push.py`、`wecom_group_arrivals.py`、`group_product_posts.py`、`business.py`、共享配置／上下文／UI、现有SCRM执行器及其最小两步接缝、两个Local入口及 `excel_inventory.py`；需要时新增一个仅作同一消费者传输适配的Local小模块。正式允许路径与完整测试以实际派单逐项列出，不能以本段泛称任意扩范围。
- 旧S07最大三目标、combined次数和恢复触发后改引新帖断言与新范围冲突，只最小替换；保留原五帖倒序／同秒歧义／唯一首次转变证据、所有动态资格否例、恢复零提交、旧无快照和防重。CSV／Local首查三商品匹配／预览不冲突，不得顺带改。
- 最低实际纵向：Excel实际create_app→授权events→FreshPurchaseRunner→真实Catalog识别器（仅底层模型禁网替身）→原empty→合成卖家新帖collect／publish／Excel核验→收尾observe／capture→同一消费者→实际SCRM执行器／临时SQLite→授权群规则／state／Node UI。不得mock资格、lookup或capture代证；仅既有reader合同和底层协议可用合成替身。
- 覆盖四组合、不同卖家／买家及各自缺证、仅艾特双源校验、同帖不同买家key隔离及echo歧义、普通花括号、启用段缺值整组零提交、热保存旧快照、同日静默／跨日建议、晚到认领／库存变更、双方成员退出、其他pending未知、同批多帖／同秒、收尾回滚、重复／并发／重启和默认关闭。
- 完整保留P-ARRIVAL／P-SEND／P-CONFIG／两个scratch根、旧首查／整改／S08及权限回归；准确SHA的四根Ubuntu／Windows×workbench／core CI与执行机自身对象可取性门槛均不放宽。真实收件可见、已读和上线仍未验、未授权。
