# 14 Sol独立验收：首查等待、抑制与原生引用

日期：2026-12-05，Asia/Shanghai。固定对象双轴审查、独立专项、最终同产品实际浏览器及串行集成接缝已通过。集成开发分支已push并精确读回，14完整代码锁释放；正式主动引用合同、机器权限及独立收件人证据继续缺失，本票不计正式整票关闭。CI依用户决定豁免，未查询、触发、重跑或等待，不计通过。

## 固定版本与完整范围

- 沿用Run `run_9a35a14b3d78`、唯一总PR #10；本机原owner `/root/implement_17`，票树/分支 `connectivity-local-14`，无新远程Task/Dispatch。
- 开工基线 `a15bd45032a520dbbc835511bc84207c12b04478`；首轮产品 `dca007aa8b8e39ed75e36605afa1ad2d45239bd2`、完整候选 `61aad6df59c8a1840bb4a8c4f7cc11862137bd74`。
- P1返修产品及永久测试 `e54aba203e18ce242d287a2f41cf29b207d7aa41`，parent为61；最终说明 `5165676b13aa692670d54db581fb80eb58fb3a91`，parent为e54，仅两份说明及本票作者证据变化，产品/测试零变化。
- 最终交付 `72842148a7a278329d8a8c6a0351a643d9ef7154`，两个parents依次为516和指定协调 `88d01af96cbd9bba671c1e46f9a02a0bc76ea603`。主控核对准确parents、祖先、干净状态、原票分支及正式远端精确读回。
- 对88完整17文件，10产品、4测试、2说明及1作者证据；本票全部内容与516逐文件相同，除此之外的文件全部与88相同，10本人报售及17人工跟进保持。未追latest或引入11未验收产品。

## 行为与独立发现闭环

正常connected页面保存等待、自动窗口、范围与有效文案，实际首查使用同一保存版本。精确引用该买家该条求购且有可信货源语义的同群回复才抑制；客套、无货、其它求购及冲突不冒充有效回复。完整查货明确区分matched、empty和unknown；仅可信empty进入本用途原生引用，matched推荐等待15，unknown不使用无匹配文案。

具名通道仅允许 `first_lookup_empty`、`native_quote`、空mentions；原始目标、来源、正文、有效版本及提供方三字段合同先持久化。中台与SCRM独立机器授权、来源/当前绑定复核、持久原键及有限回执均保留。提交受理与真实送达分开；失ACK、硬中断及重启只GET原动作，不重POST、不换正文或合同。默认sender/verifier/contract仍为None，未开放其它消费者。

独立Spec在首轮84项和浏览器通过后，通过持久SCRM→标准full→正常配置/启用→真实回环HTTP证实P1：最后capabilities为合同v1，POST前合同切v2，原wire丢合同使新provider先执行一次合成引用，中台只在事后降unknown。该失败保留，不用先前绿灯否认。

最小返修只改wire、SCRM具名边界与工厂getter：完整携带原预期三字段合同；严格结构与有界值；占位前及第二次当前来源/会话复核后、紧邻sender前读取当前provider并比较原合同。变化或撤销在效果前拒绝，原key与GET仍按原持久结果读回，不依赖当前provider。永久配对覆盖POST前、占位后、二次来源后切换/撤销及不变阳性，原P1在独立增量复审中闭环。

独立Spec报告 `runtime/14-spec-review.md` 保留原P1、公开链反例及e54增量：新增缺失/越界/错误均0。独立Standards报告 `runtime/14-standards-review.md` 对原17文件及返修5文件核读：硬违规0，返修新增smell 0；原两项低优先级重复机械校验与位置元组判断为非阻断，不为此扩大重构。主控实际核读两报告及返修/说明diff。

## 实际验证

以下工件各自版本及范围不同且存在重叠，不累计为最终全仓用例数。主控工件根为 `runtime/connectivity-acceptance/`；作者工件保存在14独立票树同名目录。

| 对象与范围 | 实际结果 | 工件 |
| --- | --- | --- |
| 主控dca固定archive，两个新后端/SCRM专项 | 84 passed，0失败/错误/跳过，124.90秒 | `14-dca007a-sol.xml` |
| 主控61固定archive，UI及17事务外writer/03防换动作接缝 | 8 passed，14.91秒 | `14-61aad6d-ui-seams.xml` |
| 作者返工前POST合同配对 | 4 failed，10.74秒 | `14-red-contract-before-post.xml` |
| 作者返工前占位/来源后切换及撤销配对 | 2 passed、9 failed，12.76秒 | `14-red-contract-after-reservation.xml` |
| 主控e54固定archive，合同结构/变化/撤销、原合同full、硬中断GET及用途 | 34 passed，0失败/错误/跳过，49.68秒 | `14-e54aba2-contract-sol.xml` |
| 作者e54合同native/full及必要接缝三个独立矩阵 | 分别25/10/24 passed，不累加 | `14-green-contract-native.xml`、`14-green-contract-full.xml`、`14-contract-adjacent.xml` |
| 作者最终e54同产品UI及实际Orca浏览器 | 2 passed，77.96秒；1 Node断言及1实际浏览器 | `14-browser-contract-revision.xml` |
| 作者交付合入指定88后的原合同full/中断GET | 2 passed，5.05秒 | `14-delivery-merge-seams.xml` |
| 主控串行集成3a后的原合同full、硬中断GET、17事务外writer与10 timeout | 6 passed，0失败/错误/跳过，14.90秒 | `14-integrated-sol.xml` |

主控实际解析最终浏览器日志/receipt并目视三张新截图：45步骤0error，随机回环 `127.0.0.1:4646`，closed=true且无监听，native_calls=1、ordinary_sends=0、synthetic、receiver_visible=false、settings_version=1。等待页显示原文、实际等待2分钟/参数v1；empty页展开准确原引用、实际正文及全局v0/分群v1、安全受理回执；runtime区分empty与其它组合用途缺项。早期pending recognition失败及首轮浏览器报告均保留，不复用截图冒称最终版。

## 集成与边界

主控唯一串行merge为 `3a13111ab106e503b3ec5cc66b0cd4475e7fef19`，无冲突，完整树与728交付一致；六项集成接缝、admin.js Node语法及diff检查通过。普通push后正式远端 `refs/heads/codex/workbench-feature-connectivity` 精确读回同SHA，14代码锁至此释放。当前14/24票代码已验收集成，整票完整关闭仍7/24。

正式提供方主动引用type、请求/响应、原帖身份、当前机器权限及本用途授权仍缺；不猜11068主动协议，不把合成受理当真人可见。没有合main、部署或更新受管实例、启用真实规则、读取正式凭据/真库、调用真实模型/平台/飞书或群外发，25继续未授权。14代码前置已满足，可按精确已验收基线及完整文件锁自动接力19，外缺继续传递。
