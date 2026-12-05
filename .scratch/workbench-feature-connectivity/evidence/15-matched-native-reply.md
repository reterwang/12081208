# 15 有匹配同条原生引用与 @：作者交付证据

本票沿用 Run `run_9a35a14b3d78`、唯一集成分支和总 PR #10，复用原 owner `/root/implement_17`。未创建新的远程 Task / Dispatch / PR。开工基线为 `f31a44dd882a74162be053caccc1c5036c569522`，独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-15`，分支 `codex/connectivity-local-15`。本记录是作者证据，不替代 Sol 独立双轴审查、集成验收或正式链路验收。

## 固定产品和范围

- 首候选产品及永久测试：`3246e139dee325e40c8778349967d9b5de80092c`。
- 修正候选产品及永久测试：`7520cdac2d9834d72a8d5ed583012a3e1a82b4f3`，保留原候选失败证据，含主控独立 Spec 的两组 P2 返修及基础设置用途 P3。所有提交含 `[skip ci]`。
- 最终固定产品及永久测试：`a67e715743d4a3d223ab1973c7d844269329da76`，补末目标读取后的本地商品资格收口、原14精确原因兼容及不同商品原帖引用配对。下述最终矩阵和实际浏览器均使用此版本。
- 实际产品 9 文件：中台 `config.py`、`server.py`、`runtime_readiness.py`、`wecom_group_channel.py`、`wecom_group_outbound.py`、`wecom_group_replies.py`、`web/workbench/admin.js`，SCRM `scrm_wecom_group_native.py`、`wecom_customer_service_demo.py`。
- 新增永久测试 `tests/test_workbench_connectivity_matched_native_reply.py`、`tests/test_workbench_matched_native_reply_ui.py`；没有改动既有测试断言或放宽旧恢复合同。
- `wecom_group_rules.py`、13 helpers / 人工 manager、business / API / remote / bridge / app / 商品入盘产品均未改。说明范围仅 `docs/integrations.md`、`integrations/scrm106/README.md` 与本记录。

## 主成功和隔离

合成 SCRM 持久原生 `11041` / accepted outbox，经标准 full `create_app`、真实 `TradeRecognizer` 配合脚本化模型、卖家入盘及可信本群覆盖、connected 正常设置和启用。先持久求购及等待，再判定 matched、首次冻结计划、具名双端组合机器入口、独立合成 sender / verifier、每件持久回执和正常规则页。合成机器服务使用随机 loopback，不调用真实模型、平台或群。

`first_lookup_matched` 独立许可，操作为 `native_mention_and_quote`；每条只 @ 持久求购的当前买家，同时引用另一卖家的完整原帖、原短链和原生 ID。首次持久计划前重读当前本群匹配，按最新、商品去重、最多三件；计划前新帖参与选择，计划后不换原帖、不换键、不补足整批。逐件 submitted / failed / unknown / not_sent 保留，未建动作的冻结项显示 `plan_not_completed`。普通消息替代和平台 execute 均为 0，`receiver_visible=false`。

标准工厂具名传入 `native_target_reader`、实际同一 backend 和 clock。只读复用13纯归一函数；完整技术名单及全部业务映射做两轮，包含已知但未批准的映射查重，未知或修订变化拒绝，名单顺序和观测时间变化允许。运输 contract 与目标 proof 分开保存；SCRM 独立核当前技术目标、卖家原帖和持久求购买家，不信任客户端自报买家或额外业务 mapper。

7520 修正：最后商品读取后再次完整两轮目标核对，精确比较被冻结目标；最终 SCRM identity / provider 读取后，以无外部 callback 的本地数据库读取复核双来源和求购 pending 引用，再调用 sender。JSON原请求与提供方回显严格保留布尔 / 整数区别；有限拒发 reason 准确读回。基础设置按实际 empty / matched / new_seller 用途分别标注配置和 observed 合同，不把 matched 误标无匹配或无 @。

后续独立 Spec 发现7520增加的尾目标读取仍能藏住新接受商品认领；在原replies锁内补本地稳定投影收口。最后查货之后保存原帖 / accepted source、08四个证据实体的稳定语义、同route已accepted相关潜在claim事件；最终target及gate后仅本地比较，变化拒原动作，不再读取外部mapper或循环查货。证据的metadata / read_at / observed_at不参与稳定语义，保留原帖和实质证据变化；不写认领或成交。另将新增判定contract guard限制matched，保留14 empty原有`native_quote_reserved_action_changed`原因。

默认中台 `wecom_matched_native_enabled=False`，SCRM组合许可未显式开启即拒绝，专用 sender / verifier / contract / target reader 四槽均为 None。单独 quote、人工单 @ 或其它用途不授组合权限；15不开放18 / 21。合成组合合同不能清除正式 `first_lookup_matched_contract` 缺项，arrivals 的组合通道仍缺。重启 / 中断 / 不明恢复只对原动作 GET，不重新目标读取后 POST。配置、正常回看和页刷新不新增目标 / 业务源读取或动作。

## 红绿和保留失败

工件均在本15树 ignored `runtime/connectivity-acceptance/`。历史结果分别归属其产品版本，不累计为最终通过数。

| 工件 | 实际结果 | 原因或验证内容 |
| --- | --- | --- |
| `15-red-01.xml` | 0P / 1F，3.15s | 标准 full 首成功首先因 Settings 缺组合开关而红。 |
| `15-red-02.xml` | 0P / 1F，3.70s | 工厂接通后，真实合成 loopback 能力请求被旧 SCRM 用途合同拒绝。 |
| `15-core-01.xml`、`15-core-02.xml` | 各 0P / 1F | 夹具求购被公开 handoff 标 recovery；改为正常提交前合成心跳，不放宽产品防回放。 |
| `15-core-03.xml` | 1P / 0F，3.84s | 标准 full 单件具名机器 POST、@ 买家和卖家完整引用、双端持久 submitted。 |
| `15-matrix-01.xml` | 120P / 11F，189.76s | 1项 claim 夹具误用 ignored 字段，改用原生 `1` 引用持久入站；10项旧 empty / new_seller 被额外 probe 改坏恢复时序，限制额外尾检查仅 matched，未改旧测试。 |
| `15-matrix-02.xml` | 112P / 4F，4 deselected，206.35s | 固定3246：3项拒发原因被中台折叠；1项同键 True 被误当整数1。7520补有限原因与严格JSON类型。 |
| `15-ui-node-initial.xml` → `15-ui-node-green.xml` | 1F → 1P | 测试最初要求产品未承诺的“不重试”字样；调整为实际正常提示，非产品红例。 |
| 主控 `15-spec-3246e139-independent.xml` | 2P / 3F，17.26s | 固定3246末catalog时，未批准重复映射 / unknown / identity修订未被尾部发现；不变、观测前进阳性通过。 |
| 主控 `15-spec-3246e139-scrm-tail.xml` | 2P / 1F，10.33s | 固定3246尾技术读取期间持久准确引用求购的回复仍可发；首技术读取阻断与不变阳性通过。 |
| `15-tail-fixes-01.xml` | 22P / 0F / 0S，64.26s | matrix02修正、provider bool echo、全局继承 / 分群覆盖版本、末catalog完整映射5项、SCRM尾技术 / 时间前进4项永久配对。 |
| `15-ui-runtime-purposes-red.xml` → `15-ui-runtime-purposes-green.xml` | 1F → 2P / 0F / 0S，1.42s | 基础设置用途标签先红后绿：6种配置 / observed组合及已有逐件回看。 |
| `15-final-seams-01.xml` | 292P / 1F，2 deselected，548.33s | 7520全15 / SCRM / 14 / 19 / 03 / 旧reply与页面接缝；唯一F是empty原拒发原因被新guard改变。 |
| `15-empty-contract-seam-red.xml` | 0P / 1F，4.60s | 原14测试独立复现上述精确reason兼容问题，未改旧测试。 |
| 主控7520末target认领probe | 2P / 1F，14.97s | durable unknown后，最终target reader期间正常原生`1`准确引用商品并accepted，旧候选仍provider1。 |
| `15-final-local-claim-red.xml` | 0P / 1F，4.63s | 新永久测试按同一末target相位复现准确pending claim漏检。 |
| `15-final-local-claim-green.xml` | 17P / 2F，55.07s | 本地投影已挡准确 / 已处理claim和下架；两个阳性夹具实际为unavailable，不能冒称无quote或已核实其它quote。 |
| `15-final-local-claim-positives-01.xml`、`15-final-local-claim-positives-02.xml` | 各 0P / 2F | 保留诊断：自然裸1被现SCRM解析为unavailable，不存在消息引用也仅unavailable，未改SCRM / 08规则来追求绿。 |
| `15-final-local-claim-green-02.xml` | 21P / 0F，61.68s | 本地投影11项、原两P2永久配对9项和empty精确原因1项；其中其它原帖阳性当时仍为同商品旧帖夹具。 |
| `15-foreign-product-quote-green.xml` | 1P / 0F，5.39s | 按主控要求仅改其它原帖夹具，两个不同product_id、各自短链与持久原帖，当前商品submitted一次，准确被认领的另一商品由08正常复核not_sent，整批mixed。产品未变。 |
| `15-final-a67-seams.xml` | 130P / 0F / 0S，352.60s | 固定a67：完整新matched后端矩阵、原14 `test_workbench_connectivity_first_lookup.py`、旧 `test_workbench_wecom_group_replies.py`；包含最终不同商品配对和原empty原因兼容。 |
| `15-browser-a67-01.xml` | 6P / 0F / 0S，256.49s | 固定a67：2Node断言和4实际Orca浏览器场景，包含逐件回执、正常刷新和重启只GET。 |

最终永久配对区分主链与补充边界：自然裸1和不存在引用属于unavailable / 无法排除目标的保守负例，并断言不写claimed / confirmed；真实持久两个不同商品的原帖，在末目标读取期间准确引用另一商品的`1`，不会挡当前商品，也不替换既有计划。另一商品经08正常复核已认领并拒发，整批mixed。`canonical_none`经正常源认证`POST /api/events`得到accepted，仅证明已有中台获准入口对已核实none不误挡，不是当前SCRM已解析无quote的证明，也没有store.put构造完成行。最终必要接缝和同产品实际浏览器均通过，未跑全仓；7520广接缝矩阵除已在a67最终矩阵中验证修正的empty精确原因外，未发生其它新失败，不将不同版本通过数累加。未查询、触发、重跑或等待 CI，未执行不计通过。

## 实际 Orca 浏览器

最终固定产品a67，显式 `ORCA_CONNECTIVITY_MATCHED_REPLY_BROWSER=1`，已现场核实 `ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`。仅借该工作树浏览器页登记，源码 / 服务 / 临时库来自本15树；自建随机 loopback，禁止19483 / 19484 / 18082 / 18079，不focus，密码stdin，finally关闭自建页和服务。

测试 `tests/test_workbench_matched_native_reply_ui.py::test_actual_connected_matched_reply_browser` 分1件、2件、3件全submitted及3件部分submitted / failed / unknown四场景。正常登录、保存1分钟等待 / 全天窗口 / 分群正文并启用，随后合成卖家原帖、求购、实际具名组合提交，展开每件买家目标 / 稳定修订 / 原帖完整正文 / 实际文案版本 / 有限回执，再刷新和重启核对原动作只读恢复。

最终证据目录 `runtime/connectivity-acceptance/15-browser-a67-01/`，子目录为 `submitted-1`、`submitted-2`、`submitted-3` 和 `mixed-three`。`15-browser-a67-01.xml`为6P / 0F / 0S，256.49s（2Node + 4实际浏览器）；随机回环分别5810 / 11886 / 8925 / 4682。四份receipt分别为1 / 2 / 3件全submitted及3件submitted / failed / unknown，具名组合sender调用数分别1 / 2 / 3 / 3，普通发送均0，receiver_visible=false，read_only_refresh / restart_get_only均true。每场39条浏览器命令均ok，四份cleanup均closed=true、server_thread_alive=false、cleanup_errors=[]。测试后现场读回四个临时端口全无监听、该登记工作树tab list为空。已实看单件、三件重启及部分失败重启截图，页面长行的完整逐件内容同时由真实DOM断言核对。

7520历史证据目录 `runtime/connectivity-acceptance/15-browser-7520cda-01/`：`15-browser-7520cda-01.xml`为6P / 0F / 0S，273.30s，随机回环6175 / 4657 / 3199 / 5069；清理通过。该历史结果只属7520，与a67最终结果分列，不累计通过数。

## 交付边界

当前仅票分支本地提交，尚未推送或合协调tip；本记录和两份说明独立提交，产品及永久测试冻结a67不变。等待 Sol 独立双轴和精确交付tip；未合main、未部署、未启真实规则、未读真库 / 凭据。正式组合请求、原帖命名空间、提供方受理 verifier、当前权威成员 / 业务映射来源、08完整认领 / 订单覆盖及25独立收件读回仍是外缺，合成成功不表示真实链路就绪。
