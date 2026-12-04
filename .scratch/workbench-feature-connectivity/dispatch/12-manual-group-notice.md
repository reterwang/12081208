# 12人工群公告与真实适配器回执：整票实施

你是asus16的Orca Terra执行Worker，仅负责12整票；Sol是唯一程序主控和集成者。Sol `orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`，Run `run_9a35a14b3d78`，唯一总PR #10。完整01–24仍由Sol自动推进，25未授权。12没有业务前置，不是让你完成13定向@或改自动运输。

## 固定共享基线与开工验证

- 唯一正式远端：`https://github.com/reterwang/automated-group-operations.git`。
- 固定完整开工SHA：`a612d989ebcd786315b69a352ff78c676e125db9`。已验收产品祖先`41f96bdbb0dde9cec9cf5a73b24eb3c9428138e8`含01/02/03/23；之后只增加协调文档和04惰性复用资料，不改变产品。
- Sol已串行集成03最终0676、产品/测试树核对、接缝16通过并push读回，所有03锁释放。实际Worker先核对`git rev-parse HEAD`、`git status --porcelain`、`git remote get-url origin`及完整SHA祖先；不一致停止写入问Sol，不能reset/switch旧检出或访问协调机原目录。后台Git读、隔离依赖与默认Codex/Magpie须在实际Worker再次验证，不以浏览器登录代替。
- 必读本检出AGENTS、GLOSSARY、`docs/agents/issue-tracker.md`、`triage-labels.md`、`docs/integrations.md`、SCRM README，程序`spec.md`、`issues/12-manual-group-notice.md`、brief及CI决定。历史ticket-drafts不是当前可领取授权。
- **CI本轮经用户明确豁免**：不主动触发/重跑/查询等待Actions，不以计费阻塞；本票commit/merge适用时加`[skip ci]`。未运行不计CI通过，不改workflow/全仓Actions/付费/保护、不重写旧提交。必要代码/行为/浏览器和Sol验收不减少。
- 默认Codex、现有模型，不传或自改model/effort/路由；每机一个实施Worker，setup=skip。独立开发工作树/数据/端口，不能触碰受管19483/19484/18082/18079或真实SCRM。
- 本轮该机默认schannel两次Git握手失败；Sol已用一次性OpenSSL且保持证书验证，完成a612精确fetch、后台读/dry-run写和全部预检。需要时本票Git命令准加`-c http.sslBackend=openssl -c http.sslVerify=true`，只作用于单条命令，不写global/local Git配置、不关闭证书校验、不复制凭据；与命令级作者授权可并用。仍失败准确问Sol，不改系统网络或凭据。

## 一次性完整写锁

仅下列产品文件允许修改（不要求全改）：

```text
middle_platform/config.py
middle_platform/workbench_group_send.py
middle_platform/workbench_bridge.py
middle_platform/web/workbench/admin.js
integrations/scrm106/wecom_customer_service_demo.py
integrations/scrm106/scrm_manual_group_send.py                 新增
```

说明文档锁：`docs/integrations.md`、`integrations/scrm106/README.md`。既有测试写锁仅`tests/test_workbench_group_send.py`，预准新增`tests/test_scrm_manual_group_send.py`、`tests/test_workbench_connectivity_manual_notice.py`；本票证据为`.scratch/workbench-feature-connectivity/evidence/12-manual-group-notice.md`。

其它产品/通用测试/正式票/派单/账本/brief/总PR由Sol或其它票所有。04预备完整锁为contracts/phone_catalog/purchase/recognition/business/server/wecom_group_rules/scoped_inventory/app.js/sample_inventory；本12与之无交集。API/remote已有GET/POST group-sends透明转发，bridge构造可按Settings注入，不预授server/API/remote或04文件。若确有缺口，**先给Sol精确单文件/理由/接缝问题，未获批不写、不持半票等待、不绕造另一套UI**。

## 已核实代码接缝与未核实外部证据

- `GroupSendService`当前严格只接受OfflineGroupChannel，connected bridge的group_sends=None，admin正常入口通篇离线提示。这三处须完整贯通，不能只去掉类型判断或只新增SCRM模块。
- SCRM主入口已有普通群文字：`weiling_exec_command(11029, {"conversation_id": route.group, "content": text}, client_id=client_id, bound_only=True)`。**规格“公告”指不@的普通群级文字，不是11082修改群公告属性**；不误用room_conversation_id/notice，也不假设该命令支持引用或@。
- 现有MiddlePlatformExecutor仅固定整改正文、source_event_id和提醒授权；**禁止放宽它发送任意公告**。本票新建独立人工入口、开关和机器凭据，保持自动整改/样本专用接口原限制。可复用认证/绑定/租约/存储方法，不复制或共用实际密钥。
- `bound_only=True`只约束显式client，不证明当前账号/绑定/授权群/会话/租约。必须按持久当前身份重新核实精确四维路由，防账号切换/断连/过期/错群以及校验到提交间变化。
- 11029代码形状是可复用接缝，不等于提供方当前权限、实际机器凭据、正式路由已就绪或收件人可见的证据。允许只读仓内现有正式材料核实；没有证据准确留缺项，不读取真实密钥/配置补齐、不联系真实通道、不用替身宣布正式成功。真实提交/独立接收方留25，不扩本次授权。
- 当前已审提供方材料仅有11029请求形状，没有本命令响应样例、消息ID或送达保证。不能自行生成submission_id冒充提供方接受，HTTP200/本地占位/排队不算正式成功；命令、client、群或回包契约不能核实时保留unknown。隔离成功样例须注明合成契约来源，不将其列为正式依赖就绪。

## 必须完成的正常链路与安全语义

1. **正常操作链路。** 现有工作台管理员/运营入口只选获准scope/account/binding/group、输入普通正文，通过connected API/remote→bridge→持久人工动作→独立SCRM人工适配器→现有绑定11029命令；群公告不带@、引用、求购、商户或原帖要求。无事项的空账本也能执行获准公告。自动关闭/自动静默不能挡获准人工动作，不能为发人工公告开启自动规则或普通自动sender。
2. **分层独立授权。** 默认关闭，工作台与SCRM各自验证独立人工能力/开关、认证运营身份、精确范围/当前授权路由、当前会话/绑定/租约、内容/请求有效期；失败给准确可读原因。不能信任浏览器传来的scope/client/昵称作最终身份；SCRM不接受任意URL/任意client/群替换。与自动恢复未来起点保持分离，人工路径不因自动send_enabled=false一概阻断，也不绕真实人工禁发。
3. **持久占位和防重。** 实际调用前中台/SCRM按已有合适事务各自持久保留请求/内容/四维目标/操作者和稳定键；同键不同内容、任一路由或操作者冲突。两端分别在占位后、调用后、写回前中断，以及并发双击、HTTP中断、进程重启、迟到响应均不重复提交。unknown、占位中断、submitted均不得自动重试或换新键“补发”；只有契约确证未执行且允许人工重试时才暴露相应操作，不凭普通超时认定未执行。回执补查只能只读inspect同键，不用重复发送POST冒充查询，避免首请求未到达时由查询触发新发送。
4. **准确原始回执。** 工作台及SCRM能回看request id、目标、正文、状态/原因、原始通道结果和时间；至少明确未提交、已提交未验证送达、失败、不明/待核。接口accepted不是收件人可见，不以任意truthy/HTTP200/空响应当发送成功，不把未知映射成失败后自动重试。原始回执脱敏持久化，不落机器凭据。
5. **保留边界。** 离线simulation和原人工定向的离线契约继续可测；本票正式通道只开启group_notice所需普通文字，真实targeted/@留13，不能顺带宣布支持。正式12拒绝merchant/member/quote/私聊等额外字段。本机只读SCRM继续拒绝公告，不能扩展其test_quote唯一机器例外。保留01/02来源/暂停/自动恢复、03文案、23人工图文/草稿和仅入站恢复；不改其它原生运输、动作键或事件结构。不引入通用可执行命令代理。
6. **页面真读回。** 替换误导的永远离线描述，显示来源/配置能力及真实可用性/失败原因和原始回执，缺正式依赖不隐藏成可发送。保留CSRF、角色与精确目标、草稿/重复点击状态；页面刷新、服务重启后持久结果一致。

## 验收与交付证据

按tdd先写当前断点的真实行为红测，再实现最小闭环。测试用独立临时库、合成路由/密钥/绑定/成员和可控时钟，网络默认禁止；允许自建回环替身到真实SCRM人工endpoint，再在最终Weiling命令边界捕获11029实际参数，不调用正式8060/18082或真实业务。

最低覆盖：空账本普通公告成功/无@无引用；自动关闭与静默仍能获准人工操作；工作台角色/CSRF及SCRM独立机器鉴权/禁发/精确scope-account-binding-group/过期授权/身份切换反例；占位前后失效；同键重放、并发、内容冲突、中断与重启；submitted/failed/unknown准确原回执；通道异常/结构不明零自动重试；不会误开放targeted实际运输；旧离线和23收件/人工回复不回退。

其中当前绑定变化、目录撤销至test/off、租约到期及只读SCRM公告请求必须零通道调用；覆盖不同操作者复用同键、改变正文或任一路由同键的冲突。只读inspect在账本无原键时也不得生成发送动作。

使用该机隔离Python和已有Node24.22.3，清SCRM/WeCom/Trade/Middle Platform/Autoloop/Q13/工作台及NODE_OPTIONS业务覆盖后执行，至少：

```text
python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_connectivity_manual_notice.py tests/test_workbench_group_send.py
python -m pytest -q -rs tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_remote.py tests/test_middle_platform_api.py tests/test_scrm_trade_inbox.py tests/test_wecom_workbench_ingress.py
python -m pytest -q -rs tests/test_workbench_connectivity_runtime.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_workbench_end_to_end.py
python -m pytest -q -rs tests/test_workbench_wecom_group_whitelist.py tests/test_wecom_whitelist_enforcement.py tests/test_workbench_group_whitelist_ui.py tests/test_workbench_posting_roster_ui.py .scratch/workbench-main-switch/test_local_admin_ui.py
python -m pytest -q -rs tests/test_scrm_local_test_quote.py tests/test_wecom_test_purchase_quote.py tests/test_group_posting_compliance.py tests/test_wecom_patrol_native_contract.py
node --check middle_platform/web/workbench/admin.js
git diff --check
```

仓内SCRM executor/quote/绑定/lease的适用相邻测试一并执行；组件binding_router/outbound_echo/source_release/customer_service_ui四份回归用现有独立临时环境运行，不能直接加载实际实例配置。不必修改未授锁测试；不存在的文件不要编造通过。失败/超时保留首错及原样复跑事实，passed/failed/skipped/cancelled分别记录，重复覆盖不累加。独立SCRM浏览器若按需跳过单列，不用工作台页替代。

**最终版真实Orca浏览器**走正常connected公告页：获准群/正文→提交→实际捕获SCRM endpoint及11029边界→原始结果读回，页面刷新/重复点击不增发，禁发/不明有准确提示。先读当前`orca skills get orca-cli --reference references/browser.md`；不focus、密码stdin、引用`'@eN'`、清ORCA_ENVIRONMENT/ORCA_PAIRING_CODE。浏览器与测试必须对应最终产品版本，不以Node假DOM或纯API代替。

证据写本票Task/Dispatch、完整开工SHA/分支/交付SHA、完整diff、真实命令/数量、首次红测/修正、最终浏览器版本/入口/原始回执、协议证据来源和缺项。提供方普通文字权限或机器/路由证据缺失时**正式功能仍阻塞且本票不能假称全验收**；已完成的隔离代码与最小外部证据缺项可交Sol，Sol会继续其它票，不替你豁免成功标准。

## Git、返工和停止条件

- 仅本票独立开发分支获准commit/push，不推main/总集成分支，不另开PR。Git缺作者时明确批准本票命令级`git -c user.name=Reterwang -c user.email=Reterwang@gmail.com`，不写配置/认证。消息适用时加`[skip ci]`。
- 交付前fetch正式集成分支；若出现新已验收产品必须合入并重验，纯主控文档不无限追赶。冲突/范围/方法/真实依赖决策交Sol，Merger不代补功能。不能自行抢其它票或重启受管服务。
- push后`ls-remote`精确读回ref/SHA、固定基线祖先和干净状态，按本次preamble worker_done回报。全锁保持到Sol独立验收、串行集成、接缝复验和push读回；worker_done不自动关票。问题用Orca ask后结束回合等待，禁止直接问用户下一批/模型或主动切换。
- 新增standalone脚本须顶部USER_CONFIG、CLI覆盖；不新加内联注释/单字母变量或修无关问题。原目录、其它工作树、真实密钥/数据和在用服务全部不动。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
