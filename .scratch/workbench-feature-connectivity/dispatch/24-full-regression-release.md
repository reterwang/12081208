# 24 同版全量隔离验收与交付演练：完整准备合同

## 当前整票执行锁（覆盖下文历史准备时态）

2026-12-05 23:54：21已独立接受、集成为a849729c9a292891beacbdb21ba5edfafc8fc9a5，集成6P/Node/diff及push精确读回通过，完整21锁释放。24从该固定SHA在本机connectivity-local-24 / codex/connectivity-local-24开始，建树HEAD/clean已核。唯一整票owner为/root，内部只按不重叠文件分配执行，主控仍负责方法/范围/最终独立验收。

本次授锁：单一tests/test_workbench_connectivity_release.py；以下六个具名fixture所在四文件中的精确用例；本票24证据、矩阵、25模板及必要docs索引。产品文件无预授锁。六项具体方案及三库四阶段/三类headless合同均沿下文和runtime/24-final-readonly-plan.md，不因准备已齐就记通过；若发生具体产品失败交主控原owner处理，强阻塞单列并继续独立可验项。CI豁免、不用Orca、不读真库或真实外发、06冻结及25/main/部署边界不变。

主控新增具名文档锁：README.md完整业务入口中“原生发送仍只有离线通道”的陈旧句，与docs/integrations.md的24证据索引/构建边界说明。固定a849源码审查已确认标准工厂具备具名机器通道，而deploy.prepare不含SCRM、Compose不等于full/connected/SCRM同版部署；仅修这些说明及引用，不改变部署模板、运行时或默认开关。

主控同版代表矩阵为219P/1F，唯一失败是`tests/test_workbench_connectivity_pause_resume.py::test_connected_group_resume_does_not_replay_backend_writes`未形成旧期望的queued backend。70de固定archive独立同错1F/2.56秒，两版该文件零差异；随后原输入诊断明确`intent_0`为current sale write permission/source/scope/expected versions unverified。批准第七项继承fixture兼容，只由/root改该函数内当前Backend实例的query/execute wrapper：补同source/scope/主体/群/版本的独立sale_permission，并先调用原execute真实扣量，再返回同action/attempt的权威合成effect。保留原queued→group pause/resume→旧key cancelled且零旧execute→新合法来源仅一次新key执行全部阳性与保护，补confirmed/关联回执/库存3→2检查。不改共享Backend/helpers/imports、其它测试或产品；此前六fixture固定947e094及主控21P/独立审查保持各自记录。整轮219P/1F和70de失败不抹去、不把不同轮数量相加为一次全绿。

当前用户决定覆盖旧调度：不用Orca，采用本机独立树/Playwright headless；06强阻塞保留原树且不计通过，先完成16→20→21，再对可验范围执行24并准确报告06/正式依赖阻塞，不能宣称01–24全量完成。主控已在c67本机重跑下述四个旧测试，仍4F/6.90秒，工件`runtime/connectivity-acceptance/24-stale-tests-current-baseline.xml`；均落在已列04合同不一致处，未改产品或测试，不算16新增回归。24按下文已授权的四个具名测试精准更新，不能删用例或放宽跨群/合并数量语义。

16必要相邻另暴露既有`tests/test_workbench_shared_controls.py::test_sale_reservation_uses_final_action_key_and_validated_snapshot_before_queue`；主控在未改产品的c67独立复现1F/1.38秒，`runtime/connectivity-acceptance/24-sale-shared-baseline.xml`。该旧Backend没有10已验收的独立写权限/权威回执信息，当前未产生reservation。主控已复核10真实合同及ignored `runtime/24-direct-preparation-followup.md`的具体hunk，批准24开工后仅该测试内包装现有query/execute，补同scope/商户/群/商品版本/source的独立sale_permission及实际执行后同动作/attempt的权威effect回执，保留真实合成库存扣减和全部reservation断言，增加confirmed/association/仅一次execute核对。不能全局更改Backend、把断言改零、删除阳性或放宽产品权限；相邻超量负向及10具名权限/回执接缝须复验。这仍是旧夹具兼容，不计16回归或24已经通过。

主控准备，尚未授锁、创建票树或指定开工SHA。沿用Run `run_9a35a14b3d78`、唯一集成分支及总PR #10。01–23本方所需代码必须全部独立验收、串行集成、必要接缝通过及push精确读回，才指定唯一拟交付源码。前票正式提供方/权限/覆盖缺项继续保留，不以一份缺项清单代替本票应该完成的隔离成功路径。

21最终274验收另定位第六项继承fixture：`tests/test_workbench_connectivity_runtime.py::test_connected_full_runtime_runs_scrm_batch_maintenance_and_notification_once` 的patrol missing仍只期待roster，20后真实缺项还含posting_product_evidence。主控同274整轮42P/1F，以及70de固定archive该节点1F/6.40秒独立确认同错；两版测试文件零差异，原日志分别保留。批准24仅该节点精确改为两个实际缺项，保留后台运行、一次通知、断连/恢复及全部后续断言；不得删除用例、恢复缺项默认true或扩产品锁。它与前述五项具名兼容合计六项，实际修改后必须完整执行此节点，后续若有具体失败再定位，不能机械继续放宽。

读取根AGENTS/GLOSSARY、父spec全部T01–T20、issues/24与25、CI决定、各票最终主控验收、program-status和external-dependencies。主控忽略准备为 `runtime/24-local-preparation.md`、`runtime/frontier-after-08.md`、`runtime/24-upgrade-preflight.md`；它们是各自固定旧版的准备，实际测试nodeid、产品与资源hash必须在开工SHA重核。

## 实施与整票范围

复用现有wecom_workbench、标准full工厂、真实TradeRecognizer/目录、持久SCRM回调/outbox、connected API和16交付的具名headless Chrome浏览器助手。外部模型/平台/消息/通知仅用具名合成提供方，正常链必须真正执行其边界并捕获回执；不预造完成动作、直接INSERT业务结果、换服务或给缺项补默认true。

预准新增 `tests/test_workbench_connectivity_release.py`，用于现有各票无法表达的少量跨模块组合、同版启动及带数据升级/回退接缝。精确相邻测试只在最终实际diff/失败定位后由主控列出，不预授全tests目录。说明与交付记录限本票 `evidence/24-full-regression-release.md`、`evidence/24-capability-matrix.md`、`evidence/25-live-acceptance-template.md` 及必要 `docs/integrations.md` 索引/版本边界。

本票不预授产品文件锁。发现具体产品失败交主控按原owner及完整范围返工，验收相应修正再重锁拟交付版本；不把失败改成外部缺项，不以24名义重构调度、权限、存储或通道。确需独立演练脚本时先交主控具名路径和最小必要性，顶部USER_CONFIG，路径/版本/端口/并发/限制/dry-run均显式、CLI覆盖，默认不碰受管实例。

## 固定版本与必要矩阵

1. 在干净票树或固定git archive中记录完整SHA、前后端资源hash、SCRM源码及实际适配器/入口/依赖。若使用deploy构建清单，核它实际包含的组件；中台manifest不能代表SCRM发布。全部临时目录/端口显式独立，保护19483/19484/18082/18079、原Desktop脏树及在用数据/凭据。
2. T01–T03/T18：标准full真实运行与心跳；页面配置/保存/启用/版本冲突；单独缺模型/目录/货盘/订单/名册/native/通知时准确阻塞相关能力，其它独立模块继续工作。参数实际消费与重启持久性须有公开正常行为，不只检查JSON或按钮。
3. T04–T08：四层暂停恢复与no_response直接恢复；实际SCRM新求购、人工条件/剩余量、卖货/可信图片、原帖/claim/shipment、07查询三态/来源/原链接、09会员和10报售同动作execute→unknown→inspect。重复、旧epoch/进程起点、晚到/恢复来源不补发；消息未发证明不能授权平台写重试。
4. T09–T15：首查、普通跟进、同日到货、跨日建议、新卖家、逐群巡检/整改、公告/单商户@均按各自参数/开关/用途触发。保留最多三件的首次计划前选择与计划后不换帖；晚到回复/成员/路由/证据/文案变化送前再核；普通文字、单@、quote及同条组合分别观察实际载荷，不推定等价。unknown/部分成功/中断跨重启不补发整批，人工消息不被自动静默误伤。
5. T16–T17：独立SCRM正常图文/原引用/草稿/partial或unknown及断连仅入站；11正常业务实际生成链接→独立外部合成认证交接→普通买家页按实际本人权限重查，保留合法转发/原条件；22站内待办和飞书合成token/message边界/四态/有限回执。管理员会话、浏览器手填header和API受理均不冒充本人认证或真人可见。
6. T18：同一标准启动入口下各已接通模块真正运行，选必要双轮询/编排并发、同动作一次、配置/账本/原帖/audit/去重/unknown持久化组合。旧版每票数量不累加为本版数量，历史通过不覆盖共享代码变化后的失败。
7. T19：按 `runtime/24-upgrade-preflight.md` 在非空合成数据副本中实际旧版→最终版→旧版→最终版。逐组件数据库一致备份与前后核对；回退继续用升级后的同一副本，不恢复旧快照、删新kind或建空库。旧事件与unknown无新execute/send，新记录回到最终版仍完整。现有受管工具只在完整合成fixture上验证端口占用/缺库/scope/回调不符失败；不对真实配置运行。

持久化准备补充已经Sol核对，仍不启动24：标准connected企微最小装配至少有trade、management及SCRM customer_service三个实际数据库。SCRM原消息、source outbox、普通outbound、native/manual独立占位及operation状态共用第三库；既有state_backup只处理两个中台库且extra_files拒绝DB，不能据此声称全组件备份。24在本票单一测试文件内，使用各写者停止后的SQLite一致快照及公开组件生成的非空历史补齐第三库与显式合成配置文件；不扩产品或修改scratch备份工具。registry、个微及加人/客户池仅按实际装配启用范围列入或明确排除。

旧main eca工厂没有trade_adapters/runtime_profile或buyer_credential_reader，须用各版真实签名和Settings/具名合成端点标准启动；不要传新版kwargs、预建service或默认simulation替代跨版装配。既有WeComWorkbenchCase的实际trade文件不在默认data_dir下，且禁执行/发送，不能冒称已有非空native/manual/operation历史。需要的新版记录由新版正常操作形成，跨旧版保留；允许且有据的启动元数据变化单列，原来源、动作、attempt/合同和unknown防重不得被笼统忽略。固定0db事实补充见主控ignored runtime/24-persistence-contract-check.md，开工按最终SHA重核，不计任何测试通过。

13新增持久化的具名覆盖已在f31固定版只读核对，24仍未开工：在同一非空三库旧→新→旧→新序列中，新版经正常connected定向预览/提交分别形成submitted和unknown。第三库须保留 `manual_group_targeted(request_id, action_json, receipt_json)`；management实体kind为 `manual_wecom_group_send`，JSON业务kind为 `targeted_group_message`、receipt.channel为 `wecom_manual_targeted`。逐键保留route、request、merchant/member/membership、target_epoch、target_revision/五字段target_proof、原正文及有限回执；unknown在中台是 `status=pending_review` 且 `receipt.status=unknown`，不误断言顶层unknown。不能直接INSERT已完成结果，纯GET不得创建缺失的发送表。

回退旧eca时沿升级后的原三个路径运行其真实工厂/旧公开页面并逐键核对新表/JSON保留；旧版没有13定向实现、group_sends为空及机器端点不存在属旧版实际行为，不调用不存在的新API，不以不展示新记录认定丢失。再次进入新版撤两端target reader和SCRM verifier后，按原request GET读回两种回执；保留合成专用机器认证开关/key，原native及机器POST计数不增加，不为读历史重查商户或恢复当前reader。`SCRM_TRADE_INBOX_LOCAL_READ_ONLY=1`会连13机器GET一起拒绝，不能用它代替GET-only证明。各版独立导入环境，不让sys.modules缓存造成混版；SCRM沿真实ensure_database/Handler装配，不启动其全量桌面/后台worker。最终实际装配若有新增持久对象，再按最终SHA补核，不据本次准备增加通过数量或扩产品锁。

各组按最终diff选必要代表，不无理由重跑全部旧大矩阵；每种业务的正常公开成功和其关键故障必须有证据。跨运输入口、不同native语义或不同权威来源不能因共享helper就省掉独立目标/来源保护。

09相邻矩阵发现以下4项旧测试在固定开工d9bf611与09候选均同错，尚未修正，不计通过。24须按04已验收合同精确兼容，不能删除用例、恢复跨群共事项或去掉显式合并数量：

- `tests/test_trade_reply_routing.py::ReplyRoutingTests::test_current_batch_routes_cross_group_and_private_replies_without_changing_origin`：旧预期跨群共1项，当前按群2项。
- `tests/test_trade_reply_routing.py::ReplyRoutingTests::test_group_revision_routes_to_current_batch_and_preserves_original_group`：旧跨群修原项数量预期7，原项正确仍5。
- `tests/test_workbench_runtime.py::WorkbenchRuntimeTests::test_group_pause_does_not_block_shared_demand_in_another_authorized_group`：旧helper预期共享单需求，当前按群2项。
- `tests/test_workbench_runtime.py::WorkbenchRuntimeTests::test_split_merge_preserves_quantity_sources_and_checks_every_source_version`：旧合并缺显式quantity，当前应拒绝。依据见09作者证据及 `09-sol-acceptance.md`；只授权上述具名测试的准确合同兼容，不扩到其它产品/测试。

## 同版实际浏览器

工作台集中验证正常登录、设置/真实状态、参数/冲突、四层控制及自动暂停直接恢复、原帖/事项/规则/动作/通知；买家使用独立本人认证上下文与实际生成链接，SCRM另用其原会话图文界面。可共享同一拟交付字节与合成场景，不能用Node假DOM替代实际浏览器，也不机械重复创建19套服务。

新浏览器用例使用`tests/workbench_browser.py`及主控批准的`CONNECTIVITY_RELEASE_BROWSER=1`，既有仅支持Orca的旧用例只读保留、列为该入口未执行；需要的同版公开场景在本票headless页面中实际验证，不创建Orca兼容shim。随机回环、后台页、不focus，finally关自建页/服务并核清理。不操作用户已有页或原服务。保留页面/动作回执/必要截图，记录各次实际passed/failed/errors/skipped而非只引用早期B01–B23。

07/08最终入口必须纳入：07原链接/实际查询主体范围/来源/不可变历史；08 POST复合revision、GET零证据源读取、已接受待处理及processed未知认领缺口、旧route/epoch、claim≠shipment与负向历史。08事件静态授权另保留消息/catalog/member独立key及仅server sandbox同key合成回投的阳性，不能沿用已更名的independent_sale_evidence nodeid。

## 准确交付及边界

逐能力表记录源码/资产身份、正常入口、配置实际消费、已实现、本环境依赖配置、当前启用范围、实际隔离结果与证据、正式缺项和真实效果状态。区分blocked/未测/passed/failed/skipped/cancelled，不把关闭当未实现、不把已实现当已开启、不把合成回执当正式效果。

CI按用户明确决定豁免，不查询/触发/重跑/等待，未执行不计通过；提交带 `[skip ci]`。只票分支commit/push，完整基线/产品/交付SHA、精确远端读回、真实测试分列与首次失败/修正交主控；主控独立审查、必要集成接缝及push读回后给最终交付事实。

25模板按普通文字、单@、quote、同条组合、平台写分别列新合法源→判定→动作→有限原始通道回执→独立接收方/平台效果读回，并列真实依赖最小材料。模板不是授权，不合main、不更新受管实例、不启真实规则、不读正式凭据/库，不调用真实模型/平台/飞书或群。原工单正式外缺未解决时，准确交付本方隔离结果和未就绪清单，不能宣称01–24全部正式完成或全开。
