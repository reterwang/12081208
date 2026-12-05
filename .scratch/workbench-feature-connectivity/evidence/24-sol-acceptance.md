# 24 同版隔离回归：主控验收

当前状态：本方可验包已完成本机独立验证、增量审查和开发分支交付。票分支bd52a71、唯一串行集成cc60c57均已push精确读回，详见[交付收据](24-development-delivery.md)。产品固定为已接受的`a849729c9a292891beacbdb21ba5edfafc8fc9a5`，24仅变更测试和说明，不整票关闭。06按用户要求冻结跳过；正式依赖、25、main和部署边界保持，不宣称01–24全部通过或真实能力全部开启。

## 版本、范围与执行边界

- 唯一整票owner为/root；独立票树`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-24`，分支`codex/connectivity-local-24`。协调树为`C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`，唯一总PR为[#10](https://github.com/reterwang/automated-group-operations/pull/10)。
- 产品基线与拟交付产品均为a849729；测试/说明候选提交另行记录。六fixture候选`947e09445d0c73e67c6f8d298ba309d1c7ee0ec2`，第七fixture后为`070d8cd882eea5adf18c479df27003cfbdf10143`。最终新增release测试固定blob为`82e252cb289a8d59da8fe81ff45dd42078e931cc`，112,112字节，SHA-256为`d51efccfaa80161673b7ebde63b63f28b7dcde3be40355042ab9ca38f8d8e366`。三者均未修改`middle_platform/`、`integrations/`或`deploy/`。
- 用户已授权01–24本机实施、独立合成验收、开发分支提交推送和维护唯一总PR。CI豁免，本轮不查询、触发、重跑或等待Actions；未执行不计CI通过。原Desktop脏目录、既有工作树及受管实例保持保护；19483/19484/18082/18079不用于演练。
- 测试使用既有隔离venv的Python3.12.13，清除继承`TRADE_|MIDDLE_PLATFORM_|Q13_|SCRM_|ORCA_`变量，设置`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`、`PYTHONDONTWRITEBYTECODE=1`及本次固定快照`PYTHONPATH`，pytest加`-p no:cacheprovider`。网络仅具名合成回环边界，不读正式配置、凭据或真库。

## 主控独立代表矩阵

主控在产品a849729上执行冻结选择清单的99个函数，参数化实际220项，结果为**219 passed / 1 failed / 507.50秒**，0 error、0 skipped。完整选择、显式浏览器开关和未纳入节点见协调树`runtime/connectivity-acceptance/24-selected-a849729-manifest.json`，同名前缀XML/log保留原失败。此轮是按最终差异和业务语义选择的代表矩阵，不是整仓测试数量。

该矩阵包含各独立查货/权限/货盘来源、四层控制、09与10各自平台重试合同、各原生用途及21末读保护，并显式执行`CONNECTIVITY_CORRECTION_BROWSER=1`、`CONNECTIVITY_PATROL_BROWSER=1`和`CONNECTIVITY_FOLLOWUP_BROWSER=1`对应的actual Chrome节点；这些浏览器节点通过。未使用旧Orca专用浏览器节点。

唯一失败为`tests/test_workbench_connectivity_pause_resume.py::test_connected_group_resume_does_not_replay_backend_writes`旧Backend未提供10已接受的独立写许可，无法形成原断言期望的queued backend。主控在70de固定archive复现**1 failed / 2.56秒**，两版测试字节相同；原输入诊断的`intent_0`明确为`current sale write permission, source, scope or expected versions are unverified`。此失败与后续精准兼容分列，不重写为该轮全绿。

## 七个继承fixture兼容

六fixture固定947e094只改四个测试文件六个具名函数，imports、全局fixture、helpers及其余AST保持一致。独立审查结论为0确定Spec问题、0硬规范违反、0需返工smell，报告位于协调树`runtime/24-compatibility-947e094-review.md`。

作者六节点原基线**6 failed / 12.82秒**；初次精准兼容**5 passed / 1 failed / 20.25秒**，剩余为误将逐意图拒绝的batch期望blocked。主控按固定产品确认其循环完成为processed，同时必须有review_required与intent_0 issue；批准仅该函数按实际合同修正。作者最终六节点**6 passed / 21.72秒**，必要04/10保护**31 passed / 108.83秒**。主控固定947e094独立运行六节点与必要接缝为**21 passed / 62.60秒**，工件`runtime/connectivity-acceptance/24-compatibility-sol-947e094.{xml,log}`。

第七fixture只在上述暂停/恢复函数的当前Backend实例包裹query/execute：先调用原查询，再给同source/scope/主体/群/产品版本的独立sale_permission；先调用原执行器实际扣库存，再返回同action/attempt的权威合成effect。保留queued→group pause/resume→旧key cancelled且零旧execute→新来源仅一次新key执行的全部原断言，并增加confirmed、association_verified、attempt=1、库存3→2及版本1→2检查。不改共享Backend或产品。主控修改后的单节点为**1 passed / 3.05秒**；提交070d8cd前AST剔除该唯一函数后全同。

独立审查者另从固定070d8cd归档执行11个selector/14项，为**14 passed / 23.69秒**、0fail/error/skip。包括四层controls、旧/新来源恢复、reserved四态、09同键有限retry、10消息未发不授权平台写retry、sale reservation及超量拒绝。独立Spec/Standards无新增问题，原函数8个断言全部按序保留并增至13个，函数外AST和函数头完全同。报告`runtime/24-seventh-070d8cd-review.md`，身份和XML/log位于`runtime/24-seventh-independent-070d8cd/`；七个继承fixture已独立接受，未无理由重跑其余219。

## 三类实际Chrome页面

执行者冻结单文件blob`92c64ecc1d8bbb27d2d05b5ae48c4626ad3bffc5`，主控以固定a849729的git archive加该对象原始字节独立执行，不读取作者继续实施中的dirty文件。`CONNECTIVITY_RELEASE_BROWSER=1`，三个actual headless Chrome用例结果为**3 passed / 43.29秒**，0 skipped；工件`runtime/connectivity-acceptance/24-browser-sol-92c64ecc.{xml,log}`，截图/trace位于协调树`runtime/24-browser-sol-92c64ecc-tmp/`。

- 工作台正常登录、参数保存/实际消费、真实版本冲突、四层控制和no_response直接恢复；原事项实际当前货源与通知读回。作者初次策略相同未弹预览，以及POST后尚未刷新state的选择器问题单列，未改产品；最终作者该场1P/23.53秒。
- 买家正常业务生成链接，管理员、普通买家和合法转发者使用独立context；真实外部表单POST/302，按当前本人范围查货，旧v1条件/新v2入口、详情/返回/刷新，以及缺覆盖/撤认证清除旧数据。作者初次选择器1F后最终1P/11.86秒。
- 独立SCRM原会话读取原文、原生quote和图片，原会话草稿、人工图文partial/unknown与原请求核对；断连后只补入站，新人工动作与旧外发分离。作者该场1P；不据人工图像显示关闭06。

主控实际查看三场截图：`release-workbench-direct-resume.png`、`release-buyer-forwarded.png`、`release-scrm-partial.png`，所见与断言的演示/合成身份及有限状态一致。截图上的submitted/partial不推断真人可见或已读。

独立92c审查发现trace只脱敏finally最终cookie，未覆盖历史旋转Cookie/Set-Cookie/CSRF，已交原作者在同一测试helper最小修复并处理历史工件。全部为本轮合成认证，未使用正式secret。固定7b01cd3f7fd2f1ae185a4692521842f3a3c61cab的sanitizer已通过独立历史/轮换cookie、Authorization、CSRF header、双层JSON/inline csrf及二进制保留的纯helper probe。11份当前trace独立CRC/6,663条NDJSON/1,201次敏感字段观察/235处嵌套JSON均有效，非redacted残留0；各hash在`runtime/24-browser-92c64ecc-review.md`中分列。helper修复不改三场函数AST，不重复计产品测试。

页面覆盖复核要求工作台在直接恢复后等待DOM再断言/截图，避免同名截图尚处暂停而HTML已恢复。作者最小补充后固定d3a356fe556c7dc48cd53496e9fbf4751602b17c，主控在同产品archive独立窄跑为**1 passed / 25.72秒**；实际查看截图已是matched和“暂停事项”，无自动暂停notice。此节点还正常UI保存purchase_wait=7并reload读回、三个自动用途保持停用；独立增量核buyer/SCRM及其余9个helper共11函数字节/AST均不变。新trace独立CRC/1,648条NDJSON/449次敏感字段观察/120处嵌套JSON有效，0非redacted残留，hash为`9e742fb32ceee3982922809ed0beee4b401d605bc850e5df70bdcbcd190ee150`。工作台恢复后DOM/截图缺口闭合，未重复其它两场。

规则启用和原生动作详情另由同版代表矩阵的20/21 actual Chrome覆盖，主控已实际看`patrol-browser-final.png`及`correction-browser-final.png`，包括员工确认/已保存开启、误报处理、固定正文、原帖、原作者、两类动作键及有限回执。d3正常本群商品原帖入口当时仅empty态，不冒称该轮已验非空原帖详情。

非空原帖最小补证固定blob`dcbd497f773f27e023de9330c0222bfdecb56cb6`，原字节SHA256为`9ae7c340c238bd097b36652ca4c697dcc200bbbd0e7d798778de7f845d7b9d29`。作者仅在本场景给具名BUYER当前merchant角色、正常bridge probe与商品证据reader；reader回None，完整callback/outbox/识别形成candidate，推荐及成交证据继续unknown。作者窄跑**1 passed / 26.13秒**；主控固定a849 archive加该原始blob独立窄跑为**1 passed / 29.14秒**，0skip，工件`runtime/connectivity-acceptance/24-browser-sol-dcbd497f.{xml,log}`。主控实际看`release-workbench-nonempty-original-post.png`：展开原文、GROUP、BUYER、message ID和literal原链接均可见，推荐/订单/认领/成交不足明确保留；另看直接恢复截图仍正常。未启用其它自动规则，也不将原帖收录当平台入盘或订单可信。此前original/role两次夹具红保留，未改产品。

dcbd增量独立审查确认删除该29行插入块后工作台函数与d3逐字相同，模块globals/imports/USER_CONFIG及buyer/SCRM、旧standard和9个helper（含sanitizer/finish_trace）均不变。作者与主控trace分别1,783/1,775条NDJSON，各527次敏感观察/135处嵌套JSON，CRC/NDJSON有效且0具名未脱敏残留，network仅127.0.0.1。主控trace为6,216,304字节，SHA256 `7fd40e38ce801819ef322e21c7decb83b4fc9300e9aacb863c38b73ef907f69f`。报告`runtime/24-browser-dcbd497f-review.md`；非空原帖页面缺口接受闭合，不重复buyer/SCRM。

独立审查者另获准只处理代表矩阵的两件具名trace，使用固定7b01 helper清理历史合成认证：patrol敏感字段未脱敏104→0、correction89→0；清理后合计954条NDJSON、193次敏感字段观察、29处嵌套JSON，CRC/NDJSON全部有效，0残留。前后hash保存在同一报告；没有改变其业务通过事实或截图。

## 受管工具的独立合成预检

独立执行者在固定a849源码和完整临时合成登记/实例/配置中调用原`LocalMainInbox`，没有通过`__new__`绕过constructor。正常构造1项，以及端口占用、缺原DB、scope不符、绑定不符、回调不符5项拒绝均通过。占口使用真实随机回环router/backend/receiver监听，按原顺序探测后报告原接收端口已有进程；未启动替代进程、不换端口，缺库未重建空库。检查过程中其余原行/配置保持，Popen/run/HTTP/thread及非允许网络调用均0，自建socket全部关闭。

既有`state_backup`五项、`main_backend`只读一项及六preflight节点另为**12 passed / 2.27秒**，覆盖WAL一致backup、原行变化/删除拒绝、缺库/scope/策略/目录/来源/外发配置门禁。报告为协调树`runtime/24-managed-preflight-review.md`，全部工件仅在`runtime/24-managed-preflight/`。这些是工具在合成完整fixture上的边界验证，不能替代三库四阶段的业务数据保留，也不是对受管实例执行过check/start/更新。

## 标准full装配的正常与独立缺项

固定d3的标准节点四参数（healthy/model/catalog/inventory）由主控独立执行为**4 passed / 10.48秒**，工件`runtime/connectivity-acceptance/24-standard-sol-d3a356fe.{xml,log}`。沿标准`create_app`真实装配TradeRecognizer与SemanticTradeBackend，不预建service；SCRM callback/outbox/原payload/重复投递、后台心跳及batches/maintenance/refresh/coalesce/patrol/first_lookup/arrivals/new_seller阶段实际观测，缺项时其它独立阶段仍完成，退出后business/notifications线程均已停止。

healthy显式reply_planning=True而send=False，真实目录工具/模型提取形成求购与完整库存query_receipt、正常result link和同condition_version。缺模型/目录不形成需求且保留issue；缺库存覆盖保留需求/issue但不生成结果。最初夹具把waiting视为终态、未使用实际模型规范字段、默认reply_planning=False致无result等分轮失败均保留，未改产品或放宽阳性。

该四参数场中roster/native/seller_history持续缺失，只证明这些缺项被准确显示，不代表订单、名册、native及通知已逐一撤依赖。随后固定blob`207158ed156465e1e4c9096e13f735fe1a1f60a5`新增具名最小对照，独立审查者以固定a849源码执行四参为**4 passed / 23.99秒**、exit0，Spec/Standards无新增阻断。工件前缀`runtime/24-standard-slots-independent-207158ed`，报告`runtime/24-standard-slots-207158ed-review.md`。作者4F→2P/2F→4P各轮保留，不累计为同一轮。

- roster仅撤当前技术名册reader，已启用巡检保留配置且effective=false；新来源准确review，不误记确定违规。
- orders仅撤19复合历史中的`orders.complete`，membership/originals/claims和08逐原帖订单/认领保持完整，准确保留`shipment_history_uncovered`。
- native保留具名adapter和独立用途，仅撤quote verifier，真实empty首回明确`native_quote_provider_contract_unverified`且零普通fallback。
- notification保留enabled及应用，只空chat_id，真实站内open事项与queued通知保留，attempts=0、token/message调用均0。

四参各自仍完成两次真实库存query、checked match=1及同一事项关联result，证明单用途阻塞不拖停独立普通买家。正式history/native合同缺项仍如实显示；退出后线程/socket全部回收，保护监听前后同PID。最终82文件中的两组标准函数和helpers对该已接受对象的无弱化审查另记，不重复实跑。

## 同三库四独立进程保留

最终82测试的作者唯一三库节点为1P/26.13秒。主控首次从`runtime/24-final-82e252cb/`归档快照执行为**1 failed / 2.41秒**，工件`runtime/connectivity-acceptance/24-data-sol-82e252cb.{xml,log}`；失败在第一个内部`git archive`后的tar读取，未进入任何phase。只读诊断确认该非Git快照向上发现SOL仓库，Git prefix为`runtime/24-final-82e252cb/`，归档仅10,240字节空tar；真实T24根prefix为空，同SHA归档26,234,880字节、492条目。该轮是验证启动上下文失败，保留原失败，不把它记为数据保留通过。

作者停写停测后，主控先后核实T24文件原字节与冻结82一致，且三产品目录相对a849零差异，再从真实T24 Git根以自己的独立临时目录、干净环境执行唯一三库节点，结果为**1 passed / 25.73秒**、exit0。工件`runtime/connectivity-acceptance/24-data-sol-root-82e252cb.{xml,log}`及同名前缀`-identity.json`；数据与四阶段工件位于`runtime/24-data-sol-root-82e252cb-tmp/test_release_nonempty_three_da0/`。不修改产品、测试、版本或数据门禁来消除前置失败。

| phase | 主控独立PID | 固定源码 | 普通HTTP messenger send | trade/management/SCRM总行数 |
| --- | --- | --- | --- | --- |
| seed | 61224 | ecaabd2 | 2，旧submitted/unknown | 33 / 2 / 13 |
| upgrade | 55312 | a849729 | 1，仅新16首reply的合成confirmed | 98 / 5 / 25 |
| rollback | 53196 | ecaabd2 | 0 | 98 / 5 / 25 |
| reupgrade | 32048 | a849729 | 0 | 98 / 5 / 25 |

四个独立进程始终使用同一非空trade/management/SCRM三个路径，回退继续用升级后的原库，不还原before、不删新kind或换空库。每phase停止写者后分别做SQLite一致backup，共12份；按旧schema的主键和全部原列比较304条记录。10条合法变化被逐行精确限定：首次升级重存相同白名单1条、正常库存刷新lineage4条、公开策略变更及完整history1条、正常callback推进原会话时间1条，以及三个后续启动的schema时间各1条。不忽略整表、原body、原动作或原来源。

正常公开链生成并保留旧原文/outbox/submitted与unknown、策略和未完operations flow/member/wait/lease，以及13定向双状态、16双端跟进/额度/no_response/公开恢复audit、20名册/开关/巡检/计数/误报、21两业务键及64hex运输键/完整授权/SCRM原生双状态。再次升级撤reader/verifier后，旧request/action仅GET读回，机器POST、execute、provider和普通send均不增加。registry、个微、加人和客户池明确排除。原16组合夹具及各阶段误读失败见[作者分轮证据](24-full-regression-release.md)，不改写为产品问题或通过。

主控前后产品树和测试blob相同；19483/19484/18082/18079保护监听保持原四PID。最终静态报告`runtime/24-release-final-82e252cb-review.md`确认82的三个页面、九个helper、标准full及四槽函数与各自已接受基线逐字/AST相同，16/20/21资源退出后才backup；20真正的名册/controls/record/check/issue/audit每阶段19条原行、后两次38次比较全部相同，未把13定向记录混作20。主控实际12备份的第二只读审查核实hash、完整性、schema和全部行与JSON一致，并独立重建304次比较及10条例外；报告`runtime/24-data-root-artifacts-82e252cb-review.md`。两项均无新增阻断，本方可验包接受；06及正式依赖不因此关闭。

## 冻结入口与复现

最终82文件在T24真实Git根能完整收集12个参数实例，`--collect-only`为12 collected/1.35秒、exit0，工件`runtime/connectivity-acceptance/24-final-collect-82e252cb.log`。收集只核导入与节点，不替代前述实际执行。八个标准参数、三个页面及一个三库节点分别由各冻结对象实际验证，最终静态确认已接受部分未变，不将不同轮次累加为一轮12P。

三库节点要求从含两固定提交对象的真实Git检出根运行，不能在本仓库ignored子目录中的非Git archive快照内运行。可复现命令如下，使用显式隔离venv和具名合成回环端点；`CONNECTIVITY_RELEASE_BROWSER=1`仅打开本文件的实际headless Chrome节点：

```powershell
$releaseRoot = 'C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-24'
$releasePython = 'C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/venv/Scripts/python.exe'
Set-Location -LiteralPath $releaseRoot
Get-ChildItem Env: | Where-Object { $_.Name -match '^(TRADE_|MIDDLE_PLATFORM_|Q13_|SCRM_|ORCA_|WECOM_|WORKBENCH_|AUTOLOOP_|WEILING_|CONNECTIVITY_|NODE_OPTIONS$)' } | ForEach-Object { Remove-Item -LiteralPath ('Env:' + $_.Name) }
$env:PYTHONPATH = $releaseRoot
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:CONNECTIVITY_RELEASE_BROWSER = '1'
& $releasePython -X utf8 -m pytest -q -rs -p no:cacheprovider tests/test_workbench_connectivity_release.py
```

上述全文件命令是后续复现入口，本轮实际分块独立执行的命令、nodeid和结果以各XML/log为准，不冒称已合并重跑整个文件。三库主控轮另用独立`--basetemp`与`--junitxml`路径固定工件；浏览器轮仅选择对应页面nodeid。

## 源码、资产与构建身份

独立只读报告在协调树`runtime/24-source-identity-a849729.{json,md}`。固定产品58/58主要文件的Git blob、原字节SHA-256与长度复核一致，覆盖工作台HTML/JS/CSS、中台入口/业务/适配器及独立SCRM主程序/schema/收件箱资源/依赖；这是选定源码身份，不冒称完整安装包manifest。

| 组件 | a849729原字节SHA-256 |
| --- | --- |
| 工作台app.js | `fc201c24e2a6fd92c3cb508782ce11be60eda4e4bdf8ea8f20f6fb7a35d7701d` |
| 工作台admin.js | `915a8a16edfdfb82d38f390d4da2a7ead2f87ea7182b2b55ad446a863f3d4946` |
| 标准server.py | `7c6c436fb63d0e4a78ca0fdc0839d38b64bd013a6a8874bd4252bc5e7c50bd89` |
| SCRM主程序 | `2760648fb25977d56dd37a92aaa5c446c2d96a97ba7b62d44a25b2f0f80527c9` |
| SCRM原生用途模块 | `32bfd1a594420d790059e64fd39defa1422530122196bc2a9afbcd65bcfa77c5` |
| SCRM schema | `3a99677e5e0393baf8d26d9e14de79f867d56b42ec3f57c0219cd59089538fe7` |
| SCRM inbox.js | `d37b4882294b88c96e88b017d9db1a559026813abf5494efc55f720b7e203863` |

既有venv声明直接依赖版本均匹配：Flask3.1.2、gunicorn23.0.0、Pillow12.0.0、jsonschema4.26.0、openpyxl3.1.5、pytest8.4.0、playwright1.57.0、tzdata2026.6、cryptography46.0.3、PyMySQL1.1.1。metadata检查不等于所有依赖已执行或形成安装包；未安装依赖或构建容器。

prepare的静态允许范围为90文件：45根Python、1 requirements、1 phone_catalog、20 HTML/JS/CSS、6字体/许可/来源、14图标和3部署文件。**不含SCRM源码、schema、资产或运行时**；Compose只含hub/trade且未显式配置full/native，不能当完整connected/SCRM同版部署。SCRM历史1.0.106元数据不代表含本次源码的二进制。主控仅修README陈旧的“仅离线通道”说明和文档索引，不扩产品或部署模板。

## 交付收尾与保留边界

标准full/connected装配、八个正常/独立依赖参数、三类实际Chrome、非空三库四独立进程及最终同版增量审查已分别完成。选择性提交、唯一串行集成与开发分支/总PR精确读回由主控另记交付收据。各轮参数与不同blob数量不相加为最终整仓全绿；06与正式依赖未闭合，24不整票关闭。

06强阻塞单列；各票正式平台/模型/名册/独立用途/机器权限/买家认证/关联效果及独立收件人证据仍未核验。能力矩阵见[24-capability-matrix.md](24-capability-matrix.md)，逐真实消息/平台写模板见[25-live-acceptance-template.md](25-live-acceptance-template.md)。模板不构成25、main合并、部署或真实操作授权；强阻塞跳过不计通过。
