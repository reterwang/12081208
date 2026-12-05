02交付018499969cdaf89576f946d5c26b6204262502a0暂不通过独立验收，未集成、未解锁。继续原Dispatch ctx_3434badd8a4c、原Worker和原分支，处理一个已确定复现的P2：同群观测到多账号时，暂停其中一个账号后，该账号的巡检仍执行分类并新增违规记录。最终提交守卫已经阻止外发，本次不是外发穿透，也不是要求提前实施20/21。

后续用户决定已覆盖本派单的CI等待及禁止skip要求：[CI本轮经用户明确豁免](ci-waiver-2026-12-04.md)。下文原CI阻塞保留历史事实，不再是当前门禁。不主动触发/重跑/等待Actions，后续本程序提交适用时加`[skip ci]`；不重写旧提交、不改workflow/计费/全仓Actions/分支保护，其余必要验收和授权边界不变。

固定0184999中，workbench_runtime._scope_controls未接到账户时退回_account(group)，MiddlePlatformWorkbench对多账号群返回空字符串；posting_compliance._group_allowed仍只传group，bridge.action_allowed对posting_check又直接放行。Sol和独立规格轴均用临时库、全网络阻断复现：PostingHarness.start；依次登记同群employee原账号与other-account两条入站；HTTP pause(True, account, ACCOUNT)；新入站默认违规事件；run。结果原账号group_allowed(group, account)=False但group_allowed(group)=True，新增一次classification、一条violation且posting_check confirmed；实际message/native提交仍为零。原生商品整改路径亦复现分类与记录；一般消息路径的暂停账号正确等待、活动账号正确执行。

保持原有暂停期零分类、零记录、零发送不变量，并按已核实的持久事件/路由识别账号，不用群推断或把同群其他账号一并停掉。针对这一02作用域接缝，批准在现有02整票锁之外仅增加middle_platform/posting_compliance.py产品文件锁；仅最小账号控制传递与执行前复核，不改巡检分类、计数、员工/商户权限、文案、启停规则、来源/引用、原生协议、动作键/租约或回执。若通过原已授文件即可闭环可不改新增文件；不为绿灯放宽入站范围或降级安全检查。需要其他文件先问Sol。

新增回归写入已授tests/test_workbench_connectivity_pause_resume.py，沿用现有fixture，证明同群多账号时暂停账号不分类/不记录/不提交，另一已获准账号不受该账号控制影响；恢复不补发旧提醒，之后新合法事件才有一次实际提交，重复不增发。原tests/test_group_posting_compliance.py仍只允许已批准的一个参数化用例修改，保持重启反例及其他旧测试。按TDD先复现红，再做最小修复。补跑02专项、完整巡检及适用四层控制/native/sample相邻回归；记录真实命令和结果，勿删除初次失败历史。

另有真实外部验证阻塞：交付SHA的GitHub Actions run 47345173687四个job均failure且没有执行步骤；Sol核实Windows workbench job 145082856154注释为账户近期付款失败或spending limit不足，job未启动，日志对象404。不是已执行的产品测试失败，也不是CI通过。不要改workflow、禁用/skip检查、换分支规避、复制凭据或处理计费；本票修复和离线验证继续，CI缺项单独保留，由Sol协调。未授权任何付费变更。

继续固定已验收产品基线1f8d9d0a22f6d799051d645954b4d6351c1de90f；当前集成分支仅主控文档前进，无新产品可合。沿用默认Codex、setup和隔离端口/数据、不接触受管实例/真实业务。提交沿用本票已批准的命令级Git身份，不写配置；推原refs/heads/connectivity-02-pause-resume，交付新精确SHA、原0184999祖先关系、完整差异和修复前后证据，不另开PR。全部锁保留到Sol独立验收、串行集成、复验和push读回；25边界不变。
