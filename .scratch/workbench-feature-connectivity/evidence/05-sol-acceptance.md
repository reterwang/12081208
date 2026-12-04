# 05 主控独立验收

日期：2026-12-05，Asia/Shanghai。沿用 Run `run_9a35a14b3d78`、唯一开发集成分支和总 PR #10。当前为验收记录，尚未接纳、集成或解锁。

## 固定版本和范围

- 开工基线：`1c4f20ca7306828453c24e0961f3b6c48b614aaa`。
- 首次冻结产品和测试：`ea546550541c5d6486622be0e62b6befc190d0a7`，是上述基线的直接子提交。
- 主控核对全部12文件均在05获准范围：7产品、3新增专项、2个既有原帖/归属测试。基线祖先、完整范围和 diff 检查通过。
- 主控通过 `git archive` 取得固定快照，在忽略的 `runtime/connectivity-acceptance/05-ea54655/` 验证；没有依赖可变票树或原脏目录。

## 已执行的独立验证

首次冻结版的卖货schema/逐帖逐件、标准full持久SCRM来源、connected正常详情、页面接线及既有原帖/归属专项，加主控原非有限数字探针，**152 passed、0 failed/skipped、51.12秒**。报告位于忽略的 `runtime/connectivity-acceptance/05-ea54655-sol.xml`。

先前主控在05实现中通过公开SCRM→full→connected复现 NaN/Infinity 导致整批识别不能持久化，合法澄清也丢失，原探针 **2 failed、4.15秒**。作者已将非法数保留为明确JSON安全标记并增加永久反例；上述固定版独立验证包含原探针复验及新永久反例，不能把历史失败删除或称为从未失败。

独立只读reviewer随后发现总价语义反例。主控在同一固定快照用合成持久SCRM callback/outbox、标准 `create_app(settings, trade_adapters=...)` full 和 connected 详情实测：原文为两台商品的「总价3000元」或「打包价3000元」，模型 `quoted_price=3000` 和对应逐字依据被接受为 `recognized`。两例本应保留原话待核，不能将总价当成单价，亦不能自行按数量换算。独立探针 **2 failed、3.64秒**，位于 `runtime/connectivity-acceptance/05-sol-probes/test_total_seller_price.py`；失败报告同目录 `total-price-before.xml`。

因此首版暂不接纳，05保留完整锁，已交原owner在原票树最小返工。要求永久覆盖总价/打包/合计/总计同根语义、保留明确单价正例及同批其它合法意图；不扩展10平台执行。作者前版实际浏览器为1 passed，但不能代替返工后最终产品浏览器。

## 当前结论

等待新固定产品SHA、受影响专项及最终实际浏览器，再由主控独立复验、串行集成和精确push读回。上述152项通过不抵消公开反例失败，不据Worker完成消息释放锁。

CI继续按用户决定豁免，未运行不计通过。没有 main 合并、受管部署、真实模型/平台写入/通知/群外发；正式依赖和25授权边界不变。
