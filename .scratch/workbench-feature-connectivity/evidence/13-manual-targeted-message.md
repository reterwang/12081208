# 13 人工单商户原生 @：作者交付证据

本票沿用 Run `run_9a35a14b3d78`、唯一集成分支与总 PR #10，复用原 owner `/root/implement_17`，未新建远程 Task / Dispatch / PR。固定开工基线 `aa43258036731ec291d520ad09db3f86ebcae3cf`，独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-13`，分支 `codex/connectivity-local-13`。这是作者证据，不替代 Sol 的独立双轴、串行集成或正式链路验收。

## 固定产品和范围

- 首次产品与永久测试冻结 `993948a8d7bca465c8a3874ae05fc682dc55acbb`，父提交为上述基线。
- 同名单返回顺序误拒的产品及永久测试返修 `92b7f5858a8dbe871e611ce4760c7feec281fc31`，仅改 `middle_platform/workbench_group_send.py` 和 `tests/test_workbench_connectivity_manual_targeted.py`。两轮完整稳定业务映射按成员 ID 排序后比较，没有减少来源检查或读取完整名单。
- 独立浏览器 helper 修订 `d7b2d462d5b56efc5ee56eca9e8139f6678f988a`，仅改 `tests/test_workbench_manual_targeted_ui.py`，读实时 textarea.value 并滚动到真实回执后再点击/截图；产品与 92b 相同。
- 两份接入说明与本证据首次固定 `5025cd28be078945a34dde7e0de3402edcb550e3`，仅说明，无产品变化。
- 最终 P3 文案修正 `b353b384f2858421b6c72537111e26ee172bd99f`，仅按 draft.kind 决定提交按钮文字，reader撤销、target=null 时仍准确显示定向动作；保留所有禁用和 unknown 守卫。原Node公开行为补同一场景及零额外POST断言。
- 七个产品文件为 `middle_platform/workbench_group_send.py`、`workbench_bridge.py`、`config.py`、`server.py`、`web/workbench/admin.js`，以及 `integrations/scrm106/scrm_manual_group_send.py`、`wecom_customer_service_demo.py`。
- 三份新增永久测试为 `tests/test_workbench_connectivity_manual_targeted.py`、`test_scrm_manual_targeted_send.py`、`test_workbench_manual_targeted_ui.py`。没有改业务核心、contracts、巡检名单或旧测试。
- 说明只改 `docs/integrations.md`、`integrations/scrm106/README.md` 及本证据。提交均带 `[skip ci]`；未查、触发、执行或等待 CI，不把豁免计作通过。

## 主成功和保护

标准 `server.create_app(..., manual_target_reader=...)` 将显式只读技术来源传至现有桥接和人工组合器；业务映射从同一已装配 backend 读取。没有给 TradeService 增参数、把 reader 塞入 trade_adapters 或构造后替换 manager。测试使用空业务账本、独立临时目录、正常 connected HTTP 和认证会话，自动外发关闭且在静默时段。

当前可信合成完整名册中两个商户昵称相同但稳定 ID 不同，另有一个具有完整来源、严格 False、空商户 ID 和显式 unmapped 的普通成员。分别读取完整名单、可 @ 许可与业务映射，先核全部已知商户的唯一性，再筛批准且可 @ 的目标。未知映射、缺上下文/版本/源观测以及已知未批准的重复商户都阻止签发可发版本，不把未知变成已知负向。

正常预览返回稳定商户、入群代次、独立三来源及版本和服务端 target_revision，客户端只能提交稳定商户与版本。最终动作绑定原 member_id/membership_id、四维 route、授权 epoch、正文、操作员和原请求编号。独立 SCRM 只核技术/许可子投影，再一次调用 `11069 {conversation_id, content, at_list:[native-two]}`，使用原绑定客户端；普通公告发送为 0，没有引用或私聊兜底。

中台每阶段采取有限顺序：technical 首读 → 同一 backend 完整 mapping 轮 1 → technical 尾读 → 完整 mapping 轮 2 → 完整稳定投影相等 → 当前 epoch/原目标绑定。每轮每成员仅一次 resolve+局部归一，两轮都保留全部已知负向，稳定投影排除单纯 observed_at 前进。最终业务 guard 贯穿向 SCRM 的 HTTP 交接；不增加循环、重试或快照服务。SCRM 只独立核名单、代次与可 @，不调用贸易 backend 重算业务映射。

占位前已核定没有记录且没有向 SCRM POST 的缺项/旧预览按受控403拒绝，正常页面可刷新并重新核对；原请求关键字段变化仍为409。占位后和 HTTP 不明维持 unknown，原请求先读/比，GET 不重选当前成员。中台及 SCRM 的调用前/调用后中断、原键并发、reader/verifier 撤销和标准工厂重启均只读原动作，不产生第二次 POST。

## 红绿与隔离工件

工件位于票树 ignored `runtime/connectivity-acceptance/`，保留失败、不覆盖原结果。运行沿用主控已有 Python 3.12 隔离 venv；清除继承的业务配置及 NODE_OPTIONS、设置 PYTHONDONTWRITEBYTECODE=1，pytest 禁用 cacheprovider。只有随机回环 HTTP 可达，不读取正式库或凭据，不调用真实模型、平台或群。

| 工件 | 结果 | 说明 |
| --- | --- | --- |
| `13-red-public.xml` | 0P / 0F / 1E | 主成功首次红，定向 Settings 尚不存在。 |
| `13-green-public-initial.xml` | 0P / 1F | 本方把完整 epoch dict 交给机器端严格字符串字段；改成 epoch.id，完整 epoch 仍参与版本。 |
| `13-green-public.xml` | 1P / 0F / 0S，2.67s | 标准 full 空账本 → connected 预览 → 一次11069 → 双端原回执 → reader=None 标准重启零增发。 |
| `13-red-page.xml` | 0P / 1F | 原页面把 connected 定向动作隐藏。 |
| `13-page-notice-seams-initial.xml` | 49P / 0F / 1S，41.68s | 13 Node 页面与12旧公告/独立SCRM/离线相邻；1S为未开启12旧浏览器。 |
| `13-red-late-mapping.xml` | 1P / 1F，3.69s | 精确命中最终 prepare 尾 technical 读取期间撤销批准/升级业务版本，原实现仍错误产生1次11069；保留原红。 |
| `13-targeted-boundaries-initial.xml` | 19P / 0F / 0S，24.33s | 有限尾部业务复核后，撤销阻断、完整名单未知/重复、逐轮一次解析、同键并发和中断只读。 |
| `13-red-stale-preview-status.xml` | 0P / 2F，3.53s | 重入旧预览409、reader缺项503误触发页面 unknown 锁；两者均没有占位或POST。 |
| `13-middle-machine-boundaries.xml` | 66P / 0F / 0S，78.94s | 中台、独立SCRM门禁、原目标冲突、许可/重入/来源变化、占位后尾读与中断/坏回执，产品为993。 |
| `13-page-refresh-green.xml` | 4P / 0F / 1S，4.02s | 确定未占位拒绝后正常新预览发送，Node保护403可恢复及503未知仍锁；浏览器未开启。 |
| `13-final-notice-ui-seams.xml` | 11P / 0F / 1S，7.27s | 12空账本公告、撤权串行顺序、原11029、旧Node及13页面/异常清理；浏览器未开启。 |
| `13-red-source-order.xml` | 0P / 1F，2.53s | 同成员/同版本仅技术来源返回顺序不同，993公开预览错误 target_changed，零发送。 |
| `13-green-source-order-guards.xml` | 17P / 0F / 0S，22.24s | 92b修正后同集合顺序不影响版本及一次发送；原撤销/改映射/仅观测前进、全部未知/已知负向重复和逐轮一次解析继续通过。 |
| `13-helper-corrected.xml` | 6P / 0F / 1 deselected，1.47s | d7 helper的Node和四项异常清理；实际浏览器不在该命令中。 |
| `13-final-targeted-label.xml` | 6P / 0F / 1 deselected，1.55s | b353准确动作文字、reader撤销零额外POST、403可恢复/503未知锁及四项异常清理。 |

## 实际 Orca 浏览器

用例 `tests/test_workbench_manual_targeted_ui.py::test_actual_connected_targeted_message_browser`，显式 `ORCA_CONNECTIVITY_TARGETED_BROWSER=1`，已核实 `ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`。随机回环、临时数据、密码stdin，不focus，保护19483/19484/18082/18079。预检失败不开资源，线程未启动失败只关闭socket；关页失败仍停止服务并保留主错和清理错。

- `13-browser-initial.xml`：993产品 0P/1F，22.24s。正常页面已选稳定商户与依据；helper 用 innerText 读取不到编辑后 textarea.value，零发送。closed=true、server_thread_alive=false，错误保留。
- `13-browser-final.xml`：993产品 6P/1F，30.26s。正常选择/正文/版本已实看截图并完成1次11069，提交状态为submitted；helper 展开回执前未滚到viewport，因而失败。closed=true、server_thread_alive=false，错误保留，不计实际浏览器通过。
- `13-browser-92b-d7.xml`：92b产品+d7 helper 7P/0F/0S，69.38s，包括实际浏览器、两项Node页面和四项异常清理。独立 `13-browser-92b-d7/` 保存日志、收据、清理结果及三截图；随机回环12414。截图已实际核对稳定商户/三来源/版本/正文、11069原目标/入群代次/原始合成回执、reader撤销后的新标准工厂重启及submitted/unknown双记录。
- 收据为 success_calls=1、ambiguous_calls=1、native_calls=2、ordinary_sends=0、native_member=native-two、membership_id=membership-two、source_domain=synthetic、receiver_visible=false、reader_removed_restart=true。刷新、重启没有额外POST；closed=true、server_thread_alive=false、cleanup_errors=[]。993的两次失败仍单独保留。
- `13-browser-b353-final.xml`：最终 b353 产品与 ec76 说明固定后，7P/0F/0S，72.45s。独立 `13-browser-b353-final/` 保存日志、收据、清理和三截图，随机回环8157。三图已实际检查：目标预览及来源/版本/正文、原生单成员11069持久回执、reader=None重启后原submitted/unknown记录；最后禁用按钮准确显示“提交单商户原生 @”。该最终收据同样为1次受理+1次不明、普通消息0、原成员/代次不变、receiver_visible=false，closed=true、server_thread_alive=false、cleanup_errors=[]。

实际截图发现 reader 缺失时禁用提交按钮根据空target显示“提交群公告”的P3问题，经Sol批准只在 b353 修正按钮文字；未把展示问题包装成发送问题。最终 b353 已独立跑完实际浏览器，不把92b+d7结果套作最终产品通过。

`node --check middle_platform/web/workbench/admin.js` 与 `git diff --check` 通过；未跑无关全仓或CI。

## 正式边界与交付状态

两端独立定向开关默认关闭；中台 `manual_target_reader=None`，SCRM `MANUAL_TARGETED_READER=None`、`MANUAL_TARGETED_RECEIPT_VERIFIER=None`，没有将公告权限或11029判定器借作11069许可。正式当前完整名册、唯一业务映射、可 @ 权限、11069接受/拒绝/不明合同及独立收件人效果均待具名核实。合成受理为 submitted，回执仍 receiver_visible=false，不说明真实送达或全功能已开启。

当前只在原票分支本地固定产品/helper；没有推送、合协调tip、合main、部署、启真实规则或访问真实来源。等待 Sol 双轴、明确精确协调tip及交付指令，不能把已记录的协调SHA当作merge授权。
