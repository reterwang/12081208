# 23 SCRM人工图文与断连恢复：整票实施

你是Orca Terra执行Worker，不是主控。Sol为`orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`，完整程序Run为`run_9a35a14b3d78`。你只交付23整票；主控持续负责01–24的全部后续派发、独立验收与唯一总PR，25另授权。

## 固定基线与开工闸门

- 唯一正式仓库`https://github.com/reterwang/automated-group-operations.git`。
- 基线完整SHA：`582912bc620f471688fa1adbfbab32ab2487c848`，已推送`refs/heads/codex/workbench-feature-connectivity`。基于首派前最新main@`ecaabd2dd9bb18712d1f2544b09989631227795d`；本程序自有改动仅批准文档和预检工具，没有从原脏目录迁源码。
- 写入前核对`git rev-parse HEAD`、干净status、正式origin、`whoami`及Git读取。两机默认Codex用既有Magpie provider，裸`codex login status`报Not logged in不是API代理失效证据；主控已核实provider及运行中gateway，实际Worker执行本票工具时核实会话可用，不新登录/复制凭据/切模型。身份/HEAD只报告脱敏结果，不显示私有配置。不匹配通过Orca问Sol，不能reset/switch旧目录。
- 默认Codex模型，禁止主动model/effort覆盖或路由组切换；新工作树`--setup skip`，不运行初始化或任何受管更新。
- 必读检出内AGENTS、GLOSSARY、tracker/triage、docs/integrations.md、`integrations/scrm106/README.md`、父规格、`issues/23-scrm-inbox-recovery.md`、`orca-program-brief.md`和`local-reuse-review.md`。业务前置无。
- 01在laptop32并行。Sol授予本票下列整票写锁，不按不同函数/页面片区与01共享文件。

## 完整允许写入集合

- `integrations/scrm106/wecom_customer_service_demo.py`
- `integrations/scrm106/scrm_trade_inbox.py`
- `integrations/scrm106/scrm_middle_platform.py`
- `integrations/scrm106/scrm_instance_runtime.py`
- `integrations/scrm106/trade_inbox_assets/index.html`
- `integrations/scrm106/trade_inbox_assets/inbox.js`
- `integrations/scrm106/trade_inbox_assets/inbox.css`
- `integrations/scrm106/trade_inbox_assets/settings.html`
- `integrations/scrm106/trade_inbox_assets/settings.js`
- `integrations/scrm106/README.md`
- `tests/test_scrm_trade_inbox.py`
- `tests/test_wecom_workbench_ingress.py`
- `integrations/scrm106/test_trade_inbox_legacy.py`
- `integrations/scrm106/test_wecom_customer_service_ui.py`
- `integrations/scrm106/test_scrm_message_media.py`

已预准可选新增（必要才建）：`tests/test_workbench_connectivity_scrm_recovery.py`、`.scratch/workbench-feature-connectivity/evidence/23-scrm-inbox-recovery.md`。

其他文件或新增文件先问Sol扩范围。禁止修改middle_platform/**、工作台UI/backend/runner、共享conftest、program-status、正式票、主控dispatch或01的文件。SCRM runtime auth与媒体底层若真实缺口需新增文件锁先问，不自行修改。

## 首先核实既有契约，不盲目重写

固定基线已有`tests/test_wecom_workbench_ingress.py`贯穿合成回调、稳定outbox、`scrm.handoff.probe`、`delivery_mode=recovery`、持久入站和恢复禁外发。先运行/审阅，并保留事件结构、四维路由、稳定sender_id、原时间及recovery语义；不用每层都改。若中台确有缺口，交回Sol扩范围，待01验收集成释放锁后从新SHA继续补齐同一23，不擅自改01文件。

PR#9刚把本机免登录只读试点（`SCRM_TRADE_INBOX_LOCAL_READ_ONLY`）、11035直返code=200兼容和相关测试正式提交进新main，已包含在本基线。这不是全局默认只读：环境值==1才生效，但专用`.scratch/workbench-main-switch/local_main_inbox.py`对子进程强制只读。该模式刻意隐藏人工回复、不写mark-read并不保障补同步，不是23整票完成方案。保留原opt-in模式而不默认开启；使用正式认证inbox路径验证人工图文/恢复，不能拿只读启动器充数。11035兼容保留main现状，14另审真实契约，本票不再放宽正式会话/绑定校验。原脏目录只在协调机，禁止访问/复制。

具体风险：只读模式把`bridge.trade_inbox_active=False`，跳过handoff.probe及online_since，outbox仍可能重试但没有相同`delivery_mode=recovery`保障；网页只读也不代表绝对零外发，独立显式LOCAL_TEST_QUOTE机器路径仍可能提交。正式模式必须独立验证恢复零自动外发，只读/样本模式限制另列，不把其直接接到01全业务runner。若为安全闭环必须扩大本票范围，问Sol，等01锁释放后从新SHA继续同一票。

## 必须交付的整票行为

1. 既有正式会话页可查看原文/图片、发言者、时间、可信同群引用；每群草稿与企微/工作台双连接状态真实、隔离且重启可核对。
2. 正常SCRM页面人工发送文字和图片，后端校验当前登录/会话/账号/绑定/授权；实际动作目标和有限回执可读。部分成功、不明不得自动重发，不能复制工作台配置或重建业务规则。
3. 工作台断连时SCRM本地收件与人工处理继续，原文与待同步记录持久化；同仓独立组件的运行/发布/回退边界保留。
4. 恢复仅稳定事件ID/原时间/原作用域的入站去重同步；不补发人工回复、不复活旧自动接待/主动运营/历史排队任务。原生media真实性和范围限制不降级。
5. 验收必须合成SCRM回调或UI→原文/待同步保存→既有bridge→正常工作台持久入站→页面读回，观察断连/恢复零自动外发；只向工作台直接注入不算贯穿。
6. 人工图文必须SCRM自己的界面验证（不是只测工作台DOM）；真实通道/媒体缺项分开记录，替身已提交不当独立收件人可见。25真实验收不执行。

## 验收与测试接缝

- 按tdd每轮一个公共行为red→green。已批准接缝是父规格Testing Decisions的整条交接链及SCRM正式会话人工图文，用户无需重复批准；本机`tdd` skill若存在先读。
- 隔离Python路径：`$env:LOCALAPPDATA/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe`。主控正在核验依赖，Worker仍核对。不得加载真实SCRM运行目录、数据库、env、凭据、货盘。
- 首先：`python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_scrm_trade_inbox.py`；新增测试加进命令。
- 修改后跑同一套及组件相邻离线回归：`python -m pytest -q integrations/scrm106/test_trade_inbox_legacy.py integrations/scrm106/test_wecom_customer_service_ui.py integrations/scrm106/test_scrm_message_media.py`。优先隔离fixture，真实网络/发送全部拦截，不直接启动服务主程序默认配置。
- 修改主handler/bridge时再强制运行`python -m pytest -q tests/test_scrm_local_test_quote.py`，保留新main独立显式机器引用路径的门禁；仅运行，不获得该测试文件写锁。
- 交付前`node --check`各修改JS、`git diff --check`；必要运行组件全回归但先确认所有测试使用独立临时数据/临时凭据，禁止加载受管环境。
- 浏览器使用本机Orca内置浏览器，先读`orca skills get orca-cli --reference references/browser.md`，只访问本票独立合成实例，非受管端口，不抢前台；页面交互观察实际发送到替身及读回，覆盖IME/草稿/partial/unknown/恢复。
- 禁止真实模型、飞书、平台写入或真实群收发/真实收件人验收。独立回环和合成媒体/模型/渠道替身允许；无法完成的UI或能力验证应准确报告，不将缺依赖反例当成功路径。
- standalone脚本顶部USER_CONFIG集中主参数，CLI覆盖；不添加内联注释、单字母变量或无关重构。

## Git与回执合同

- 本票独立分支获准commit/push；不得推main/主控集成分支，不开独立PR。Sol唯一串行集成，首个实际功能集成后建唯一总PR。
- 交付前fetch正式远端集成分支，核对最新已验收tip；若已前进合入本票分支并重测。共享或业务冲突向Sol报告，由本Worker返工，不替主控集成其他票。
- 证据仅写本票evidence文件：完整SHA、分支/ref、基线祖先、完整diff文件、实际命令及通过/失败/跳过/取消、同版浏览器/SCRM证据、持久化/防重/原时间/recovery零外发、外部缺项。禁止替主控改工单状态/账本。
- 按Orca preamble用`worker_done`回报。成功回执不等Sol验收，整票锁保留直到主控独立审查、集成、复验并推送。23不是整个程序；主控自动继续后续。
- 方法/范围/协议缺口用Orca`ask`交Sol决定后结束回合等待回答，不猜接口、不降级、不冒用身份，不让用户重新批准本已授权票。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
