# 19 Sol独立验收：新卖家未成交提醒

2026-12-05，Asia/Shanghai。固定对象双轴、独立公开反例与返修、最终同产品实际浏览器、串行集成接缝及开发分支push精确读回均已完成，完整19代码锁释放。正式入群/完整历史、原生引用提供方及本用途权限仍缺，本票不计正式整票关闭。CI按用户决定豁免，未查询、触发、重跑或等待，未执行不计通过。

## 固定版本与范围

- Run `run_9a35a14b3d78`、唯一总PR #10；owner `/root/implement_17`，独立树/分支 `connectivity-local-19`，无新远程Task/Dispatch。
- 开工基线 `3a13111ab106e503b3ec5cc66b0cd4475e7fef19`；首轮产品/永久测试 `518de75d00f840581df8f378413b839c98f4745a`；仅helper修订 `a3bbb4860baaa3c837c89c688d0768202a6b4d19`。
- 最终产品/永久测试 `1f0afc859b38641e0f715fa0b2fff37d896b4f7e`，parent=a3；最终说明 `1edcdd5abfde855371d4e57ee76bddc799f5b91e`，parent=1f，仅两份说明及作者证据。
- 最终交付 `7e97fc24bb653e7603decc17f3fe4ff575ff4b18`，两个parents依次为1ed和指定协调 `e49a9f7199ffdfae53a1a4910b5f66dbb8ca801a`，无冲突、普通no-ff、提交含 `[skip ci]`；原票分支push及ls-remote一致。
- 对e49准确15文件、1327增/110删：8产品、4永久测试、2说明、1作者证据。主控逐文件比对与审定1ed对象完全相同，其余文件全部与e49相同，完整范围及diff-check通过。
- 主控串行集成 `aa43258036731ec291d520ad09db3f86ebcae3cf`，树与7e完全一致；必要接缝、Node语法和push精确读回通过。11的 `docs/buyer-access.md` 在固定e49及最终集成存在，新索引目标已核实。

## 行为与独立缺陷闭环

正常connected保存窗口、有效文案和启用范围，默认首帖第1日后的第4–14个北京时间自然日，仅窗口内另发合格且当前可推荐的新帖触发。同route卖家只占一次名额，重入不清除；首帖、静默、过期或缺证据不补发。引用本次触发帖全文，不@，实际使用03有效文案及版本。

标准 `trade_adapters.new_seller_reader` 分别接入具名membership、originals、claims、orders来源、稳定修订、实际观测和从真实join至核对时刻的完整覆盖，不从本地最早记录推断完整。claim只抑制，不标成交；已核实shipment/claim不被后来历史不可读吞掉。双端独立 `new_seller` 用途默认关闭，14的first_lookup_empty许可不授权19；decision严格绑定当前帖、商户、入群代次、首帖、窗口和有效版本。未知/中断/重启只GET原持久动作，不重POST。

Standards初审在浏览器helper中发现前置mkdir/env异常可能漏清已绑定服务。a3仅改helper：纯预检先于资源，资源取得进入try，未启动线程也关socket，关页/关服务/写证据分别清理，保留body与cleanup双错。四项主控故障配对通过，最终浏览器实际无遗留监听/线程，原P2闭环。

Spec初审证实产品P2：prepare读取history后，后续商品读源期间重新入群，旧membership_epoch仍POST。独立公开链反例真实1F、provider1；主控复现1F，不用既有40P否认。1f仅增加最终history重读与稳定修订比较；改变join/epoch或orders修订均零provider，只有observed/complete_through前进仍阳性。独立6例明确在prepare已有planned+unknown占位且provider0时注入，防止未命中相位假绿；原GET-only保持，P2闭环。最终产品及说明两轴无新增P1/P2、Standards阻断或必改低优先项。

## 实际验证

以下矩阵版本与范围分别记录，存在重叠，不累计为最终全仓数量。主控工件根 `runtime/connectivity-acceptance/`，作者同名根在19独立票树；两轴报告在主控ignored `runtime/19-spec-review.md`、`runtime/19-standards-review.md`。

| 固定对象与范围 | 实际结果 | 工件 |
| --- | --- | --- |
| 主控518新connected专项与Node UI | 40P，99.389秒 | `19-518de75-sol.xml` |
| 主控518必要14/03/自定窗口接缝 | 6P，7.19秒 | `19-518de75-seams-corrected-sol.xml` |
| 主控518原prepare读后重入反例 | 1F，provider1，3.51秒，预期审查红例 | `19-518de75-rejoin-red-sol.xml` |
| 主控a3四项helper异常清理 | 4P，1.058秒 | `19-a3bbb48-helper-cleanup-sol.xml` |
| Spec独立1f原反例配对与永久三例 | 6P，18.564秒 | 主控 `runtime/19-1f0afc8-spec-independent.xml` |
| 主控1f返修、正常full、prepare七变、claim、GET-only、名额和负向 | 20P，61.384秒 | `19-1f0afc8-revision-sol.xml` |
| 作者1f最终新connected与旧新卖家专项 | 75P，157.88秒 | `19-core-1f-final.xml` |
| 作者最终1f实际Orca浏览器、Node及四项helper清理 | 6P，66.891秒 | `19-browser-1f-final.xml` |
| 作者最终交付合入精确e49后主成功及两类中断GET-only | 3P，9.16秒 | `19-delivery-e49-seams.xml` |
| 主控aa串行集成后19full/两类GET-only、14empty、11本人、10timeout | 6P，15.57秒，0F/0S | `19-integrated-sol.xml` |

首个主控接缝命令的文件/nodeid错误为0tests，原 `19-518de75-seams-sol.xml` 保留，不算产品失败。作者518的144P、旧接缝63P1F1S及修正7P、helper4F→4P、late-history初次相位错误及纠正红绿都在作者证据保留；不能将518矩阵套为1f全量通过。没有执行全仓回归。

主控实际解析最终浏览器XML、42步0error日志、receipt和cleanup，目视全部三张截图：正常保存4–10日/分群v1、首帖零发、第4日新帖的当前全文/实际正文/三类历史/回执、重启读回及基础设置缺项。随机回环 `127.0.0.1:14538`，native_calls=1、ordinary_sends=0、synthetic、receiver_visible=false；closed=true、server_thread_alive=false、cleanup_errors=[]，端口无监听。早期各版浏览器工件独立保留，不覆盖或复用为最终版。

## 后续与真实边界

现在16/24票仓库代码已验收集成，01/02/03/04/05/22/23共7/24整票关闭。19真实joined/当前入群代次、完整原帖/认领/订单来源、主动引用合同与独立new_seller机器权限、真实收件端效果仍未就绪；合成成功不表示正式提醒已开启。未合main、更新受管实例、启真实规则、读取正式凭据/真库或调用真实模型/平台/飞书/群。

13从精确已验收aa整票接力，独立树/分支 `connectivity-local-13`，复用原19 owner。其完整共享范围一次授锁；06/16/20等按完整锁等待，不要求用户逐批命令。24等01–23代码全部验收后才执行，25仍未授权。
