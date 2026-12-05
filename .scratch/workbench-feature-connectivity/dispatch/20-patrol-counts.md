# 20 逐群巡检、员工确认与计数：完整本机接力派单

当前用户决定：停止Orca，直接本机实施；06强阻塞冻结且锁已释放，16验收后本机接20。实际浏览器使用本机Playwright headless及本机具名测试开关，绝不调用Orca。未核实的正式名册/商品链接判据保留外缺，合成完整链继续；遇强阻塞先记录、继续其它独立项。新增只读核查提醒：classifier前后的外部名册/目录读取不能置于store写事务中，以免虽绕开run_lock仍挡住公开关闭；前台call_runtime及RemoteRuntime完整HTTP锁是否继续阻塞控制须通过真实connected并发测试核实，不能仅直打bridge或静态推断为通过。所有锁调整仅限本票稳定managed控制入口，保留其它接口既有保护。

2026-12-05 21:43本机正式接力：16最终24f已独立验收并唯一集成f47d613194c1f310b5b351a757f897fa120c75e2，集成5P/Node/diff及push精确读回完成。20固定基线为该f47，独立树`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-20`、分支`codex/connectivity-local-20`，完整owner为本机`/root/followup_prepare`；主控一次授予下述全部产品/具名测试/说明锁，建树HEAD/clean核实后开工。内部可分配不重叠文件，仍由owner负责完整票，主控独立验收后才释放。旧Run仅追溯，唯一总PR #10不变，不调用Orca、不伪造Task/Dispatch。执行者不自行commit/push，冻结路径和blob后由主控固定提交。

## 必读与方法

读取根AGENTS、GLOSSARY、tracker、docs/integrations.md、父spec、issues/20-patrol-counts.md及CI决定。精确准备在主控树真正忽略的`runtime/20-local-preparation.md`，路径由主控提供；旧行号及c24版本不当作当前实现事实。

复用唯一TradeService、TradeStore、现有轮询、巡检判定、计数和人工误报处置；不造runner。逐完整四维route新增持久启停及独立代次，部署flag是权限上限，不自动开启任何群。保留进程activation/started_at，禁止重启消费旧queued检查；不能用持久UUID替换进程保护。

f706只读增量及Sol核实：标准server的整次service.run与bridge名册读写共用run_lock，classifier未返回时会挡住管理员关停/重确认。20新逐群controls及现名册公开入口，在connected、非synthetic且managed的稳定service上不等待该全程锁；外部名册/能力读取在短store事务外，最终以原TradeStore事务核route/epoch、CAS、名单/启用代次并写入。为公开撤群同样能在classifier期间完成，同条件下仅现白名单GET/PUT也避开外层run_lock，原白名单自身事务/CAS/epoch保护不变；不改wecom_group_whitelist.py。其它bridge锁及synthetic/legacy服务切换保护保持，不在store事务内反向请求run_lock，不扩server/business或新增锁平台。

落盘及提醒前对同一冻结身份作本地末核；任何外部读取后若来源或控制变化，不能用先前检查覆盖。关闭巡检不读取名册或通道来决定是否允许关闭。首红须经正常connected公开请求，以事件闩阻塞classifier，期间完成关停并读回版本后再放行，确认零新违规/issue/reminder；另以员工重确认及公开白名单撤群配对。仅直调store/改替身状态或404断言不能代替这个并发接缝。准备证据见ignored runtime/20-after-18-preflight.md，以上为方法预准，仍未授实施锁。

bf905c6固定候选独立反例后的Sol最小修正决定：managed巡检检查路径的可信目录读取复用`PostingRoster.routes()`并保持在写事务外，不通过`TradeService.wecom_source_current/group_work_current`间接包住外读；先完成最终identity/名册外读，再核最后目录中的精确route，落盘短事务只核既有本地来源、巡检代次和名册版本。末次目录外读阻塞时正常connected关闭及GET必须在放行前完成；末次名册读导致可信route撤去时不能新增确定违规或issue。原owner原范围返修，不扩business/store/whitelist，不把此可修缺陷当正式外缺跳过。

## 完整写锁预准

```text
middle_platform/posting_compliance.py
middle_platform/posting_roster.py
middle_platform/workbench_runtime.py
middle_platform/workbench_bridge.py
middle_platform/workbench_api.py
middle_platform/workbench_remote.py
middle_platform/runtime_readiness.py
middle_platform/web/workbench/admin.js
middle_platform/web/workbench/app.js
middle_platform/wecom_members.py
middle_platform/run_business.py
```

新增测试可写`tests/test_workbench_connectivity_patrol.py`；精确相邻补测允许`test_workbench_posting_roster.py`、`test_workbench_posting_roster_ui.py`、`test_workbench_posting_counts_ui.py`、`test_trade_group_patrol.py`和`test_wecom_whitelist_enforcement.py`。说明仅`docs/integrations.md`及`evidence/20-patrol-counts.md`。其它文件只读，具体兼容fixture或标准装配确需扩锁时先给主控最小反例。

Sol具名来源装配决定（准备预准，不授执行）：将已有scratch的WeComMembers只读实现产品化为上列middle_platform/wecom_members.py，保留原scratch文件及旧测试，不搬移历史工具；新增tests/test_wecom_members.py及tests/test_run_business_roster.py两份具名离线测试可纳入本票完整测试锁。标准create_app的trade_adapters已能在构造时注入posting_roster_reader，因此仅run_business显式装配，不机械扩business/server/config或让create_app(settings)默认读真实群。

run_business顶部USER_CONFIG及CLI覆盖包含明确名册来源配置；只把部署显式、有限的完整route列表映射至各自reader，不从入站学习路由。完整route、loopback ExecCommand endpoint、positive client、registry及runtime-state绝对路径全部须显式提供；不照搬scratch的8060/client=1默认猜运行身份，不填时不读源、准确未就绪。保留旧11035账号核对、11040完整分页/总量/去重、绑定读后再核、最多10秒缓存及失败清旧名单；无新增真实访问授权。具名来源实现必须进产品打包，不能生产import scratch。

当前posting_product_reader全树只有消费端及测试替身，未找到具名可信正式实现；不猜URL或opcode，不把07库存/商户映射当商品链接判据。保留已存在的显式依赖边界，用同合同合成来源证明20完整链，正式判据缺失单列且不开巡检；不为此新增通用provider加载器。事实补充在主控ignored runtime/20-source-wiring-followup.md；开工前仍核实际新基线和全范围锁。

不默认扩大business/contracts/server/config/whitelist或SCRM运输范围。正式名册的具名可复用只读实现为`.scratch/workbench-main-switch/wecom_members.py`，含11035账号、11040完整分页及绑定再核；它不是当前真实权限证明。本票仅按上述Sol决定预准产品模块和CLI配置范围，未授锁前不实现，不复制默认路径/账号，不创建任意导入器，不读真群试猜。

## 必须完整实现的行为

1. 管理员在正常所选群员工页面分别明确启停巡检/提醒，默认均关闭；读取、确认员工、保存和重启不隐式开启。运营只读，沿用本地会话、CSRF和上游转发身份；不接受客户端activation、时间或权限。
2. 按scope/account_id/binding_id/group_id保存CAS版本、当前白名单epoch、各自启用代次/时间/操作者。只有false→true产生新起点，同值提交无副作用；关闭巡检同时关闭提醒且再开不自动恢复提醒。关闭动作不能被名册或通道临时故障阻止。
3. 修复已确认roster旧epoch漏洞：确认时持久当前epoch，展示及role都复核；撤群再启用旧确认失效，重新确认相同员工集合也写入并增加版本。新加入/重新入群仅相应成员待核；不因新增一人清空其它已确认身份，不创建业务商户或交易权限。
4. 原消息在本次逐群巡检与进程启用点之后才stage；固定完整route/epoch、巡检代次、当时名册和提醒资格。分类回调返回后及落盘/提醒提交前再次核对；关闭、换代、撤群、名单变化不能迟到写入新违规或排提醒。另一群继续独立工作。
5. 巡检无需商户映射或发送能力，可信成员和商品链接判据足够时可独立判定计数。缺源/旧名单/未知链接/机况缺项或识别失败按既有规则待核，不能当已确认违规。原生交易认领沿原语义，不记为平台成交。
6. 复用每原消息稳定check/reminder键及记录。按原群、稳定成员、北京时间原消息日期最多计一次；重投/多命中/并发不增数，误报撤销扣除计数但留原记录、原因、操作者和版本；提醒结果不改次数，处罚仍由人工决定。
7. 当前21正式原生整改能力未交付时，提醒入口可见但启用明确阻塞且不改变已保存状态；不能借12人工公告、全局send或离线channel非None认定正式能力。巡检闭环仍可完成。整改正文固定且预览，不开放任意编辑。
8. 运行状态和记录页使用逐群真实开关/有效值/原因/起点/版本；零记录的获准群也可选择。白名单有效不等于巡检开启；真实名册/判据未配置时准确标缺项，不能把空名单当已核实无员工。
9. 标准`create_app(settings, trade_adapters=...)`正常构造→connected确认员工/启停→合成持久SCRM回调→真实classifier/判据→记录/计数/待办→正常页面误报处置的完整隔离闭环。测试后给service赋值不替代标准装配；纯Node也不替代同版实际headless Chrome页面。

## 验证与交付

按已确认公开接缝先红后绿。覆盖两群独立/默认关闭、CSRF和双角色、陈旧版本与epoch、名册off→on同集合重新确认、成员重入、classifier迟到时撤权、旧queued和重启、重复/北京时间日界及误报。保留legacy非managed语义及01/02既有暂停、起点和不补发保护；不批量删测试掩盖旧契约。

先新专项及roster/UI/counts，再必要巡检/白名单/01运行/02暂停接缝；只在产品变化或具体风险下追加，不机械重跑12全矩阵。实际页面复用16的`tests/workbench_browser.py`，新增用例使用独立`CONNECTIVITY_PATROL_BROWSER=1`；不要用会被SCRM夹具清除的`SCRM_*`标志。只用Playwright headless，不focus，不调用Orca，finally关闭自建页及随机回环服务。

CI经用户豁免，不触发、查询、重跑或等待Actions，不计通过，提交带`[skip ci]`。不合main、不部署、不触碰受管端口/正式库/凭据/名单，不真实模型/平台/通知/群外发，原脏树保持保护。

仅票分支commit/push，交付完整SHA和精确远端读回、基线关系、实际diff、真实测试分列及首次失败/修正。正式名册、判据、21通道与真实验收分别记录；不把合成成功称正式启用。Sol独立验收、串行集成、必要接缝及push读回后才释放锁，不自行接下一票。
