# 09：到货提醒引用卖家新帖并艾特原求购者

Status: ready-for-agent
Execution status: accepted-offline
Type: task
Blocked by: 03（共享配置与两步发送接缝验收通过）
确认承担：laptop32，与11／12保持同一执行线；功能离线已独立签收，准确集成CI与执行机自身可取性另验前整单锁保持。自足派单见[09派单](../dispatches/09-arrival-reply.md)。
规模／难度：中／高。

**What to build:** 原求购此前无货，后来出现匹配新商品帖且需求仍有效时，S07 按独立配置引用卖家新帖、艾特原求购商户；预览、实际消费者、协议适配和后台回执一致。保持既有同日自动、跨日仅建议等资格。

## 前置与复用

- 从包含 03 验收成果的 PR 准确完整 head SHA 开始，实际执行身份须远端可取；PR 更新即重核，不跟随移动分支，不要求先合入 main。接棒证据见[实施执行记录](../execution-record.md)。
- 获得两步合同与运行装配写锁，沿用到货转变、原求购有效性和动作计划。现专用合同绑定引用作者与艾特目标，不能拿求购者替换同一发送人字段；本单扩为两个独立身份并分别核验。
- 真实命令、分段持久化和幂等已有，不另建到货 provider 或账本；泛场景合同只复用可信结构，不当作现成真实执行器。

## 允许范围及停止条件

允许 S07 配置入口、既有到货业务的实际装配、跨身份合同／目标核验、两步消费、回执和 UI。不得扩大跨日自动触达、重做求购资格、放宽已结束／暂停门禁或绕过原帖作者核验。

## Acceptance criteria

- [x] S07 两段开关、正文和全局／单群来源独立；固定正文可编辑、预览，实际消费同一共享渲染结果。
- [x] 输入为可核实的原无货求购及匹配新帖，需求仍有效；原消息、当前条件、库存／商品资格和授权窗口再核验。
- [x] 引用卖家新商品帖，艾特原求购者；引用来源作者与艾特目标的稳定身份、同群成员状态各自有证据，彼此不混用。
- [x] 四组合正确；仅艾特也核验其求购目标及业务来源，不伪装成引用卖家作者；所有身份缺证据时保留未发送原因。
- [x] 同日／跨日、工作时窗和动作去重等既有边界保持；跨日仍仅建议，原求购已结束／取消／暂停不提醒。
- [x] 实际运行装配可调用现有原生命令，离线测试确实穿过该装配及协议替身，而非停留在旧 Offline provider；新增能力仍默认不开启。
- [x] 引用未知停止艾特，两段证据读回准确；重复转变、刷新、并发和重启不重复提交。
- [x] P-ARRIVAL、P-SEND、P-CONFIG、受影响 P-ADAPTER 及 UI 回归通过，保留原首查和整改合同兼容行为。

## 交付与验收边界

覆盖 S07，T01–T04、T07、T11、T13、T14、T17。单场景离线可独立验收；S07 与 S09 同时启用必须等 12，不以当前普通路径排除冒充共享去重。未授权时不改变在用开关、部署或发真实群消息。

## Comments

- 2026-12-08：拆分已批准，正式发布；本单 `not-started`，本轮不派 04+。最终完整 head、PR 链接、远端 ref 及 CI 结果以 PR 正文交付回执为准；Worker 开工再核实身份可取。
- 2026-12-09：10功能、最小资格读回返工、唯一PR集成、准确完整push CI及asus16自身对象可取性已分别由唯一Sol独立签收，10整单锁已释放。本单唯一基线完整 `2b87fdfc67752798737bd97185b816ec7e08d2c7`；准确总分支push48187312556四片实际完整SHA／四根／原矩阵均核实，Ubuntu／Windows workbench各999 passed、core各1401 passed／1 skipped，0 failed／cancelled。core skip按准确源码与环境归因未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总、不冒充已执行。准确head无pull_request run，PR open／未merged／dirty，实时main8f33868不混入。
- 按用户已确认分配在laptop32实施，不沿用发布前候选asus16；原environment／repoId／Git ready已刷新，Sol自建纯后台预检实核ZZ-20260807WMKK/admin、原origin仅取完整2b87fdf、双父／tree、独立09分支dry-run push、固定Python3.12.13／Node24.22.3／全部依赖及默认Codex实际READY成功，原HEAD92a6574／全部引用／干净树未变。首轮TEMP stdin依赖断言失败不计成功，只修临时校验读取方式，完整重跑已到成功末标记、未改环境。Worker写前仍须自身复核。
- 此刻仍not-started，无09 Task／Dispatch；自足派单已写完整双来源／首次唯一转变／冻结／实际Excel成功收尾／Local同一消费者默认关闭／SCRM双源及echo竞争保护，两轴只读审查后才实际派发。07真实方法与14依赖不放宽，09／11同时启用须等12；原脏工作区及合main／部署／重启／真群／补发禁区保持。
- 两轴只读派单审查均通过，无确证需求歧义／安全可执行性阻断或必须扩大路径；新S07无保存值两段默认关闭兼容已确认新增能力不自动开启要求，不迁移旧值／业务启停或旧动作，原正例显式配置。31独立测试文件和两个完整scratch根等路径均存在；审查不是实现或最终验收。唯一PR已追加10最终门槛签收脱敏摘要并GET核原正文与增量完整，准确head未变，依持续授权即将派指定laptop32，不另问开始。
- 2026-12-09 08:14 +08:00：09已在指定laptop32实际开工。本机Run `run_d892ced028a8`，Task `task_d5494ccdc51a`／Dispatch `ctx_f755ee7b7825`，执行机权威实际Run `run_2e917e7d019c`；worker-show核ready／live／working，Worker自身实核ZZ-20260807WMKK/admin、干净完整2b87fdf及双父／tree、原origin、固定Python3.12.13／Node24.22.3／pip check。启动request `1b135659-fefe-4a10-bf23-5bbc3a31f669`、mutation／prompt `9384d4c1-a233-486b-a658-e8274e8cfa0a`；初始turn_start_unobserved按原恢复提示先核原Dispatch与实际screen草稿后只补一次Enter，request `1884c058-94b8-4516-bd5b-dc816294ea8a`accepted／1字节，随后实际working，不重派／改spec或换sender。Orca新独立顶层树group-reply-09-arrival、setup skip、默认Codex及model／effort null。09独占共享整单锁，开工不当交付／签收；按原Dispatch及Orca唤醒继续，11–14未开始，07／12／14门槛及全部真实业务禁区保持。
- 2026-12-09：原question msg_8785c94097fb报告第1组422 passed、第2组271 passed／4 failed、第3组运行中，仅Worker当时快照结果保留。Sol独立读准确基线和需求轴复核确认 `tests/test_workbench_connectivity_reply_text.py`单函数 `test_new_arrival_keeps_empty_facts_after_unrelated_reply_version_changes`的same_day旧combined父key断言确与独立两段冲突，现按[最小测试补充决定](../dispatches/09-connectivity-test-decision.md)仅授权该函数及必要配置帮助导入。capture前显式开启两段，核双真实目标、原父及两个子key／持久状态；全部8参数、empty与首查不变、跨日建议零提交、四edit隔离及重复防重／零普通外发断言保持，不改生产默认／期限／旧echo。原question一次reply成功msg_65c81470069e；不重派或换身份，原锁保持，最终代码修改后完整重跑原三组及双JS／diff，不以旧结果或单文件通过代验收。
- 2026-12-09：原Task／Dispatch已succeeded／settled，msg_24a21d4188b8交付完整 `eb8bcf275eac0d617d1836bc86065a0b0a825566`。Sol自行从原origin无交互完整SHA无引用fetch核唯一父2b87fdf、tree09510860c3eaff4b0bfcbc03f5293320c5128439、21文件+1020/-186及允许范围／diff通过，远端源分支精确eb8，总分支／PR仍2b87。Worker最终三组422／275／744 passed，各0 failed／skipped／cancelled及双JS／干净树只记交付证据；旧失败保留。Sol已由Orca建准确eb8干净隔离树、setup skip，原三组完整验收进行中，三轴只读审查未见确证P1/P2，尚未签收。准确源push48206174128当前in_progress，不能称完整CI成功。实际Excel单帖纵向成立、多帖只算合成收尾边界且生产隔离不改；能力仍默认关闭、真实收件／阅读／上线未验。09锁保持、11–14未释放，后续须另验唯一PR准确集成四片CI及执行机自身可取性。
- 2026-12-09：Sol准确eb8隔离树原三组已正常结束，**422 passed／612.29s、275 passed／147.62s、744 passed／1486.01s**，各0 failed／skipped／cancelled；双JS／准确HEAD／diff／最终干净树通过，exit0与完整收尾标记已读回，不重复或累计覆盖。独立TEMP禁网探针6 passed／32.13s，证明quote后卖家／买家退出、库存下架或activation停用阻止mention，静默冻结后热保存／重启仍只消费旧双段一次，legacy unknown父key不补子段。首次探针未限定rootdir扫描TEMP收集失败WinError2、0行为用例执行如实保留，仅修命令隔离参数后通过，未改源码或断言。
- 三轴独立准确源码／权限审查未见确证P1/P2，实际Excel单帖纵向与合成多帖收尾边界分开。Sol另独立读准确源push [48206174128](https://github.com/reterwang/12081208/actions/runs/48206174128) attempt1完整四片ZIP，completed/success：Ubuntu workbench1014/0/0/0（147970508882）、Ubuntu core1427/0/1/0（147970509329）、Windows workbench1014/0/0/0（147970509257）、Windows core1427/0/1/0（147970509184），顺序passed／failed／skipped／cancelled。四片均检出完整eb8、运行原四根和互补矩阵；core skip由准确tests/test_autoloop_bridge.py:233及环境归因未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总，非逐条理由、不算执行。源CI只作辅助，不代算待产生的新集成CI。
- 09功能范围现accepted-offline；新S07／Local／SCRM能力默认关闭，真实收件／阅读／上线未验。唯一Sol将精确七项协调Markdown先保全，再保留eb8历史接回同一PR，09 Comments完整保留双方原文，其他源码／测试／合同／CI模式及对象必须与源全同。新准确集成完整CI和laptop32自身可取性另签收前写锁保持、11不派；07阻塞及12／14依赖不放宽，全部真实业务禁区保持。
- 2026-12-09：laptop32 从 `2b87fdfc67752798737bd97185b816ec7e08d2c7` 独立实施 09；交付分支为 `codex/group-reply-09-arrival`，由 Sol 复核后接入唯一 PR #13。新增 S07 冻结两段、首次卖家引用与原买家艾特、显式 Excel 收尾和 SCRM 双源合同。业务与发送开关未改默认，未验证真实群收件或上线。
- 实际 Excel 单帖链路通过认证入站、实际目录识别器（底层模型替身）、库存刷新、FreshPurchaseRunner 与临时 SQLite SCRM 执行器。已有原生消息首查隔离保持不变；同批多帖专项只在合成测试构造合批边界，再走原认证入站和真实收尾／观察，未替换资格、查货或转变逻辑，也不宣称常规入站已改为合批。验收框仍由 Sol 签收。
- Sol正常保全c0及源eb8历史为准确集成 `782f5ad60c1ff509d46617d9da7e9788ed3bc863`，treeaafe3e4208169e3670ccf904c22282a1843f1009，七协调差量及其余325对象全同、双方Comments原始bytes一次已额外独立核过；非force推送后本机／总分支／PR head／API一致。准确push48213648498四job进行中，尚未签收集成CI或执行机自身可取性，09锁保持。用户已新增允许本批01–06／08／09／10在09门槛后正常解决必要main冲突、验最终完整CI并经PR13合main，未来未验11–14不自动合main；此刻未合、未混main。只读后续见[准确集成门槛](../dispatches/09-integrated-ci-verification.md)，部署／重启／真实能力／真群／补历史仍禁止。
- 原链只读跟进Task task_9f2f7176751f／Dispatch ctx_4befcbeab18d已实际ready／live／working，实际laptop32 Run run_2e917e7d019c；初始turn-start未观测按原恢复提示核同草稿后仅补一次Enter成功，不重派、换sender或重发文字。源树复用且无写权限，准确782f5ad的对象可取／原引用不变与完整四片CI由其只读核验，Sol收到后另独立读回；此刻Ubuntu两片success、Windows运行中，不称集成验收通过，09锁及全部真实业务边界保持。
- 2026-12-09：原只读Task／Dispatch已succeeded／settled；laptop32完整782f5ad无引用fetch、父／tree／七协调差量及其余325对象全同、双方Comments原bytes一次，原HEAD／干净树／11引用／origin全不变。Sol另独立GET准确push48213648498 attempt1完整四片ZIP，completed/success：两平台workbench各1014 passed、core各1427 passed／1 skipped，0 failed／cancelled，四片完整SHA／四根／矩阵均核实。core skip按准确源码／环境归因未设AUTOLOOP_TEST_REPO真实队列条件，-q仅汇总、不当已执行。09全部接棒门槛现分别签收，实施锁结束；Sol独占已授权本批main整合锁，先正常保留main与本批行为／历史解决必要冲突，最终精确head完整CI通过后才PR13普通合main。11须合入后的可取且CI通过新main再派，全部真实业务禁区及07／14限制不变。
