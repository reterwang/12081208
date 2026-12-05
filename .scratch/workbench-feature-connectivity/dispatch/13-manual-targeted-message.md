# 13 人工单商户原生@：完整接力准备合同

主控整票接力授权。固定开工SHA `aa43258036731ec291d520ad09db3f86ebcae3cf` 已独立验收集成/push精确读回，07、12及19代码验收保持。独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-13`、分支 `codex/connectivity-local-13`，复用原19 owner `/root/implement_17`；以下完整产品/测试/说明锁一次授予，19锁已释放。沿用Run `run_9a35a14b3d78`、唯一集成分支及总PR #10，无新远程Task/Dispatch。正式提供方和11029缺项继续保留，不新增19业务前置，也不删除本票应做的目标接线。

## 必须阅读及方法

读取AGENTS、GLOSSARY、tracker、父spec、issues/13、07/12最终验收、CI决定、docs/integrations.md及主控忽略 `runtime/13-local-preparation.md`。复用12已有人工运输、当前白名单、业务库→管理库锁顺序、双端持久占位和只读回执；保留12纯公告端点严格拒绝定向载荷，不给它补merchant字段来扩大公告权限。

在现有人工运输模块增加具名定向operation和SCRM机器路径，默认关闭。定向两端使用独立enable、operator/完整route授权和机器凭据文件；与公告、入站、操作员、测试引用及其它通道凭据区分。共享实现代码不等于共享授权，不新增通用执行器、权限后台或发送队列。

Sol标准装配决定：trade_adapters整体传给TradeService，后者没有人工目标reader参数，不能往此字典塞额外键或构造后改manager冒充装配。仅在标准 `server.create_app` 新增显式 `manual_target_reader=None`，通过现有register_workbench_bridge及MiddlePlatformWorkbench传入人工目标证据组合器；仍在本票人工运输模块内归一，不给TradeService增加业务职责。SCRM在现有机器执行器中独立显式reader再核。未装配或来源不全默认不可用；正式来源合同不明时只用明确合成边界验证本方完整链。必要最小产品锁仅在原6文件之外增加server.py，不机械扩business/contracts/posting_roster。事实补充见主控ignored `runtime/13-method-followup.md`、`runtime/13-target-proof-design-check.md`，旧行号须按指定开工SHA核实。

## 完整产品锁预准

```text
middle_platform/workbench_group_send.py
middle_platform/workbench_bridge.py
middle_platform/config.py
middle_platform/server.py
middle_platform/web/workbench/admin.js
integrations/scrm106/scrm_manual_group_send.py
integrations/scrm106/wecom_customer_service_demo.py
```

新增测试 `tests/test_scrm_manual_targeted_send.py`、`tests/test_workbench_connectivity_manual_targeted.py`、`tests/test_workbench_manual_targeted_ui.py`；必要精确相邻允许 `tests/test_workbench_group_send.py`。说明仅 `docs/integrations.md`、`integrations/scrm106/README.md` 和本票 `evidence/13-manual-targeted-message.md`。其它文件只读，具体标准装配断点或旧fixture失败交主控最小扩锁，不能机械扩business/contracts/posting_roster或修改巡检名单授权。

## 目标依据和并发决定

正常connected空业务账本即可读取当前获准群和有限稳定商户列表。限定在该群可信完整技术成员范围内，经07既有获准业务映射逐一核实稳定商户；当前成员/入群代次、业务批准和可@必须各有可信依据，不从聊天directory、昵称、employee确认或默认true构造。当前SCRM缓存没有的完整性/可@证明不能补默认；通过具名受控只读来源提供，正式来源/权限不明时保持不可用，允许明确合成的同合同provider验证我方运输。

Sol冻结本方13目标合同（正式提供方尚未核实）：`manual_target_reader(route)`只读返回精确`{route, roster, mentions}`。roster为`{source,current,complete,members}`，current/complete严格True，有限成员逐项为`{member_id,membership_id,nickname,current,verified}`；成员ID唯一，当前/已核实必须明确。mentions为`{source,current,permission_checked,members}`，current/permission_checked严格True，逐项`{member_id,membership_id,mentionable}`须属于同次roster、无重复且许可为严格bool。缺目标许可不是True。沿用既有1000成员上限和安全有限显示字段，不增加名单后台或缓存服务。

各source使用有限`id/domain/version/observed_at`，domain仅provider/synthetic，synthetic另须dataset_id；实际源观测须有限、非未来，不用本方读取时间补。业务映射由同一backend对完整roster逐成员每轮**一次**resolve后，在人工运输模块一个具名局部函数归一；保持07自身来源/上下文冲突保护，13另要求明确回显scope/group_id/wechat_id、严格bool approved、当前版本化identity_source（source字段另加current=True）。少量相同守卫不为抽象扩business/contracts，也不双读或改造backend。

approved=True必须给稳定非空merchant_id。approved=False有合法merchant_id时保留已知未批准映射，仍参与商户重复检查；只有False、merchant_id为空且显式`identity_status="unmapped"`，连同上述当前完整来源/上下文同时成立，才是本方13合同的明确未映射。其它缺字段、异常、错上下文、坏来源、未定义否定均为unknown；完整名单含未决映射则不签可发版本。先核所有已知映射的唯一性，再筛批准与独立可@，不能先过滤掉未批准/不可@的同商户别名。

target_revision覆盖四维route、epoch、完整成员/代次及已知映射、选择的唯一目标和各source的稳定id/domain/version（synthetic含dataset_id）；observed_at单独留证，不将每读变化的时间混入版本。中台正常预览和交接前各做必要新一轮复核。SCRM独立reader只重核当前完整技术名单、原成员/代次、可@许可及对应稳定来源/版本子投影，不调用贸易backend或重算含商户映射的整个revision；业务批准由中台最后复核并绑定原action。只传有限目标proof及必要稳定digest，不搬整份名单或原始提供方数据。相同版本/目标但真实源观测时间更新仍为阳性，权限/成员/映射或稳定投影变化必须拒绝。

实施期间作者公开配对 `13-red-late-mapping.xml` 为1P/1F：最终prepare尾technical读取期间撤销原目标业务批准/升级映射版本，技术投影不变时原实现仍提交一次11069。Sol据此批准有限顺序：technical首读→完整mapping轮1→technical尾读→完整mapping轮2→比较完整stable mapping投影→当前epoch/原目标绑定。两轮各自每成员仅一次同backend.resolve_member及同一局部归一，均保留已知负向和全名单查重；不raw后再调用TradeService._resolve，不加循环/重试/通用快照框架。末轮要在本阶段其它technical/availability读后完成，单纯observed_at前进不视为改映射；SCRM继续只独立核技术/许可。原红例、精确相位命中、撤销/变更阻断及不变阳性须分列，不能靠注入未命中假绿。该项仍在原七产品内，不改变正式来源/权限边界。

固定993948a独立公开配对又确认名单顺序造成假失效：完整成员/代次、映射、来源版本与technical digest均相同，仅尾读将roster返回顺序逆转，GET失去可发版本，prepare拒绝原动作；同序阳性均正常。作者自查与独立Spec结论一致。Sol批准仅将两轮完整stable mapping投影分别按member_id规范排序后比较，保留所有负向、来源及逐成员一次读取检查；不弱化任何稳定内容变化的拒绝。新增GET与最终prepare的同集合不同顺序阳性，保留993红例，修后固定新SHA并完成增量审查及最终同产品浏览器。

预览返回服务端不透明 `target_revision`，覆盖完整route、当前epoch、唯一商户→成员/入群代次及所核来源/权限版本。定向提交只接受稳定merchant和这一预览版本，不接受native成员ID/at_list、quote、私聊目标或客户端权限。初次GET未核明不发版本。映射、成员、epoch或可@变化必须拒绝旧预览并要求重新核对，不能静默换成新成员；提交前及可能读源期间变化后再核。版本复用现有hash/存储手段，不建立新版本服务。

12已有请求编号只能代表同一动作。定向记录绑定原商户、唯一技术目标/入群代次、目标版本、正文、operator和四维route。相同request_id重投先检查已有记录，不能重选当前成员后执行；任一关键字段变化为冲突。GET回执只核原动作，不按当前名录重新构造发送；unknown、已提交和中断保留一次占位，不换目标/换键补发。

Sol前置拒绝决定：仅已经确认未建立本次占位、未向SCRM交接且不是已有request记录的定向配置/目标缺项或旧preview不可授权，采用既有人工运输的受控403拒绝，使正常页面能够重新核对预览。保留原同键关键字段冲突409、占位后及HTTP不明unknown；不全捕获503/409，不放宽通用UI未知恢复。作者公开配对 `13-red-stale-preview-status.xml` 的2F及修正/重新预览阳性须保留，无记录/零provider必须明确，不能以状态码替代实际未提交证明。

SCRM对其独立授权、当前绑定/客户端、同一完整route和当前唯一可@技术成员再核，最外部请求仅本地资料已确认的 `11069 {conversation_id, content, at_list:[唯一成员]}`。原生@无需求购/引用；自动开关/静默不是人工授权，沿用12人工范围及控制边界。不能为凑共用native_action虚构quote，不能拆条或私聊兜底。

11069受理判据与11029分别配置，正式verifier默认None。没有当前版本接受/拒绝/不明合同就准确阻塞，不借HTTP200、通用code=0或本地request_id宣称已提交。只有明确合成provider边界可返回测试受理；双端保存有限脱敏原始回执与实际单成员关联，`receiver_visible=false`，不把API受理写作送达。

## 正常页面、测试和交付

保持同一个人工群消息页面，按真实operation分别显示公告/定向配置、可用性和缺项。定向正常选稳定商户、显示目标核实依据与正文预览、提交及只读回执；缺定向不妨碍独立可用公告。重名仍按稳定ID区分，读页/保存不发送；operator身份仍来自认证会话和CSRF。

先用公开主成功红绿：标准full正常装配→空账本connected→独立定向配置/群授权→当前可信合成名录及07业务映射→正常预览/版本→一次具名SCRM机器提交→捕获一次11069单成员及原正文→双端持久回执→刷新/重启零补发。不能构造后替换manager为离线GroupSendService或手工塞成员列表假装标准装配。

成对覆盖离群/重入、映射改变/重复、可@撤销/缺覆盖、wrong route/operator/key、客户端注入目标、预览后撤权、占位后中断、调用后坏结构/错目标回执、重复及并发。保留12空账本公告、撤权串行性和双库锁顺序阳性，不重跑无关整仓。最终同产品实际Orca浏览器使用独立 `ORCA_CONNECTIVITY_TARGETED_BROWSER=1` 和核实的 `ORCA_BROWSER_WORKTREE`，随机回环/临时库、密码stdin、finally关自建页及服务，不focus、不碰受管端口。

票树独立commit/push，交完整基线/产品/交付SHA、远端精确读回、全范围、首次红例及修正、真实测试分列。CI豁免不查/触发/重跑/等待，提交带 `[skip ci]`。不合main、不部署、不读取正式凭据/库、不访问真实名录/平台或外发；正式唯一映射、可@权限、11069回执与独立收件人效果仍分别待核。主控独立验收、串行集成、必要接缝/push读回后才释放完整锁。
