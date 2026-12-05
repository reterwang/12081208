# 15 主控独立验收：有匹配同条原生引用与 @

Updated: 2026-12-05 12:34 Asia/Shanghai

## 当前结论

最终固定产品a67的三组P2均已独立闭环，Spec及Standards产品和说明轴通过；主控专项、必要相邻、同产品四场实际browser、交付及串行集成后6项接缝均通过。集成e172已push精确读回，完整15代码锁释放，当前18票代码验收/7票整票关闭，自动接18。原owner `/root/implement_17` 的15交付保留在 `connectivity-local-15`。CI本轮经用户明确豁免，不查询/触发/重跑/等待，未执行不计通过。正式组合契约/机器权限、当前成员和08覆盖外缺继续保留；不合main、不部署、不启真实规则、不读真库或真实外发。

## 固定范围与阶段历史

- 开工基线 `f31a44dd882a74162be053caccc1c5036c569522`；首固定候选 `3246e139dee325e40c8778349967d9b5de80092c`，单parent精确基线，仅3246e13一提交，带`[skip ci]`。
- 主控核实际11文件：9产品及两新测试，1128增/75删，均在dispatch/15锁内，wecom_group_rules无需改。`git diff --check`通过；固定git archive为主控ignored `runtime/connectivity-acceptance/15-sol-3246e139`，不消费作者dirty代码。
- 作者回报最初红例1F/3.15秒（尚无matched独立Settings）、红02 1F/3.70秒（SCRM严格字段拒绝组合），单件主链1P/3.84秒。core01/02另两次夹具心跳过期导致recovery，作者通过正常deliver_once保活修正，未放宽业务起点；上述为作者历史，非主控当前版本验收。
- 作者首轮matrix01 120P/11F/189.76秒：claim反例用错reader字段1F；旧empty/new_seller恢复契约被额外probe扰动10F。候选3246已将额外tail check限定matched并保留原用途路径；首轮失败不抹去，也不累计为3246全量。

## 主控固定候选专项

主控在独立archive清继承敏感前缀、设置PYTHONDONTWRITEBYTECODE、禁pytest cache，仅跑两新专项并排除另行执行的实际browser。

- `15-sol-3246-special.xml`：**40 passed、4 failed、4 deselected，140.11秒**，0 errors；4个deselected为待单独运行的实际浏览器参数，非通过或跳过。
- 三项拒发原因读回失败：durable unknown后成员/权限变化及求购回复交接已被SCRM准确not_sent且零provider调用，中台有限reason集合折叠成native_quote_not_submitted，丢失实际拒发原因。
- 一项同键严格类型失败：condition_version由整数1改为布尔True，Python相等比较把变更请求当原request返回200；新键严格schema原本拒绝，不涉及重复provider提交。作者已独立定位有限reason及canonical JSON精确比较修正，待固定新SHA验收。

## 两轴独立审查

### Standards（3246）

硬文档违反0；判断项1个P2。新增SCRM有限原因未同步运输读回集合，possible Shotgun Surgery已有上列可复现后果；保持有限载荷过滤，在原owner最小补齐。其它最小范围、默认关闭、纯helper复用、独立组件、SCRM不读业务mapper及原键GET路径无阻断。未为smell要求额外抽象。

### Spec（3246）

独立公开配对 `runtime/15-spec-3246e139-independent.xml`：**2P/3F，17.26秒**。已有原planned+unknown、第二次prepare完成四次中台target读取且provider尚为0时，最后catalog读源中分别令另一当前成员映射为买家merchant但approved=False、identity_source=None、或identity版本v1→v2，均仍provider1/submitted；不变及仅observed_at前进保持阳性。

根因是完整target两轮之后还有最终_lookup，末尾_gate只核买家本人和epoch，遗漏其它当前成员的已知负向/unknown/稳定修订变化。已交原owner，Sol冻结原范围最小修复：最终商品/来源读后重核完整有限target稳定投影，与冻结/预留action目标revision/proof精确比较，复核读取前后保留业务/条件/晚到回复/文案/暂停守卫；不换目标/键、不改13helper、不引入无界循环，时间前进阳性保持。

Spec随后追加独立 `runtime/15-spec-3246e139-scrm-tail.xml`：**2P/1F，10.33秒**。已有SCRM unknown占位，双来源/pending核对之后的末技术reader中，正常合成回调持久化准确引用买家求购的晚到回复而尚未交接，仍provider1/submitted；同回复在首技术读注入正确零provider，不变阳性通过。原owner已获最小修复决定：末技术、身份probe和预期provider读取后，在sender之前最终复核双持久来源/pending，尽量使末核为不调用外部reader的DB读取；保留14/19原恢复合同，不把业务mapper引入SCRM。两组具名公开probe均在主控ignored `runtime/15-spec-3246e139-probes.py`，产品未由审查者改动。

本节两轴结论分别保留，矩阵有重叠不累计；新固定SHA、公开反例修复配对、必要相邻、最终同产品实际浏览器及交付集成均待完成。

## 修正候选7520cdac：旧问题闭环，新增P2返修

- 固定产品 `7520cdac2d9834d72a8d5ed583012a3e1a82b4f3`，parent精确3246；6文件230增/10删及diff通过。固定archive `runtime/connectivity-acceptance/15-sol-7520cdac`，未消费作者dirty代码。修复有限reason读回、canonical JSON精确request/echo、最后catalog后的完整target复核、SCRM末provider/identity读取后的纯DB来源复核，以及用途标签P3。
- 主控独立新matched专项、两项Node页面及既有SCRM native全文件：`15-sol-7520-special.xml`，**129P、0F/0E/0S、4个实际browser另行，301.71秒**；Node admin语法通过。该矩阵没有覆盖下述新反例，不能据此通过15。
- Standards固定增量硬违反0/新增判断0；原有限原因P2静态闭环，未消费dirty说明。Spec原公开probe原文**8P/34.87秒**，但历史脚本candidate字符串仍3246，实际使用7520archive；新增target读改变旧数字相位后，另以durable unknown之后第2次catalog精确定位末轮，**5P/22.78秒**，三种映射负向均拒绝、不变/仅时间前进阳性通过。SCRM首/尾技术读晚到求购回复配对通过，原两P2闭环。
- 作者7520实际浏览器回报**6P/273.30秒**（2个Node及1/2/3件全submitted、3件partial四场实际浏览器），工件在作者树 `runtime/connectivity-acceptance/15-browser-7520cda-01`。主控尚未解析全部步骤、逐图或核清理；产品还需修正，仅保留该版本历史，不冒作最终产品browser通过。
- 作者旧seams另定位回归：通用新增contract guard把14 empty原`native_quote_reserved_action_changed`改成`native_quote_contract_changed`。主控同意仅将新增guard限matched，保持旧测试原意，不修改期待规避；完整矩阵结果待回传。

### 新P2：最后target读取期间持久化准确商品认领仍提交

Spec独立公开配对 `runtime/15-spec-7520cdac-final-target-product.xml`：**2P/1F、14.97秒**。在已有冻结action、持久unknown、第二次catalog完成且provider为0的新增第7次中台target读期间，经正常合成原生回调准确引用卖家商品帖发送独立`1`并交接；同中台已accepted，仍provider1/submitted。随后正常HTTP复核同帖确认为`recommendation=excluded, first_sale=claimed`。不变与仅时间前进阳性通过。强化已接受来源证据的同一失败单例另**1F/6.20秒**，不抹去首轮矩阵。具名probe为`runtime/15-spec-7520cdac-final-product-probes.py`，完整独立记录为`runtime/15-spec-review.md`。

Sol确认原owner仅在replies原锁加本地稳定商品投影：最后_lookup后保存原帖store及不可变accepted来源、08持久证据稳定语义、同route已accepted且潜在准确引用该帖的claim事件；最终target及gate后仅读本地再比较，相关变化拒绝原动作。去除仅持久metadata/read_at/observed_at造成的时间噪声；无quote的`1`和明确其它帖引用保持阳性，无法排除目标的quote保守拒发但不标成交。不调用可能外部_resolve的claim_gaps，不继续交替外部lookup/target，不改08/13、不补位、不换键、不扩锁。原两组P2及新增claim/unchanged/time-forward/no-quote/other-quote配对作为固定新产品验收要求。

## 最终产品a67：固定增量验收中

- 产品/永久配对 `a67e715743d4a3d223ab1973c7d844269329da76`，parent精确7520，只改replies和本票新测试两文件144增/1删；主控已核parents/完整diff/范围及固定archive `runtime/connectivity-acceptance/15-sol-a67e7157`。无08/13改动，本地投影只读store，empty提前contract guard仅限matched。
- 作者旧seams `15-final-seams-01.xml`实际292P/1F/2 deselected、548.33秒，唯一F为empty原因回归；独立红例1F/4.60秒。新本地claim红例1F/4.63秒。初绿19项17P/2F及两次夹具诊断2F保留：SCRM自然裸`1`和不存在msg的引用实际均为unavailable，不能冒作none或已核实其它帖。Sol决定这些按无法排除目标保守拒发但不标认领/成交；已核实none仅通过获准POST /api/events补充入口，不冒称当前SCRM解析已证明无quote。真正其它帖阳性用不同商品/原短链的持久帖与准确native quote。
- 作者绿集 `15-final-local-claim-green-02.xml`为21P/61.68秒；随后仅将其它帖夹具更正为不同product_id的两件计划，当前未认领商品submitted、另一商品被08正常认领排除/mixed，单例1P/5.39秒。其余20未机械重跑，分列保留，不累计成另一份最终全量。
- Standards固定a67增量：硬违反0/新增判断0，本轴无阻断；递归稳定投影保留当前08商品/来源/覆盖/可售/claim/发货语义，精确accepted/batch/原payload限定来源，未外部读或写成交。Spec原8+正确末catalog5+准确claim配对3独立16P/62.07秒，工件`runtime/15-spec-a67e7157-original-and-exact.xml`；原三组P2闭环，历史脚本元数据版本区别保留，补充公开边界尚在执行。
- 主控固定a67旧empty成功、占位contract变化及送前contract绑定四配对，独立6P/18.83秒，`15-sol-a67e7157-empty-seams.xml`；Node admin语法通过。本票最终专项、作者必要相邻、同产品四场实际browser、固定说明及交付/集成仍待完成，不提前解锁或增加完成票数。

### a67产品轴最终结果

- 主控固定a67全matched专项及两Node正常页面：`15-sol-a67e7157-special.xml`，**68P/0F/0E、4个按需browser跳过，256.43秒**。本轮筛选词未排中实际函数名，因此四场表现为skip而非deselected；不计通过、不重跑已通过68项，四场由作者在同产品显式执行后分别验收。主控已实际解析XML。
- 作者新matched后端、原14 first_lookup及旧wecom_group_replies三文件最终矩阵 `15-final-a67-seams.xml`：**130P/0F/0E/0S，352.60秒**；主控已实际解析XML并核三个classname。未机械重复7520未再改的SCRM/new_seller/reply_text全矩阵；7520结果及其早期失败分列保留。
- Spec最终原/精确探针16P之外，明确canonical none获准入口、真实其它商品quote、unavailable reference保守拒发且不标认领及旧empty原因独立补充**4P/0F/0E/0S、20.446秒**，`15-spec-a67e7157-boundaries-and-empty.xml`已解析。三组P2全部闭环，无新P1/P2/缺失/越围；不冒认Browser或正式外缺。Standards产品轴硬违反0/新增判断0，无阻断。两轴固定说明审查仍待新SHA。

## 最终浏览器、固定说明及交付集成

- 固定说明提交 `15a1e4b93cfec20f663a23684ab3d975ff197945` 的parent精确a67，仅两份接入说明和作者evidence；独立Spec无新P1/P2/遗漏/越围，Standards硬违反0/判断0。正式提供方、用途权限、当前成员/08覆盖及独立收件效果仍未就绪，未把隔离受理写成正式开启。
- 作者同a67产品显式浏览器 `15-browser-a67-01.xml`：**6P/0F/0E/0S，256.490秒**，分为两Node和四场实际Orca浏览器。主控已解析四份journal/receipt/cleanup、逐张检查8图；每场39步/0error。1/2/3件分别submitted×1/2/3，partial为submitted/failed/unknown，native_calls分别1/2/3/3；普通发送0、receiver_visible=false、read_only_refresh=true、restart_get_only=true。
- 四场随机回环端口5810/11886/8925/4682，均closed=true、server_thread_alive=false、cleanup_errors=[]，主控现场核listeners=0。最终工件位于作者树 `runtime/connectivity-acceptance/15-browser-a67-01/`，与7520历史浏览器分开，不跨产品累计。
- 最终普通no-ff交付 `dccf93315a14660567380da5dfae4630784a54b3`：first parent=15a1，second parent=`d399ef981f743c323c4f9a9015709aa8e290456f`。14作者文件逐项blob等于15a1，11协调文件逐项等于d399，相对协调14文件1578增/84删；范围、diff、干净状态与作者远端精确读回通过。
- 主控唯一串行集成 `e1727eb270e24d64064ae2595229702b8f97260b`，完整tree等于上述交付；独立集成后 `15-sol-integrated-e1727eb.xml` **6P/0F/0E/0S，20.579秒**，覆盖正常matched、逐件partial、末target准确claim、原键中断GET恢复、14原动作contract绑定与empty标准full成功。Node admin语法及diff通过。
- 2026-12-05 12:34已推唯一集成分支，并由主控 `ls-remote` 精确读回e172；完整15锁释放。当前代码已验收18/24，整票关闭仍7/24，15正式依赖和25收件效果不计通过。继续整票18，不等待CI或用户批次命令。
