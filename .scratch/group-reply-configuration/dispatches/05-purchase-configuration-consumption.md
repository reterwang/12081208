05：求购首查 S01／S02 消费统一范围、变量与四种消息组合

你是本批 Terra 执行者，Sol 已确定范围与方法。只实施本单，不派其他 Worker，不改默认模型／effort／provider或用户配置，不写总PR分支。需要超出下面路径、改变产品决定、增加外部取数或新首查模板设计时，停在该决策处向本次Sol报告。

## 准确起点与资料

- 正式仓库 `reterwang/12081208`，repo ID `1478760815`；保留原 origin `https://github.com/reterwang/automated-group-operations.git`，它仍重定向同仓。
- 本单唯一允许起点为完整 `2aebaac5dd6105eae9b7b732c87fda9a559ad932`，包含01–03、04交付 `374f87abe471bf1adae864f7b39e1514f1e82171`及04最小echo测试稳定化，不是移动main或GitHub合成merge ref。Sol只有在此准确head必要CI门槛通过、目标机自身核实可取后才会派本单；若收到时HEAD不符或工作树不干净，立即报告，禁止自行换基线。
- 由Orca创建laptop32独立顶层工作树、setup skip。写入前核对真实身份、HEAD、干净状态及后台远端权限。不同步控制机未提交文件、凭据、工作簿、聊天或货盘。
- 完整读取 `.scratch/group-reply-configuration/issues/05-purchase-configuration-consumption.md`、`.scratch/group-reply-configuration/spec.md`、`.scratch/group-reply-configuration/reply-plan-contract.md`；本自足派单和 `.scratch/group-reply-configuration/continuation-plan.md` 的最新授权覆盖旧“候选asus16／本轮不派04+／PR尚未创建”等历史时点，不改变产品需求。
- 唯一PR <https://github.com/reterwang/12081208/pull/13>；你在独立 `codex/` 分支提交并推送供Sol获取，不更新 `codex/group-reply-configuration-01-03`，不开第二个PR、不合main、不部署。04已离线签收，只提供S03完整行为与其他场景可复用目录／接口，不能假定S01/S02已接通。
- 2026-12-08 23:50 +08:00，Sol已独立读回准确2aeb总分支push [48095153778](https://github.com/reterwang/12081208/actions/runs/48095153778) 的四片完整日志：Ubuntu／Windows的workbench各921 passed、core各1329 passed／1 skipped，全部0 failed／0 cancelled；完整四个测试根均保持。core各一skip是未设置 `AUTOLOOP_TEST_REPO` 的真实外部队列条件，不作已执行。laptop32自身合法后台已无交互核实远端总分支、PR head和按完整SHA fetch可取，原04整单写锁现已释放给本单；当前没有其他共享写入Worker。PR仍open、未merged、与移动main冲突且无当前head的pull_request工作流，本单只接实际已通过的准确push矩阵，不处理main冲突或代算旧merge ref。

## 目标与工程方法

把现有首查有货／无货的实际业务、CSV／群货源、LocalSampleRules及真实Excel装配统一接入现有有效配置。S01与S02各自支持通用／完整四维单群、逐项继承／本群备用值、引用与艾特两份正文及独立开关、四组合、预览、入站／首次预留时冻结、分段持久回执、state／详情／前端读回。固定文字与04文字变量共用同一渲染器，不另建配置库、替换器、发送器、权限或重试体系。

沿用旧逐群显式正文、原全局继承、可选艾特和兼容默认文案，不重置旧设置或自动扩大外发。旧 `matched_text`／`empty_text`／`purchase_reply_mention` 只能做最小兼容映射，不能读请求就迁移改库；新有效设置需要明确来源、版本与双版本CAS，沿用角色／CSRF／审计／冲突草稿保护。这里是接通既有配置和消息组合，不是在设计新“首查文案”或首查专属模板系统；任何未确认的新文案承诺均不增加。

## 必须贯通的路径

1. **通用非test实际首查**：当前 `middle_platform/wecom_group_replies.py` 的matched仍以最多三个商品帖作为引用目标，05须按已确认S01/S02规格使用原求购消息，原生艾特该求购者；匹配商品证据／现有兼容结果内容仍可保留，不凭本单扩成新推荐语义。
2. **CSV／群货源及LocalSampleRules／FreshPurchaseRunner**：保持各自来源和安全声明，通过API／UI配置和预览至实际消费者；不能只改通用入口或另一个样本入口便宣称全部接通。
3. **真实Excel装配**：`.scratch/local-excel-mock-data/excel_inventory.py` 的 `ExcelSupplyRules._test_reply_preview` 当前完全重写正文并写死 `native_quote`，绕过有效正文与可选艾特，须实接统一配置／四组合／04变量。保留Excel完整覆盖、SKU／版本／hash及模拟货源声明，不读协调机真实工作簿，用临时合成XLSX证明整条API→实际Excel消费者→实际SCRM协议替身→持久结果→前端读回。
4. **真实SCRM合同**：原首查协议只有 `mention_author`，不能只放宽工作台替身。最小扩展以携带启用段、独立正文及冻结目标，保留旧请求指纹／已存结果、原帖／原作者、时效／机器租约、原生11068／11069、逐段占位与有限echo检查。引用unknown停止后段，只读inspect不续发；仅艾特不依赖主动关闭的引用段。

## 必须保持的行为边界

- 两个结果分别四组合；引用原求购、艾特原求购者稳定身份，正文里的名字／普通@／变量内容不能改变原生目标、路由或拟引用原文。
- 先完成继承再检查启用段，复用04非递归单次纯文字渲染和可信系统数据规则；无事件预览的系统字段为待事件而非永久缺值。关闭段保留备用值不渲染；任一启用段缺值／无效／最终空白／控制字符／超过2000字，则整次两段都不发。
- **业务判定与回复计划分开**：全关或正文阻塞仍完成已核实的匹配与后台事项。现有若用 `preview=None` 转成unknown，不能沿用这个机制表达配置关闭／缺值，也不能把真实货源unknown转成empty或套无货正文。具体原因要读回。
- 等待、当前生效条件／剩余量、完整货源覆盖、真人有效回复跳过、取消／暂停／过期、精确路由／成员、工作时窗、启用代次／历史截止、首查新鲜度均保持。首查文案新鲜度约束不得误阻到货等其他场景。样本标识和已核验结果安全约束不因变量可用而放宽；没有可信名称不得用ID／回调昵称伪造。
- 保存无需重启，只影响后续新触发。旧消息、旧单引用请求、已预留动作、queued／unknown保留原开关／正文／版本／来源和身份，不迟补艾特、不重建动作、不续发引用或后段。保留幂等／并发／中断／重启保护及unknown／accepted／提交／echo／收件可见的证据层次。
- 不新增跨群查货、主动追问、新卖家实际消费、到货／变化跟进裁决、人工补艾特或其他工单业务；不开任何真实群／新场景开关。遇到共享接缝的必要重构仍以最小实现为准。

## 允许修改路径（本单独占共享写锁）

- `middle_platform/wecom_reply_configuration.py`、`middle_platform/wecom_reply_template.py`、`middle_platform/wecom_inventory_reply.py`、`middle_platform/wecom_group_rules.py`、`middle_platform/wecom_group_replies.py`、`middle_platform/wecom_test_purchase_quote.py`、`middle_platform/wecom_group_outbound.py`。
- `middle_platform/web/workbench/admin.js`、`middle_platform/web/workbench/app.js`，必要的现有样式；`middle_platform/workbench_runtime.py`、`middle_platform/workbench_api.py`、`middle_platform/workbench_bridge.py`、`middle_platform/workbench_remote.py`的本单配置／预览／读回接缝。
- `integrations/scrm106/scrm_wecom_test_quote.py`、`integrations/scrm106/scrm_wecom_quote_mention.py`；`.scratch/workbench-main-switch/sample_inventory.py`、`.scratch/workbench-main-switch/local_reply_backend.py`；`.scratch/local-excel-mock-data/excel_inventory.py`、`.scratch/local-excel-mock-data/excel_reply_backend.py`。仅确实必要的装配可改 `middle_platform/business.py`、`.scratch/workbench-main-switch/main_backend.py`，不得改变其他业务。
- 对应行为的 `tests/`、`.scratch/workbench-main-switch/test_*.py`、`.scratch/local-excel-mock-data/test_*.py`；05工单的准确交付Comments、共享合同05扩展。遵守各目录AGENTS；独立脚本若需改动保留近顶部USER_CONFIG和CLI覆盖，不加无关脚本。
- 不改其他正式工单、协调状态／计划、工作流矩阵或测试根；Sol负责回写。范围外确需修改先报告具体路径和因果。

## 工具与离线验收

laptop32自身已有Python `C:/Users/admin/AppData/Local/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe` 为3.12.13，requirements-dev固定版本及pip check已通过；Node `C:/Users/admin/AppData/Local/OrcaDevTools/node-v24.22.3-win-x64/node.exe` 为24.22.3。Worker在自己的实际上下文复核并使用上述绝对路径，只在测试进程前置Node PATH，不改全局配置／依赖。默认python为3.13.17，不可误用。默认Codex实际调用已通过，不因OpenAI login status显示未登录而切provider或复制凭据。

所有测试只用临时合成事件、数据、CSV／XLSX和禁网协议替身，不读实际货盘或聊天、不启动工作台／SCRM／调度器。先补行为回归再运行下列三组及必要专项，不删测试、不缩小目录覆盖；实际不存在的文件如实报告：

```text
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_workbench_wecom_reply.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_wecom_group_replies.py tests/test_wecom_inventory_reply.py --tb=short -ra
python -m pytest -q tests/test_wecom_purchase_quote_mention.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_wecom_test_purchase_quote.py tests/test_configured_patrol_outbound.py --tb=short -ra
python -m pytest -q .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

新增覆盖至少包括：各实际入口的matched／empty×四组合；API／UI双版本／权限／来源／恢复备用值；04变量继承、缺可信值整组不发且后台判定保留；CSV和真实Excel装配分别协议与读回；保存后新触发热生效／旧单引用和unknown原快照不变；暂停／真人回复／过期／unknown保持；S03既有变量和新卖家／到货资格不回归。不要以照抄实现的测试或只测解析器代替整条实际装配。

04独立验收和旧d17完整CI曾暴露一个**既有**50ms真实单调时钟敏感的echo租约变化用例；准确旧基线也可失败。当前准确2aeb已仅在两个测试函数中用随sleep推进的局部受控时钟修正，生产期限、真实echo写库、原断言及deadline／late-echo／unknown保护不变；旧失败记录仍保留。若此单再次遇到失败，保留真实结果和诊断，不放宽生产期限或让unknown续发，不为全绿删断言；需要修改既有测试先向Sol报告最小原因／计划。

## 交付与停止条件

独立分支提交、自测、推送供Sol取得完整SHA，核对远端可取性和干净状态；不需要创建PR。最终回报本单、实际机器、Run／Task／Dispatch、基线与交付完整SHA、分支、精确路径与统计、实际命令和passed／failed／skipped／cancelled、仍未接入／未验项及未触碰运行实例事实。按Orca指引worker_done；worker_done不是Sol签收，不自行开始06。

身份、Git、基线、范围、依赖、写锁、真实数据或不明确产品语义阻塞时如实回报，不换机器／身份／模型、不重派或隐式降级。全场景组合留14，但本单自身所有实际消费者不能留14才接通。禁止合main、部署、重启、真群外发及历史补发。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
