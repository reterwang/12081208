# 18 主控独立验收：同日到货一次推送

Updated: 2026-12-05 13:29 Asia/Shanghai

## 当前结论

固定产品cdb及说明7598已独立验收，交付7244经主控串行集成f706、集成后5项接缝/Node/diff及push精确读回通过，18完整锁释放。当前19票代码集成/7票整票关闭；正式外缺保留，不计正式开启。沿用Run `run_9a35a14b3d78`、唯一集成分支和总PR #10，本机子代理不伪造新Orca Task/Dispatch。CI经用户明确豁免，不查询/触发/重跑/等待，豁免不计通过。

## 基线与完整锁

- 15已验收产品集成 `e1727eb270e24d64064ae2595229702b8f97260b`，集成后6P、Node/diff和push精确读回后释放15全锁。
- 18独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-18`，分支 `codex/connectivity-local-18`，root及原owner `/root/implement_17` 分别现场核HEAD精确e172且clean后开工。不追协调文档tip。
- 完整10产品、具名测试及说明锁见 `../dispatch/18-same-day-arrivals.md`；replies/rules/business、08/13、API/remote/bridge/runtime/app默认只读。内部执行按不重叠整文件协作，唯一owner仍负责整票验收交付，不分组件解锁。
- 06/16/20实际共享整文件锁，完整等待；21待20，24最后。正式用途/组合/成员/08覆盖和25收件效果外缺继续传递，不新增虚假业务前置。

## Sol冻结方法与独立验收边界

- 独立purpose/kind `same_day_arrival`，双端默认关闭许可和SCRM四个默认None槽；不回落首查matched。wire顶层/action原4/6字段，arrival decision精确六字段，condition_version拒bool。
- P求购、A首次归因到货、Q选中原帖分别持久来源核对；A可不同Q。P/A/now同北京时间日，不额外强求Q同日。中台完整target/gate/epoch末轮后纯本地比较唯一{A,Q}；SCRM最后外部identity/provider后纯DB核三来源及pending，不再外部reader。
- 原可信empty版本/启用实例与本次新计划文案版本分别核对；03真实group_version保持，不以无关保存无条件作废empty，也不要求已冻结action跨版本继续有效。计划前最新最多三件按商品去重，持久完整action后不补位、不换帖/键。
- 静默waiting须本用途及其它资格完整；缺用途not_sent后不因以后补许可补发。同日开窗重核，跨日只按既有时限出建议；首查和新卖家不继承waiting。
- 独立验收固定产品及适用关键相邻、正常页面配置→持久SCRM/outbox→标准full empty→首次新帖归因→原runner→双端机器→合成provider→逐件回执。核1/2/3件、trigger不同quote、来源/claim/晚到回复/条件/成员/文案变化、并发/中断/重启、最终同产品实际Orca浏览器及清理。读页不外部查源/发送，submitted仅受理。

以下按固定版本记录实际独立验收；历史准备和阶段失败仍分别保留，不把准备笔记当测试证据。不合main、不部署、不启真实规则、不读真库/凭据、不调真实模型/平台/飞书或群。

## 作者阶段证据

作者回报首红 `runtime/connectivity-acceptance/18-red-01.xml`：标准full正常主链在Settings尚缺wecom_arrival_native_enabled处 **1F/3.02秒**。仍在完整范围补实现，尚无固定产品；此为作者阶段结果，不算主控独立验收或通过。中台/SCRM/UI内部按不重叠完整文件执行，唯一owner统一整票交付。

作者首主链绿 `18-core-01.xml` **1P/4.34秒**：正常connected配置及lookup/followup启用、持久SCRM求购完整empty与14独立回执、新帖正常识别/08首次归因、原runner、same_day_arrival双端组合、一次provider及页面读回，普通发送0。作者首矩阵 **47P/4F** 分列保留：3F为多batch模型夹具仅给首批响应导致StopIteration，后续4项夹具诊断4P；另一F为旧recovery测试仍期待进入waiting及后续换fresh quote。

主控已独立读取固定e172的具名旧例 `tests/test_workbench_wecom_group_arrival_push.py::test_recovered_arrival_does_not_push_even_if_later_recheck_can_quote_a_fresh_post`，确认原最终目的仍是恢复来源零channel。按已冻结恢复来源不得waiting/补发及不重建计划合同，批准仅在已授该测试范围准确升级为即时not_sent、保留原recovery trigger、后续新帖/开窗零action/零provider；不删除原输入或放松业务起点/08。作者组件120P及旧15/19精确接缝7P另列，尚未作为主控固定产品验收。

作者首浏览器回报两Node通过、两实际场景失败（101.23秒）：单件已到submitted后夹具错误读product_id，三件遇上述批次夹具；原工件和清理保留，不计实际browser通过。最终仅保留两场本票必要代表，不机械重做15四场；最终固定产品/整票矩阵、独立两轴和同版浏览器待收。

## 18收口方法澄清

作者阶段核心矩阵28P/106.58秒、相邻48P/1F/47.84秒分别保留。后者唯一F为旧waiting跨resume正确零channel，但未尝试动作投影仍显示plan_not_completed；应继承row的runtime_trigger_not_current终止原因，作者在本票snapshot最小修复，不放宽02断言，尚非主控固定产品验收。

组件静态审查指出两处合同歧义，Sol核实际代码后冻结：开窗消费已冻结waiting完整动作，在P/A及其它整批资格有效时，非A的某个Q失效由逐件attempt拒该项，其余冻结项继续复核，不换帖/键/补批；A失效仍整批终止，尚在静默的资格变化按原终止规则。新增公开[Q,A]配对必须保留。arrival不使用旧identity.trigger，持久P/A IDs及transition.match、本票_prepare原帖逐字段和outbound A accepted/current核对已满足三来源方法；协调dispatch误写的trigger字段要求已纠正，与此前只读wire笔记一致，未扩大产品范围。

## 固定产品与独立验收

- 产品及永久测试 `cdbaf8ee3866d68959c2ebf85aad5723bd697793`，唯一parent精确e172；完整8产品/4测试、1441新增/93删除均在本票完整锁内，server/arrivals/replies/08/13产品未改，diff检查通过。主控用git archive固定到ignored `runtime/connectivity-acceptance/18-cdbaf8e-sol`，没有复制可变票树或未提交源码。
- 主控独立核心/页面Node/原arrival_push/native矩阵 **182P/0F/0E/0S，285.805秒**，两actual浏览器按-k明确另行执行而deselected，不记跳过或通过。XML/log为 `runtime/connectivity-acceptance/18-cdbaf8e-sol.xml/.log`。
- 主控独立02恢复及03无关文案接缝 **10P/0F/0E/0S，11.94秒**，同固定产品，工件 `18-cdbaf8e-sol-seams.xml/.log`；覆盖旧求购可消费恢复后新到货、waiting不跨resume、无关保存后原empty仍有效。Node语法通过。
- Spec轴完整产品审查0发现，并在同archive独立公开配对 **5P/0F/0E/0S，11.556秒**（开窗仅Q拒发、前一日Q合法、最终provider后三来源末核）；工件 `18-spec-targeted-cdbaf8e.xml`。该5项与矩阵有重叠，单列不相加。Standards轴硬违反0、需报告判断0；用途分源、两端校验与末门禁属于冻结合同，不因去重而合并。
- 说明提交 `7598d76319a171af597699da05b63d3a51353185`，唯一parent cdb，只有两份说明和本票作者证据；产品及永久测试零diff。两轴说明增量均0发现，历史48P/1F、终止投影3P/2S、waiting20P/2S及最终浏览器4P逐份XML核实，不跨版本累计。

## 同产品实际浏览器及清理

作者在固定cdb执行最终 **4P/0F/0E/0S，156.118秒**，其中2Node及仅2actual。主控自行解析XML、两份receipt/journal/cleanup并逐张目视全部7图；单件inherit完整empty→静默waiting→当日09:00开窗submitted1，三件override逐件submitted/failed/unknown。每件保留原求购/empty/触发A、选中Q及目标proof、实际文案及版本；普通消息0、receiver_visible=false，刷新只读与restart_get_only均true。

工件在18票树ignored `runtime/connectivity-acceptance/18-browser-cdbaf8e-01/`，子目录 `waiting-1-submitted-inherit` 4图/50条命令、`open-3-partial-override` 3图/45条命令，非ok及error均0。两份cleanup均closed=true/server_thread_alive=false/cleanup_errors=[]，主控现场核随机8030/2592无监听；只关闭自建页/服务，未碰受管实例。

正式主动组合请求/消息命名空间、受理verifier、当前权威成员/业务映射、08覆盖及独立arrival用途许可仍缺；25收件效果未执行。本票隔离代码通过不等于真实功能全开。下一步合指定协调tip后原分支交付，主控核完整parents/范围及产品一致、串行集成必要接缝、push精确读回后才解锁并接06。

## 交付、唯一串行集成与解锁

作者最终交付 `7244d212e33fa887e1c8f9aee852e27000c6e44a` 的两个parents精确为说明7598与协调tip `c6ad845b5f471ca557e000c962e68473ff3ca2d0`。主控从正式远端原分支 `codex/connectivity-local-18` 精确读回该SHA；15个作者文件与7598、9个协调文件与c6ad逐项diff为空，完整范围/diff通过。作者合后必要3项接缝 **3P/0F/0E/0S，12.840秒**，已解析其XML，不替代主控复验。

主控唯一串行集成 `f7067a8144b3998886e3fe21389000eebdf12472`，无冲突且完整tree与7244一致。集成后正常arrival、开窗仅Q拒、provider中断后原键GET及02两个恢复接缝 **5P/0F/0E/0S，13.161秒**，Node/diff通过；工件 `runtime/connectivity-acceptance/18-sol-integrated-f7067a8.xml/.log`。开发分支已push并ls-remote精确读回f706，协调树clean，至此释放18完整产品/测试/说明锁。06从该精确已验收产品独立整票接力；不重跑CI、合main、部署或启真实规则，正式缺项继续保留。
