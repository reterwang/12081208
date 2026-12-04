# 03: 有效文案到实际正文

**What to build:** 运营保存全局默认或分群文案后，页面展示实际使用的文案、来源和版本，预览与随后业务动作的正文一致。

**Blocked by:** None (can start immediately).

Status: ready-for-agent

CI: 本轮经用户明确豁免，未执行/未通过不阻塞且不计通过；后续提交适用时加`[skip ci]`，必要独立审查和测试不减少。见[当前决定](../decision-ci-waiver-2026-12-04.md)。

Execution: 首交付P2不接纳，原Worker返工；当前asus16 Task `task_e106bc71f832` / Dispatch `ctx_984395a55594`，followUpOf原`ctx_21fa2e95e77a`，固定开工基线`ed4289e54f690e996c2328b3fb641882c957e5fd`及原工作树`C:/Users/Administrator/orca/workspaces/automated-group-operations/houndshark`不变。原交付`refs/heads/feat-03-effective-copy@232fad0c6fbc3071bdee25d5723c1f803ff738ce`已精确核对，Sol516 pytest通过/1独立SCRM按需浏览器跳过，但无关配置变化阻断合法新到货已双轴动态确证，未集成/解锁。完整锁见原派单及`../dispatch/03-rework-first-reply-freshness.md`，仅增首查group_replies守卫单文件，仍到Sol验收/集成复验/push读回后释放；不等待CI。证据`../evidence/03-sol-acceptance.md`。

**规格覆盖：** US04–08、US23、US30、US49；T02、T09。

- [ ] 正常配置入口明确区分继承全局默认和分群覆盖；有匹配、无匹配及新卖家文案读写持久且有版本，旧分群有效值原样保留。
- [ ] 预览和提交使用相同有效值与渲染规则；不以空白正文表达继承，保存本身不启用或发送，也不改变引用、@和目标范围。
- [ ] 从当前样本求购链路的正常配置入口改文案，以隔离通道捕获随后新触发的实际提交正文，证明硬编码不再覆盖配置；固定样本声明仍必带。
- [ ] 全局/分群优先级、版本冲突、重启保持、非法正文和缺依赖均有行为验证；仅断言详情预览改变不算通过。
- [ ] 向后续首查、到货和新卖家消费者提供相同渲染规则，各消费者在自己的票验实际正文；整改正文继续固定，不开放自由编辑。
