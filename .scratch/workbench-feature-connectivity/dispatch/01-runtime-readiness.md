# 01 完整运行入口与真实能力状态：整票实施

你是Orca Terra执行Worker，不是主控。Sol为`orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`，完整程序Run为`run_9a35a14b3d78`。你只交付01整票；主控持续负责01–24的全部后续派发、独立验收与唯一总PR，25不在授权内。

## 固定基线、规则与开工闸门

- 正式仓库仅`https://github.com/reterwang/automated-group-operations.git`。
- 完整固定基线：`582912bc620f471688fa1adbfbab32ab2487c848`，已推送`refs/heads/codex/workbench-feature-connectivity`。这基于首派前新main@`ecaabd2dd9bb18712d1f2544b09989631227795d`，本程序自有改动仅已批准文档/正式票/只读复用审阅/预检工具，没有从原脏目录迁源码。
- 开工前用`git rev-parse HEAD`、`git status --porcelain`、`git remote get-url origin`核对完整SHA、干净工作树、正式远端；不匹配就停止并通过Orca问Sol，不reset/switch任何原目录。
- 用实际Worker进程身份核实`whoami`、Codex现有provider和Git私库读取，先报告无敏感值的身份/HEAD。两机既有默认provider为Magpie，裸`codex login status`报Not logged in不代表已配置的API代理不可用；主控已读回provider配置及运行中gateway，实际Worker能开始执行本票工具才证明该会话可用。不要新登录/复制凭据/切模型，禁止记录key/token/私有配置。
- 沿用默认Codex模型，不设置model/effort，不切换路由组。`--setup skip`，不运行仓库初始化或更新受管服务。
- 必读本检出`AGENTS.md`、`GLOSSARY.md`、`docs/agents/issue-tracker.md`、`docs/agents/triage-labels.md`、`docs/integrations.md`、`.scratch/workbench-feature-connectivity/spec.md`、`issues/01-runtime-readiness.md`、`orca-program-brief.md`和`local-reuse-review.md`。相关ADR若存在也读取。ticket-drafts仅是历史，不是当前工单。
- 业务前置：无。整票写锁由Sol一次性授予以下完整集合；23在另一台并行，SCRM及交接专项测试属于23，不得写入。

## 本票完整允许写入集合

现有源码：

- `middle_platform/server.py`
- `middle_platform/config.py`
- `middle_platform/business.py`
- `middle_platform/workbench.py`
- `middle_platform/workbench_runtime.py`
- `middle_platform/workbench_api.py`
- `middle_platform/workbench_bridge.py`
- `middle_platform/workbench_remote.py`
- `middle_platform/worker.py`
- `middle_platform/wecom_group_outbound.py`（19:09按原Worker问题扩锁，仅full mode可选事务内提交门禁；完整边界见`01-scope-reply-outbound.md`）
- `middle_platform/web/workbench/app.js`
- `middle_platform/web/workbench/admin.js`
- `middle_platform/web/workbench/environment.js`
- `middle_platform/web/workbench/index.html`
- `middle_platform/web/workbench/style.css`
- `middle_platform/web/workbench/admin.css`
- `.scratch/trade-group-automation/wecom_acceptance_workbench.py`
- `.scratch/workbench-main-switch/main_backend.py`
- `.scratch/workbench-main-switch/local_reply_backend.py`
- `.scratch/workbench-main-switch/start_workbench.py`

现有测试/文档：

- `tests/test_workbench_runtime.py`
- `tests/test_workbench_connected_api.py`
- `tests/test_workbench_api.py`
- `tests/test_workbench_bridge.py`
- `tests/test_workbench_remote.py`
- `tests/test_workbench_end_to_end.py`
- `tests/test_middle_platform_api.py`
- `tests/test_trade_business.py`
- `tests/test_wecom_acceptance_workbench.py`
- `.scratch/workbench-main-switch/test_main_backend.py`
- `.scratch/workbench-main-switch/test_local_reply_backend.py`
- `README.md`

已预准可选新增（仅确有必要，不强制创造抽象）：`middle_platform/runtime_readiness.py`、`middle_platform/run_business.py`、`tests/test_workbench_connectivity_runtime.py`、`.scratch/workbench-feature-connectivity/evidence/01-runtime-readiness.md`。

除此之外的任何文件，包括新文件、依赖声明、共享contracts、notifications及outbound执行模块，先通过Orca问Sol扩范围，不先改。不得写`integrations/scrm106/**`、`tests/test_wecom_workbench_ingress.py`、`tests/test_scrm_trade_inbox.py`、program-status、其他正式工单、主控dispatch。不得修改交接事件结构、来源身份、recovery标记、原始来源时间和恢复禁外发语义。

## 交付行为（不得降为状态页半票）

1. 将完整运行语义落到可复现正式入口，明确样本求购专项和完整业务模式；`.scratch/workbench-main-switch/`已由PR#9进入新main，可审阅并在获准文件内复用，但不能依赖协调机私有配置或把专项模式直接冒充全业务。
2. 通过正常connected接口配置后，用合成新求购及维护工作驱动已有批次、维护、刷新、跟进、派发、巡检、首查、到货、新卖家及通知中已具备条件的模块。缺一项依赖需按模块显示原因，不吞其他模块，不以MissingTradeBackend或空队列称完整能力就绪。后续功能票提供适配器，不要求01伪造全部正式依赖。
3. 页面真实读回已加载依赖、配置/启用范围、实际runner/线程/心跳、错误与最近执行/验证。注明版本/时间/合成或真实来源；不将设置bool、API健康或代码存在当作正在运行或已验收。
4. 保留原已保存等待、窗口、名单和暂停；不自动开启新功能或外发。部署地址/密钥不在UI编辑。
5. 复用现有租约/事务/动作键，验证重复入站、轮询与编排并发和重启不重复动作。历史/recovery/未知/中断占位均不自动补发。不得增第二个调度器或通用框架。
6. 01不接管其他功能票的业务逻辑尾工；入口和状态需要其他票时准确列出剩余适配器/业务依赖供主控接力。

## 已知原工作审阅（避免回归）

卖货和多机型产品改动仍在原脏目录，由Sol后续选择性复用，不能通过远端路径访问或整包复制。旧`CatalogTradeRecognizer`仅新求购→卖货会吞修改/取消/客服，04/05将补齐完整语义。PR#9已将本机适配脚手架、SCRM只读包和11035兼容正式提交进main；只读模式仍须显式环境值为1，仅专用`local_main_inbox.py`对子进程强制只读，不能把它当正式人工/恢复入口。样本消费者硬编码覆盖文案由03处理；无可信货源任意引用抑制由14处理。01须保留原专项安全guard，显式新增完整模式，不得全局删除historical hold或默认放行旧动作。

只读模式的具体跨票风险：`wecom_customer_service_demo.py`将`bridge.trade_inbox_active=False`，bridge跳过handoff.probe/online_since，outbox虽可能重试但缺相同recovery标记保障。01不得把此只读入口直接接全业务runner后声称恢复安全。正式inbox（只读开关unset/0）由23验证；若需覆盖只读缺口，原Worker交Sol决定扩范围与锁释放后接力。

## 验收方法与授权

- 按tdd红→绿，每次一个公共行为切片；若本机有`tdd` skill先读。用户已在父规格Testing Decisions批准测试接缝，无须重复向用户询问：正常工作台UI/connected HTTP配置→合成SCRM回调的既有边界→持久业务执行→适配器捕获实际动作→公开状态/页面读回。01在不改23文件的前提下可读/运行既有交接fixture；不能仅用内部函数或队列计数替代整票成功证据。
- 使用该机项目隔离Python：`$env:LOCALAPPDATA/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe`，开工核实存在；不使用真实SCRM环境。
- 首先针对新增/调整的行为测试red→green，再运行至少`python -m pytest -q tests/test_workbench_runtime.py tests/test_workbench_connected_api.py tests/test_workbench_bridge.py tests/test_middle_platform_api.py tests/test_wecom_acceptance_workbench.py`。替换python为上述隔离解释器；新增测试加入命令。
- 集成相邻反例：`python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_trade_business.py tests/test_workbench_end_to_end.py`。这些交接测试只运行，不改23写锁文件。
- 若修改本机专项入口或其backend，强制运行`python -m pytest -q .scratch/workbench-main-switch/test_main_backend.py .scratch/workbench-main-switch/test_local_reply_backend.py`，保留新main专项模式及历史hold边界。
- 修改JS时`node --check <各修改JS>`，`git diff --check`。浏览器用本机Orca内置浏览器，先读`orca skills get orca-cli --reference references/browser.md`，只连接本票独立合成实例，不碰受管端口/数据，不抢前台。无法验证要说明，不伪报。
- 全部网络业务均禁用；合成适配器/回环测试服务允许。测试先清理测试进程内真实SCRM/TRADE/MIDDLE_PLATFORM环境，独立临时数据/端口，不读取真实凭据/货盘/在用实例。
- 所有standalone脚本顶部USER_CONFIG集中主参数，CLI覆盖；不增加内联注释或单字母变量，不无关重构。

## Git交付与回执

- 用户已授权本票隔离开发分支提交和push。仅推本票分支，不推main/总集成分支，不开独立PR。Sol是唯一集成写入者；首个功能集成后由Sol开唯一总PR。
- 完成前`git fetch origin refs/heads/codex/workbench-feature-connectivity`核对主控最新tip；若已前进，将最新已验收tip合入本票分支并重测。遇共享/业务冲突向Sol报告，由本Worker返工，不自行解锁他人文件。
- 交付分支/ref、完整提交SHA、基线祖先关系、全diff文件清单、命令及真实结果（通过/失败/跳过/取消分开）、入口/版本/行为证据、剩余外部阻塞。证据只写本票evidence文件，不替主控改状态或勾工单。
- 用派工preamble要求的Orca`worker_done`回报；缺依赖/测试失败或UI未验证不写整票已完成。必要问题用`ask`并结束当前回合等答复，不越范围或换方法。
- Worker自报完成仍持有整票锁；只有Sol独立审查、集成、复验、推送后才释放。此票结束不是程序结束。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
