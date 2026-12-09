08：明确独立广告分流、S06独立双段整改与正常交流零新增外发

你是本批Terra执行者，唯一Sol已确定本单需求、最小方法和授权。只实施08，不派其他Worker，不改默认Codex的model／effort／provider或全局配置。遇到方法、路径、旧安全断言或事实来源冲突，先向本次Sol报告，不自行扩大范围或降低门槛。

## 准确基线、归属与唯一交付

- 正式仓库 `reterwang/12081208`，repo ID `1478760815`，保留原origin `https://github.com/reterwang/automated-group-operations.git` 和原项目登记。唯一PR <https://github.com/reterwang/12081208/pull/13>，总分支 `codex/group-reply-configuration-01-03` 仅Sol更新。
- 本单唯一基线为完整 **`29e83dfd7067dbc7bed9b880a382c7db2544ee27`**，直接父为 `25d0f7bc35ac835a54facbd7813712b672a397c8` 与06源交付 `752b4671bb1fe569a3b19c8405a810be4364f810`，tree为 `4af7a6557d11945836b3207d57de77c85798ff6c`；包含01–06已签收成果及05最小安全返工。不是移动main、分支名称或旧GitHub合成对象，不跟随新head，不从控制机未提交目录补源码。
- Sol已独立读取准确总分支push [48140115703](https://github.com/reterwang/12081208/actions/runs/48140115703) attempt1的run、四job及完整ZIP，completed/success。Ubuntu／Windows workbench各955 passed，core各1368 passed／1 skipped，均0 failed／cancelled；四片均检出完整29e83df，完整四根和原互补-k／矩阵不缩减。core skip按准确源码及环境归因为未设AUTOLOOP_TEST_REPO真实队列条件，-q仅给汇总，不算已执行。准确head的pull_request run数为0，PR open／未merged／mergeable=false／dirty，实时main仍为 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`；PR API旧base.sha不是新基线，不修main冲突或用旧merge ref代证。
- asus16自身合法后台已仅取完整29e83df成功，核对父链／tree／协调差量及原源工作树／全部本地引用不变；同机setup仍ready且repoId为 `e085d02f-93c7-4f19-9a1f-d49b1c727ac7`。由Orca创建新独立顶层工作树、setup skip。写入前自己重新核对机器／用户／实际Run／HEAD／干净状态、固定工具链与后台Git可读和独立分支dry-run push；缺项即停，不复制凭据或改用户配置。
- 06本单离线签收、准确集成完整CI及asus16自身可取性已由Sol分别核实通过，06整单锁已释放，仅08取得巡检／配置／UI／协议整单共享写锁。07因真实未引用认领语境及确无引用方法缺项blocked-before-start，没有Task／Dispatch；08无07硬依赖，获准先行，但不能顺带做07或放宽14依赖。
- 完整读取 `.scratch/group-reply-configuration/issues/08-advertisement-reminder.md`、`.scratch/group-reply-configuration/spec.md` 和 `.scratch/group-reply-configuration/reply-plan-contract.md`。本派单和continuation-plan的最新授权覆盖旧候选laptop32／本轮不派等时点；保留当前合同中04变量、05首查声明门禁与06合并／旧指纹语义，不用旧文档覆盖现有实现。
- 独立分支 `codex/group-reply-08-advertisement` 提交、自测、非force推送供Sol按完整SHA获取。不开第二PR、不推总分支／main、不合并／部署、不自行开始10。worker_done不等于Sol签收。

## Sol确定的最小方法与行为

1. **明确分类而非旧桶改名。** 新S06场景／确定违规reason统一为 `independent_advertisement`，分类器增加同名明确类别；独立广告／引流须有原文内连续、非空、至多256字的证据摘录，并符合当前获授权交易群既有“禁止无关广告／引流”的固定规则。只在现有巡检适用范围、当前原路由／商户身份及原生来源核验内判定；文案开关、模板、模型一句分类或“有链接”本身不补群规／授权证据。不新建逐群群规库、不新增外部取数。商品帖夹带引流仍是S04，不把S04或普通商品介绍／正常商品链接当作独立广告。
2. **正常交流与旧桶新事件明确分开。** 用单一明确类别及reason `normal_communication` 表示议价、正常交易交流、售后求助及普通聊天，已确认这类新事件不构成本期违规、不产生整改或新增有效违规计数，但保留原文、判定及既有后台／人工处理。不能把所有非商品归入该类；模糊、混杂或证据不足仍待核。旧分类器返回的混合 `non_trade` 对新事件记 `review / legacy_non_trade_unresolved`，不直接升级S06、不新增计数／提醒；这是兼容待核而非自动完成分流。此分支只处理实际旧桶结果，不把已确认S03／S04命中改造成旧桶。既有历史non_trade记录／旧unknown不迁移、不重算、不补发。
3. **避免排除违规后新增普通回复。** `TradeService._process_batch` 旧违规过滤会令重新归类的正常交流进入recognizer，`clarify/customer_service` 可触发普通外发。复用 `posting.check_for_intake(event)` 的同一持久判定，在逐意图循环、`_intent`调用前，若当前批次含本单精确 `normal_communication` 或 `legacy_non_trade_unresolved` 判定，将这两个回复意图转入既有人工事项（分别沿用 `clarify`／`customer_service_review`）并记录逐意图review_required回执；不能调用客服后再丢消息，不能留下waiting澄清或asked／answer假成功审计。不把所有allowed、review或全部群消息禁掉，不整批return，不以模型可选source_message_ids认定回复无关。混批独立buy／revise／cancel／complete／sell／sold与原后台业务和认领证据仍走原资格，不丢求购。保留现有人工decide／纠正recognition／双版本核对；resume、continue或corrected_by不是豁免新外发的授权。非巡检／原有无此判定的普通客服路径不变，重复／重启不重复建事项或提交消息。
4. **S06配置是新能力，双段默认关闭。** 在原配置实体增加独立S06的两开关、两正文、通用／精确四维单群继承、备用值、变量、可信系统字段、有效来源及版本；默认引用关／艾特关，不改旧值，不在GET写迁移、不打开巡检／群／发送开关。S06默认备用文案须是独立广告／引流提示，不沿用商品帖缺字段说明。沿用原角色／CSRF／双版本CAS／草稿冲突／审计、共享渲染器，普通@和变量内花括号仍一次纯文字，可信名称缺失不拿ID／昵称猜补。S06登记 `{违规类型}`，其余字段仍取既有可信来源。
5. **同次入站冻结并完整消费。** 保留旧reply_plan／promotion_reply_plan合同，在同次stage补S06所需快照；判定只选同次冻结的S06计划，保存只影响后续新事件。不要只把S06塞入PUBLICATION_VIOLATIONS：商品发布类型仍与可配置整改类型区分，补齐_context／preview／stage／_check／_reminder_source、Local筛选和读回接缝。S06必须走独立配置计划，版本0或配置异常不能回退旧S03固定正文／generic messenger。两开先引用此原消息再单独原生艾特其已核实原作者，仅引用／仅艾特／全关四组合准确；关闭段不渲染，任一启用段缺值／非法／空白或最终正文限制失败整组不发，具体原因可读，后台证据／事项／计数照常。
6. **一原消息一身份／一次计数。** 复用06单record、issue、posting-reminder身份及多命中元数据，不按reason另建计数／第二轮提醒。独立广告不是商品，不能进入正常商品收录、货源或推荐；正常交流也不能因allowed被视作商品。重入、刷新、重启、配置热保存及未来补艾特不重复计数／提交，不重写或补发历史动作。S03／S04独立配置、稳定合并顺序／最终长度、原有单命中兼容、05安全修复和原资格保持。
7. **native及真实Local→SCRM两路都接通。** 普通native仍使用WeComGroupOutbound逐段持久化及原动作键`:quote/:mention`，不改成普通群消息。Local与SCRM继续沿用既有端点 `/v1/channel/wecom-test-purchase-quote`、用途准确字面值 `posting_publication_correction` 及 `text/quote_enabled/mention_enabled/mention_text`，只为明确S06增加reason白名单；新S06必须携带完整配置形状，不接受缺字段后回退旧固定文案。三处白名单、SCRM配置正文／echo证据读回要一起补，不能仅放宽请求。保留S03／S04旧请求形状／指纹及旧持久记录，新增reason和新配置形状进入原指纹；裸reason=non_trade与未知reason始终拒绝。确需新协议字段或改变purpose先报告Sol。
8. **安全守卫与结果层次不变。** 每段提交前仍核验精确四维路由、原帖／原作者、原生来源、成员、租约／客户端、时效、激活／暂停和既有权限。原引用不明／失败停止艾特，只有原同次有界精确echo可继续，inspect／刷新／重启不续发、不放宽期限。不改SCRM原始引用解析或裸1→unavailable保护、不改CLAIM_TEXT／未引用认领／引用目标资格、不新增错引类型；新增分类枚举在引用目标判断中不能被当商品，沿用现有保守非商品分支，证据不足仍待核。07维持暂挂。record／action／state／详情／UI显示S06原文判据、范围／来源版本、冻结双正文、原消息／作者、缺项及双段结果。配置关闭不是未知，submitted、本机echo与收件可见严格分开。

## 允许路径、旧测试决定与停止条件

- 必要生产接缝：`middle_platform/posting_compliance.py`、`middle_platform/wecom_reply_configuration.py`、`middle_platform/wecom_reply_template.py`、`middle_platform/web/workbench/admin.js`、`middle_platform/web/workbench/app.js`、`middle_platform/business.py`（只限上文逐意图防新增普通回复）、`.scratch/workbench-main-switch/local_reply_backend.py`、`.scratch/workbench-main-switch/local_posting_remediation.py`、`integrations/scrm106/scrm_wecom_test_quote.py`。
- 有明确本单因果时允许最小修改：`middle_platform/wecom_group_outbound.py`、`middle_platform/workbench_runtime.py`、`middle_platform/workbench_api.py`、`middle_platform/workbench_bridge.py`、`middle_platform/workbench_remote.py`、`middle_platform/group_product_posts.py`、`.scratch/workbench-main-switch/main_backend.py`及既有页面样式。优先原样复用，不重构首查／认领／业务资格，不改raw入站桥接或用户部署配置。
- 对应 `tests/` 和两scratch目录内现有测试、本08工单准确交付Comments、共享合同08增量可改；需要新增测试放对应既有测试文件。独立脚本近顶部保留USER_CONFIG及CLI覆盖。不得改其他工单／协调计划／CI工作流或测试根、依赖版本、持久Git／模型／用户配置。Sol负责全局状态。
- 已确认与08范围冲突的旧断言允许最小调整：`tests/test_group_posting_compliance.py` 中原广告fixture／reason归旧non_trade的断言改为明确S06，旧generic默认发送不得代证S06；涉及默认发送的原安全场景应显式启用S06并走真实native消费者，保留原暂停／恢复／身份／去重／重启／零非法调用断言。原11029普通通道纵测不能代替新S06真实11068／11069纵向，应保留通道安全覆盖或另补真正整改执行器。
- `.scratch/workbench-main-switch/test_local_patrol.py` 的“大家晚上吃什么”旧违规用例改为正常交流无整改／无新增计数／无新增外发，保留后台处理断言；合成分类fixture分别输出明确广告／正常交流，不用将所有非商品fixture升级S06。`tests/test_scrm_wecom_test_correction.py` 裸reason=non_trade拒绝、未知reason／坏形状／原作者／控制字符／长度／零非法调用全部保留。其他既有测试冲突修改前报告最小因果，不删门禁、不搬走原场景断言；既有生产3秒／100ms有界等待与轮询、50ms／1ms测试覆盖值及echo旧断言均不改。
- 方法、路径、真实事实来源、机器／身份／权限或旧合同不符时停在该决策处向Sol报告，不换机器、身份或模型，不降级成半单闭环。不启动工作台／SCRM／定时器、不碰真实聊天／货盘／工作簿／运行库／凭据或群开关。无合main、部署、重启、真实外发、历史补发或13人工补艾特授权；14不能替本单补消费者接线。

## 工具与完整离线验收

asus16固定Python `C:/Users/Administrator/AppData/Local/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe` 为3.12.13，requirements-dev固定版本／pip check已通过；Node `C:/Users/Administrator/AppData/Local/OrcaDevTools/node-v24.22.3-win-x64/node.exe` 为24.22.3。开工重核后用绝对工具路径，仅测试进程临时前置Node PATH；不用默认Python3.13／Node20、不安装全局依赖。默认Codex实际provider可用，不因OpenAI login status未登录改provider或复制凭据。

先补纵向行为测试，再完整运行以下三组和必要专项；22个独立测试文件和2个完整目录已在准确29e83df核实存在，不静默缩范围。最终源码调整后重新完整跑三组，不以末次小专项代替最终完整验收。

```text
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_workbench_wecom_group_replies.py tests/test_configured_patrol_outbound.py tests/test_workbench_posting_counts_ui.py tests/test_workbench_remote.py --tb=short -ra
python -m pytest -q tests/test_group_posting_compliance.py tests/test_trade_group_patrol.py tests/test_posting_publication.py tests/test_wecom_workbench_ingress.py tests/test_wecom_patrol_native_contract.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_purchase_quote_mention.py tests/test_trade_business.py --tb=short -ra
python -m pytest -q tests/test_group_message_supplies.py tests/test_workbench_group_product_evidence.py tests/test_workbench_group_product_posts.py tests/test_workbench_group_csv_inventory.py tests/test_workbench_wecom_new_seller.py .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

新增至少覆盖：明确独立广告与S04商品夹带／正常商品介绍／链接的对照；议价／交易交流／售后求助／普通聊天无违规计数；旧non_trade新事件待核及旧持久记录不变；S06默认关闭与四组合、独立继承／变量／权限／CAS／预览一致；入站后热保存仍旧快照、缺值整组不发／关闭缺值不误阻；一次原消息计数／重复／重启；原帖／原作者／无通用fallback；quote unknown停后段与完整持久读回。

**两条真实离线纵向都必需，不只手写回执。** 使用合成原生入站、名单／路由／授权、SQLite及配置API，真实Local装配→真实WeComTestPostingCorrectionExecutor→SQLite→state／详情／Node UI，仅在最底层原生命令禁网替身，贯通S06四组合及非法来源零命令；普通native独立贯通真实分段账本。分类器可用按原文证据的确定性替身，不真实调用模型或业务接口。

**普通回复防扩大发送不能靠关闭开关代证。** 新回归在离线Messenger下显式启用 `send_enabled`、`reply_planning_enabled`，正常交流判定后即便recognizer给低风险clarify／客服且客服可安全auto_send，也必须无新消息／无waiting澄清／无asked或answer假成功审计，既有人工事项及逐意图回执可见；混批独立求购仍处理，重复／重启／人工纠正不能绕过。另验证非巡检普通客服路径不变、广告不入货源、07引用／认领及05／06保护仍在。不得读真实数据或实际发送。

## 提交与回报

保留准确29e83df祖先，完成自测后非force推送独立分支，并用ls-remote及按完整SHA仅取对象复核，结束干净。若缺Git作者元数据，本次仅可用单命令 `git -c user.name="Orca Worker asus16" -c user.email="orca-worker-asus16@users.noreply.invalid" commit -F <本机UTF-8说明文件>` 记录透明Worker元数据；不写永久Git配置、不换远端认证、不改已有历史。

按实际本次Task／Dispatch回报worker_done：机器／用户、实际Run／Task／Dispatch、基线／完整交付SHA、分支／远端可取性、精确文件差量、实际命令和每组passed／failed／skipped／cancelled、真实离线纵向与防新增外发证据、未接入／未验项和禁区未触碰。测试成功不等于Sol签收或真实收件可见；Sol独立验收、接回同一PR并核新准确head完整CI及自身可取性之后才释放下一单。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
