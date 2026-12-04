# 09 Sol独立验收：会员同步、同动作核对与重试

日期：2026-12-05，Asia/Shanghai。固定产品、独立两轴审查、公开测试、实际浏览器及串行集成接缝已通过，开发分支push精确读回，完整代码锁释放。正式提供方合同仍缺，不整票关闭；CI依用户决定豁免，未查询、触发、重跑或等待，不计通过。

## 固定版本与范围

- 原Run `run_9a35a14b3d78`、唯一集成分支及总PR #10不变。本机原owner `/root/review_04_final`，票树 `connectivity-local-09`，无新远程Task/Dispatch。
- 开工 `d9bf61143202bdcf365aaaae39c37e1800a2fa7b`；冻结产品/永久测试 `6fbbfbfada59e98db4028653e26f2d772e9bba6a`；作者证据tip `8e418d5da16db70abcb1f739f0500d6a6c259f41`。
- 最终交付 `1b581a7719c7cb19f033220503a858005933ab2c` 只合指定纯协调 `733c1719ddb7b269107a1cbbf93e124118aa2580`；开工与指定协调tip均为祖先，票树干净，普通push及远端精确读回相同SHA。
- 主控核对固定完整diff、授权范围及diff规范。交付相对协调tip恰10文件：4产品、2新测试、2具名旧会员阳性、接入说明及本票证据；最终产品/测试/docs与8e418d5零差异。
- 两轴独立审查报告为忽略的 `runtime/09-spec-review.md`、`runtime/09-standards-review.md`：0确定阻断、0硬规范违规、0需行动气味。UI未重复比对attempt的候选已排除：服务端唯一归一出口及重试守卫已经验证当前attempt，没有正常可达反例，不要求重复校验返工。

## 已核实行为与真实结果

可信member事件只作提示；权威读取核六坐标、joined/left、当前性、权限和明确源修订。同一权威变化不同event仍保首批动作键，已知新修订后不接受倒退旧源的重试证明。claim后execute前再次复核，重入、换绑、撤权、源失败均零旧execute。

execute、自动及人工inspect共用严格同动作/目标/源变化/attempt归一，有限安全原回执写不可变audit；坏结构、坏关联、未知或权限缺失不能确认。只有同动作inspect明确未执行且允许原键、匹配当前attempt，才开放带原因/版本的人工retry；消息未发证明不能授权平台写。GET不读源或隐式inspect。正常records和抽屉区分来源判断、提交与核实，保留原回执历史。

| 范围 | 实际结果 | 工件 |
| --- | --- | --- |
| 主控固定archive新专项/UI | 51 passed，1浏览器deselected，0失败/错误/跳过，93.995秒 | `runtime/connectivity-acceptance/09-6fbbfbf-sol.xml` |
| 作者最终新专项/UI | 51 passed，1明确opt-in浏览器skipped，0失败/错误 | 作者证据的 `09-final-specialists-r2.xml` |
| 同最终产品实际Orca浏览器 | 1 passed，44.37秒 | `runtime/connectivity-acceptance/09-browser.xml` |
| 来源鉴权接缝 | 9 passed，2.45秒 | 作者证据的 `09-source-auth-seams.xml` |
| 两个具名旧会员阳性 | 2 passed，15.13秒 | 作者证据的 `09-existing-membership-green.xml` |
| 相邻7范围 | 144 passed、4 failed，140.21秒 | 作者证据的 `09-final-neighbors.xml` |
| 固定开工基线重现同4项 | 4 failed，7.26秒，均同错 | `runtime/connectivity-acceptance/09-baseline-inherited-failures.xml` |
| 主控串行集成接缝 | 3 passed，0失败/错误/跳过，6.09秒 | `runtime/connectivity-acceptance/09-integrated-3d7746a.xml` |

主控实际解析XML，未按green文件名或作者自报计通过。浏览器log为0 error，最后closed=true，3127无监听；主控目视最终历史截图。合成平台execute及effect均1，零群外发。最初重启403来自新夹具内部管理client与remote共享cookie jar；只分离remote_client后配对通过，未修改权限或产品。原失败、乱序源误放重试等红例均保留于作者证据。

## 集成、下游和保留缺项

串行集成 `3d7746a48109f6445f0cf8d23f04103ea12be5e1` 的产品/测试/docs与最终交付一致。集成版正常execute→unknown→同动作inspect、超时实际应用后重启仅核对、已知新源阻止旧动作retry三项接缝通过；push后远端精确读回同一SHA，完整09代码锁释放。10可消费本次共享operation修正及同动作审计方法，但mark_sold尚未采用新增严格会员合同，由10独立接通。

四项继承失败完整nodeid及事实在作者证据和24 dispatch登记，24前需精确兼容04按群事项、显式合并数量合同，不能删除测试、回退已确认规则或将其计通过。

正式provider身份、当前成员来源/源修订、读写/inspect、目标和动作/attempt回执关联、幂等保留及同键重试合同仍缺；我方语义协议不是正式接口已发布证明。07/08外缺继续传递，09未整票关闭。未合main、未部署、未启真实规则、未读正式凭据/库、未真实写平台或外发；原Desktop脏树保持只读。
