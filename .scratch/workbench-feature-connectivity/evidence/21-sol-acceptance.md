# 21 商品帖原生整改提醒：主控验收记录

当前状态：最终274003b已完成readiness P2修复、主控同产品专项/实际Chrome及两轴增量，隔离代码独立接受并唯一串行集成为a849729，集成接缝及push精确读回通过，21完整锁释放。代码集成22票，整票关闭仍7票。06按用户要求冻结跳过，24已从接受的a849729本机接力；不用Orca或查询CI，不合main、不部署、不执行25。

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

## 首固定候选

- 作者完整停写停测后，主控逐20路径/blob及完整变更集合核对，固定 `396d995171481de82e0a73623690781435e4bb28`，parent精确70de，票树clean。13产品、四测试、两说明和作者证据均在授权范围，原九blob未变；主控候选未据此接受或集成。冻结manifest为忽略 `runtime/21-frozen-blobs.json`。
- 作者最终两新文件 **36 passed / 94.72秒，0失败/跳过**，显式 `CONNECTIVITY_CORRECTION_BROWSER=1`；九组真实HTTP并发包含其中，不再累计。必要接缝 **16 passed / 14.55秒** 分列。20原精确21missing用例已过，原fixture未配置整改故仍正确缺项，未改20测试。
- 主控已实际看作者同轮pytest-1293 PNG：原待办、原文/作者、精确“我们的”正文、同条组合、业务/原生两键及合成来源可见，未称真实群送达。PNG SHA256 `994A5653D33C1854AB650D8180D20E0E8B9324FCF71236D1D6B939DEB59D90C3`；HTML/trace及路径见作者证据。此前误认为1293是前轮已更正，1291才是34P1F历史。
- Spec的SCRM子集39P/45秒、运输子集12P/35.34秒、65P/21.15秒及23P/73.33秒均结束exit0，对应70de+冻结blob。Standards局部0硬违反、一项非阻断possible Repeated Switches。最终两轴正在396的剩余11路径做增量，不把子集称为整票接受。
- 主控独立必要矩阵首跑因指定basetemp的父runtime不存在，**4 passed / 70 setup errors / 2.98秒**；原XML/log `runtime/connectivity-acceptance/21-sol-396d995.{xml,log}`保留。这是主控测试路径错误，未执行对应产品分支，不算产品红或通过。创建独立父目录后原74用例命令同396重跑，另跑原matched/arrival/empty三文件剩余必要用例定位旧中断三F，不重复未变SCRM192。最终真实结果待实际退出后追加。
- 主控同396必要矩阵已实际exit0：**74 passed / 159.21秒，0失败/错误/跳过**，`runtime/connectivity-acceptance/21-sol-396d995-final.{xml,log}`。覆盖两新文件含actual Chrome、20全部专项、legacy巡检、计数Node、认证/CSRF/Remote、01独立缺项继续、02暂停/账号及matched/arrival/empty/new_seller四旧用途主成功。两份Node语法、diff及票树clean已核。主控另已实际看本轮 `connectivity-local-21/runtime/correction-sol-396d995-final/test_standard_connected_correc0/correction-browser-final.png`，原帖/作者/固定正文/双键及有限合成回执可见；同目录HTML/trace保留。旧用途剩余矩阵及Spec独立probe仍未结束，不预报通过。
- Standards最终396增量：20路径及原九blob身份全部核对，**0文档硬违反、0新增smell**，保留原一项非阻断possible Repeated Switches；未新增确定Spec问题，不要求扩重构。报告 `runtime/21-standards-396d995-review.md`，本轴未跑测试。
- 主控旧用途扩展同396实际exit0：**136 passed / 446.74秒，4 deselected，0失败/错误/跳过**，`runtime/connectivity-acceptance/21-old-purposes-396d995.{xml,log}`。四个主节点已经被74P矩阵覆盖，故本次排除；未重复未变SCRM192。作者原误跑中断三F缺nodeid/trace仍如实保留，不将后来通过改写成原轮通过。
- Spec最终396独立公开探针 **9 passed / 26.42秒**，最后identity/目录目标变化、非巡检fallback锁序、错误actor及旧inner unknown原键GET-only通过；另确定readiness P2的公开反例 **1 failed / 4.30秒**：正常state后一次真实capability读取已从provider_verified降为synthetic，readiness却仍使用前一份缓存标记正式合同已核。报告 `runtime/21-spec-396d995-review.md`，反例 `runtime/21-spec-396d995-probes.py::test_readiness_cannot_promote_the_latest_synthetic_correction_capability_to_formal`，原XML/log保留。
- 原owner已接原范围返修：该次posting.controls外读后使用同份最新能力快照计算整改formal判据并回传native_channel.observed_capabilities；将精确独立反例固化到21专项。先真红再局部绿，固定新候选后主控做增量接受；不扩大其它用途/重构、不无理由重跑192/65/136矩阵，不把本问题写成正式外部依赖缺失。

## 最终固定候选接受

- 原owner精确反例先 **1 failed / 3.30秒**，修后同原合成配对 **2 passed / 5.29秒**，必要21/01接缝 **8 passed / 8.59秒**。仅readiness两行、精确回归36行及作者证据三路径变化；主控逐blob/实际diff核对后固定 `274003b4b0569c10f79c644ea4682cc61b41ff93`，parent精确396，票树clean。未增加外部读取或改动冻结其它用途。
- 主控同274两新文件、完整01 runtime及20鉴权接缝：**42 passed / 1 failed / 119.65秒，0错误/跳过**。两新文件全部37项通过，含显式 `CONNECTIVITY_CORRECTION_BROWSER=1` 的actual headless Chrome；唯一失败是未改01旧fixture仍要求patrol缺项只有roster，20已经独立要求posting_product_evidence。原报告 `runtime/connectivity-acceptance/21-sol-274003b-final.{xml,log}` 保留，不把整轮称为全绿。
- 主控在干净70de固定archive独立复现同一旧fixture断言：**1 failed / 6.40秒**，`runtime/connectivity-acceptance/21-inherited-runtime-70de.{xml,log}`；该测试文件70de→274零差异，fixture没有两个reader。它不是21新增产品回归，交24第六项具名兼容，只更新精确缺项断言，保留后台/通知/恢复后续正常链，不放宽产品或缺项语义。
- 主控另以同274运行精确P2回归、01 full状态/独立缺项继续及20鉴权接缝：**4 passed / 5.87秒**，`runtime/connectivity-acceptance/21-sol-274003b-delta.{xml,log}`。两份Node语法、diff和clean通过。主控实际查看最终 `connectivity-local-21/runtime/correction-sol-274003b-final/test_standard_connected_correc0/correction-browser-final.png`；同目录HTML/trace保留，原帖/作者、固定正文、双键、合成有限回执均可见。
- Spec最终274增量独立 **2 passed / 6.06秒**：原外部反例及新回归均绿，最新synthetic保留正式缺项、恢复provider_verified正常核实，响应observed proof一致、provider提交0。原P2闭合，无新增确定问题；`runtime/21-spec-274003b-review.md`。Standards三路径增量硬违反0、新smell0，原非阻断possible Repeated Switches保留不扩重构；`runtime/21-standards-274003b-review.md`。
- 396的74P/136P和原九公开保护探针只作为未变路径的历史增量依据，不累计成274或24全量数量；原失败、中断及基线失败均保留。主控据上述范围独立接受274隔离代码，正式整改用途/协议、当前技术身份/可@与收件端效果仍未核，不整票关闭或自动启用。

## 集成与24接力

- 21票分支普通push并ls-remote精确读回274；协调树先以e538a93提交主控证据，clean后唯一串行merge为 `a849729c9a292891beacbdb21ba5edfafc8fc9a5`。`middle_platform/integrations/tests/docs`与候选274逐树零差异。
- 集成后正常整改主阳性、readiness原反例、01独立缺项继续、20鉴权/双版本及02两群/账号暂停接缝 **6 passed / 14.13秒**；两份Node及diff通过。报告 `runtime/connectivity-acceptance/21-integrated-a849729.{xml,log}`。首次push命令末尾的多行远端数组判断误把main行当失败，测试与push本身成功；随后分别按ref解析的独立读回确认集成分支a849729、main仍ecaabd2，未改远端或重跑测试来掩盖。
- 代码集成至此22票，整票关闭仍7票，21完整锁释放。主控从精确a849729建立干净 `connectivity-local-24` / `codex/connectivity-local-24`，在本机执行24可验范围；06及正式外缺保留，不将24准备算通过。
