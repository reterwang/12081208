# 15 主控独立验收：有匹配同条原生引用与 @

Updated: 2026-12-05 11:44 Asia/Shanghai

## 当前结论

首候选尚未通过，不集成、不解锁，不增加当前17票代码/7票整票关闭数量。原owner `/root/implement_17` 在 `connectivity-local-15` 持原完整范围修复。CI本轮经用户明确豁免，不查询/触发/重跑/等待，未执行不计通过。正式组合契约/机器权限、当前成员和08覆盖外缺继续保留；不合main、不部署、不启真实规则、不读真库或真实外发。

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
