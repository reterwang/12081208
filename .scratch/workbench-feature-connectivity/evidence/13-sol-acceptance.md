# 13 Sol独立验收：人工单商户原生 @

2026-12-05，Asia/Shanghai。当前仍在独立验收，尚未接纳、集成或释放完整13锁。CI本轮按用户明确决定豁免，未查询、触发、重跑或等待，未执行不计通过。正式来源、机器权限及11069受理合同缺项继续保留，不代表功能正式开启。

## 固定对象与范围

- 唯一Run `run_9a35a14b3d78`、总PR #10；owner `/root/implement_17`，独立树/分支 `connectivity-local-13`，未创建新远程Task/Dispatch。
- 开工基线 `aa43258036731ec291d520ad09db3f86ebcae3cf`；首轮固定产品/永久测试 `993948a8d7bca465c8a3874ae05fc682dc55acbb`，parent精确为aa43258。
- 主控核对准确10文件：七个已授产品、三个具名新测试，1485增/88删；无额外文件，diff-check通过。原目录保持只读。
- 主控固定 `git archive` 快照 `runtime/connectivity-acceptance/13-sol-993948a8`，不从作者dirty树取代码；产品、测试helper及说明后续分别固定审查。

## 已实际完成的独立检查

- 主控993专项及Node/异常清理测试：`72 passed, 1 deselected`，79.45秒，0失败/0跳过；仅显式排除由作者独立执行的实际浏览器用例。工件 `runtime/connectivity-acceptance/13-sol-targeted-993948a8.xml`。没有将该矩阵冒用为后续修正版全量结果。
- 主控993旧公告、旧人工页面及14empty/19当前帖/11本人重启接缝：`51 passed, 1 deselected`，49.83秒，0失败/0跳过，仅排除独立12浏览器。工件 `runtime/connectivity-acceptance/13-sol-adjacent-993948a8.xml`；两份JS语法通过。
- Spec独立固定993公开入口反例：GET尾读和最终prepare尾读各用同序/仅逆序配对，实际 `2 passed, 2 failed`，7.63秒。仅逆转完整roster顺序，不变更成员、代次、映射、稳定来源版本或technical digest；GET错误不可用，prepare错误not_submitted且provider0。同序阳性分别可预览、一次11069。原红例保留在 `runtime/13-spec-993948a8-independent.xml`，不是产品最终通过。
- 作者也独立自查同一顺序问题；Sol批准原范围内规范排序stable mapping比较，保留全名单/已知负向/逐成员一次读取和稳定内容变化拒绝。新SHA、配对和增量双轴审查待收。
- 作者993浏览器首轮因helper读取section.innerText而未读取编辑后的textarea.value失败，实际零发送，closed=true/server_thread_alive=false；作者仅修helper重跑，产品SHA未变。此结果不计产品通过，也未隐藏历史失败；最终产品实际浏览器仍须另核。
- 作者993浏览器第二轮实际6P/1F、30.26秒：正常页面已一次11069并submitted，helper展开回执前未滚动至可视范围失败；closed=true且服务已关。作者仅补helper滚动与截图锚点，保留原失败，等待最终产品/审查后一轮实际浏览器。

## 92排序修正与d7 helper增量

- 修正产品 `92b7f5858a8dbe871e611ce4760c7feec281fc31`，parent精确993；只改运输模块及具名公开阳性。两轮完整stable mapping分别按member_id排序，revision复用排序结果；字段、负向、唯一性、来源和有限轮次均未减少。
- helper `d7b2d462d5b56efc5ee56eca9e8139f6678f988a`，parent精确92；只改具名UI测试。真实textarea.value读取、可视区域滚动和回执表格截图锚点修正，finally清理未弱化。主控核完整diff及parents，d7产品与92一致。
- 主控独立固定d7 archive：全中台专项、Node与四项清理、12公告/14empty/19当前帖/11本人重启接缝，实际 `46 passed, 1 deselected`，61.30秒，0失败/0跳过；只排除由作者另行实际执行的13浏览器。工件 `runtime/connectivity-acceptance/13-sol-final-d7b2d46.xml`。
- Spec固定d7独立19P、27.59秒：同一原换序四配对、原键与已知负向四配对、来源/unknown/重复11守卫全部通过，旧2F保留，原P2闭环。Standards逐项核92和d7增量，新增阻断0。报告 `runtime/13-spec-review.md`、`runtime/13-standards-review.md`，新独立工件 `runtime/13-spec-d7b2d462-independent.xml`。
- 作者92+d7实际browser报告7P、69.38秒及三图/清理；过程中另发现reader撤销target=null时禁用按钮仍误标公告的P3。Sol批准仅按draft.kind决定按钮文字，保持原禁用、展示与unknown边界，最终固定label版和实际浏览器待收；本节不把92+d7结果冒用为最后label版。
- 说明 `5025cd28be078945a34dde7e0de3402edcb550e3`，parent=d7，准确两说明及一作者证据。两轴固定增量在审，最终label和最终browser结果将独立追加。

## 最后label与说明固定增量

- label产品/原Node补测 `b353b384f2858421b6c72537111e26ee172bd99f`，parent精确5025；作者证据 `ec76db08b75d24eec7773900f67bf8cb812ed768`，parent精确b353且仅一文件，两份说明与5025一致。主控核完整差异；仅按钮文字按draft.kind选择，目标、禁用、unknown、提交和授权逻辑不变。
- 主控固定b353 archive的Node及四项helper异常清理，实际6P/1 deselected、1.58秒，0失败/0跳过；Node语法通过，工件 `runtime/connectivity-acceptance/13-sol-label-b353b38.xml`。未重复无关全量。
- 两轴最终固定增量均通过，原排序P2和label P3闭环，当前Spec无P1/P2、Standards无开放阻断或可行动smell。正式合同缺项继续准确保留；最终b353同产品实际browser仍待主控核工件，不用92/d7结果替代。

## 后续

收到最小修正版后核固定差异、公开配对、双轴及必要旧公告/14/19接缝，核实际浏览器工件/截图与清理；全部通过后才指定精确协调tip进行原分支交付。主控串行集成、必要接缝、push及精确远端读回后解锁，立即整票接力15。现仍16票代码已验收、7票整票关闭，不提前增加完成数。
