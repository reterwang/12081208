# 21 商品帖原生整改提醒：主控验收记录

当前状态：实施中，尚无整票固定候选、主控独立矩阵或集成；代码集成仍21票，整票关闭仍7票。以下作者自测及局部冻结审查不算21接受，也不解除完整锁。06按用户要求冻结跳过，其余独立工作继续；不用Orca或查询CI，不合main、不部署、不执行25。

## 固定基线与范围

- 固定基线：已接受20的集成 `70de08c8aa10bd645fdda097b3fbc9cb23dc387c`，协调文档HEAD `9a11071739f016b9f8c1f05bfc75aadd38cfd9d1`。
- 独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-21`，分支 `codex/connectivity-local-21`，唯一完整owner `/root/followup_prepare`，内部SCRM/transport不重叠分工。本机建树HEAD/clean已核；作者不自行提交推送，最终冻结blob由主控固定候选。
- 完整合同及授权路径见 `dispatch/21-native-correction.md`，含独立purpose、精确6/6/5/4字段、member-only作者、固定正文、双端默认关闭、入站提醒代次、纯本地末核与公开误报窄锁。无业务merchant、帖不可推荐及send_enabled=False不能阻断合法独立整改。

## 作者首红及实施中结果

以下均为作者来信，主控尚未在整票固定产品独立复验；不累计为最终版数量。

- 标准full构造、持久SCRM来源及具名合成provider已齐备，正常connected确认员工→开巡检→独立提醒PUT返回503，reason=`patrol_native_correction_21_missing`，真实首红 **1 failed / 2.28秒**。此前两次本地HTTP helper锁端口错误为fixture setup，另列，不算产品首红。
- 完整正常链已转绿 **1 passed / 3.42秒**：正常connected分别启巡检/提醒→持久SCRM callback/outbox→真实classifier/商品链接判据→一次违规计数→同条原生quote+@合成provider→持久回执。主阳性无业务merchant、send_enabled=False、普通messenger及backend执行均0，固定正文含“我们的”。尚待并发/防重/故障配对、readiness/UI及actual Chrome。
- transport执行者报告局部合同 **65 passed**；SCRM执行者先局部 **53 passed**，后冻结四文件完整native机器 **192 passed / 219.57秒**（新增72整改及原120相邻）。这是子任务测试，不能代替主控最终矩阵。
- SCRM局部冻结blob：`scrm_wecom_group_native.py=10892dbd9b4ac6bb3b0c7cbf25f01411bf093274`；`wecom_customer_service_demo.py=c52464c2d574170fbd6b175d7b8397f36beb21ce`；组件README `0ed35914b6a0f4cbd5964310431a487d20d74d6f`；`test_scrm_wecom_group_native.py=a8db49eee69ae8715a34e5c96543fb242a99ae84`。主控启动 `/root/review21_scrm` 只审该四blob，不消费其它未冻结dirty产品；整票冻结后仍须按候选SHA独立两轴及必要矩阵。
- transport冻结五blob及65P/21.34秒已收，主控 `/root/review21_transport` 使用70de加上述四SCRM/五运输blob隔离快照审查其它用途。作者一次误选四完整邻接文件，进度21%处出现三F后中断、无traceback；结果只记未定位失败/中断，不计通过。主控另择精确接缝定位，不无理由重跑四大文件。
- 作者公开HTTP并发首跑 **11 passed / 5 failed / 52.81秒**：technical/末目录关巡检和关提醒四组通过。三个误报500为Remote新分支漏import re；两个capability关停PUT已200，但随后GET controls再次读native能力而等待SCRM锁。原owner仅在原Remote范围补import、posting view关闭提醒时不重复读native能力，重新启用仍完整live校验；冻结九blob未变。失败保留，尚不算闭环或接受。

## 公开误报并发验证细化

现有detail读取持有完整run锁，不为验证扩无锁detail。允许正常真实HTTP误报POST在native外部预检放行前返回持久新issue（resolved/mark_false_positive、真实actor、原reason及版本+1），随后原双版本再次POST409，作为公开提交/CAS读回。放行后再GET state核原posting记录版本/原因/审计、计数扣除及零provider提交。认证、CSRF、双版本检查和纯本地末核不放宽。

## 待验收与接力

等作者完整冻结路径/blob，主控固定SHA、核实际diff/范围，分别开展规格/标准独立审查及同产品必要矩阵/actual Chrome。关闭/误报/撤route/离群重入/client改变必须在外部预检期间公开完成后零提交；旧业务键占位和unknown/中断仅原键GET核对，不能换hash重发。各旧用途保持严格形状和权限。

21独立接受、串行集成、接缝与push精确读回后立即接24可验范围，不逐批询问。24已另补70de能力矩阵/20及16持久对象、三类headless页面准备；尚未执行24。正式组合协议、当前原作者/可@、20名册判据、机器route/整改用途及25独立效果保留缺项，不把合成submitted写成送达或正式已开。
