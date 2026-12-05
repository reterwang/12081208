# 06 主控独立验收：可信图片进入业务识别

Updated: 2026-12-05 14:04 Asia/Shanghai

## 当前结论

2026-12-05新聊天直接本机接管，用户明确停止使用Orca并要求强阻塞先跳过。06当前冻结、释放执行锁以推进16；原a104及四文件未提交返修留在原06树，未集成，不计整票通过。当前新增独立冲突/文字分支专项14P/25.93秒，工件`06-direct-conflicts-initial.xml`。组件物化现3F/1P、1.74秒（`06-materialization-red.xml/.log`）；独立组件部署、junction与短写问题尚未闭环。最小Win32探针固定9级目录后可阻止目录替换，临时完整写成功，但保持锁时os.link/绝对FileRenameInfo发布WinError32，相对handle发布WinError87，见`06-materialization-win32-publish-blocked.log`。未新建helper、未改依赖/调用，不进入另一轮底层研究。恢复此票须先解决该机制并重取最终正常链与页面证据；历史Orca页面回执不当本轮新证据。

本轮独立审查在正常短临时路径再次发现当前未提交冲突返修仍有3个公开反例：续图省略完整型号的两种写法仍建立原256G/2台需求；单图并列15Pro/16Pro两独立求购反而都被阻。互补图文、复选规格及缺source IDs三项阳性通过。工件`06-readable-review-probe-shortpath.xml`为3F/3P、7.17秒，原probe在ignored runtime；更早长路径6F只是fixture路径失败，不计产品结论。随06冻结保留，后续恢复时须修复并重新验证，当前不阻16。

06首固定产品a104已push原票分支并有同产品实际页面回执；主控独立核心通过，但两轴发现独立SCRM部署依赖和readable提案内容冲突两项P1，交原owner返修，尚未验收集成或正式开启。19票代码集成/7票整票关闭数不变。沿用Run `run_9a35a14b3d78`、唯一集成分支和总PR #10，无新远程Task/Dispatch。CI经用户明确豁免，不查询/触发/重跑/等待，豁免不计通过。

## 精确基线与完整范围

- 基线为已验收并push精确读回的18集成 `f7067a8144b3998886e3fe21389000eebdf12472`；18集成后5项、Node/diff均通过并完整解锁。
- root创建独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-06`、分支 `codex/connectivity-local-06`，核精确HEAD/clean；唯一owner `/root/prepare06_resume` 又现场核相同HEAD及clean后开工，不追后续协调文档tip。
- 最新授权为协调树dispatch/06的完整11产品、具名测试/说明锁，16/20共享整文件等待，21待20，24最后。media/config/server等其它文件默认只读；具体断点须交Sol最小范围决定。

## 冻结方法及验收入口

正常11042图片回调先持久原消息/逐图待交接身份，全部原图取得并在显式授权scope/hash根物化后，才以同稳定event一次提交完整media outbox；不得先交空media、换ID或恢复旧数据绕起点。原媒体resolver的数量、字节、像素、MIME/解码/SHA/路径与替换防护保持。

沿同标准full工厂、TradeRecognizer/ControlledRecognizer有界只读工具循环、目录与04/05逐件验证。Sol已确认可用具名record_image_evidence收集有限提取提案；应用绑定逐图event/native ID、顺序/数量/SHA/MIME及实际model/call/finish，模型不授来源verified。材料与人工原文分开，不把图中URL升级执行原链接；多图不完整/冲突/预算或过滤失败明确待核，保留独立文字分支。两个已批准的rules/collector来源守卫只消费本批已持久逐图证据。

原巡检unsupported_content仍待核；06不扩原生图片引用或图片求购的机器发送协议，15/18源图保护保留，零普通消息兜底。正常connected批次/事项/待办逐图回看及重启持久，状态区分媒体交接/图片可读/视觉实际装配，不把字段非空或文本回退当视觉就绪。

先红后绿从真实CallbackHandler原图交接及标准full正常业务主链验证，只替换外部下载/模型等具名依赖，不预制Recognizer/service或结果。最终固定产品/必要接缝、独立两轴及同源码实际Orca页面通过后，再收交付SHA、唯一串行集成/必要接缝/push精确读回才释放全锁。正式媒体/视觉授权、部署根及真实效果继续外缺，不读真库/凭据、不合main/部署/启规则或真实外发。

## 实施首红回执

13:39收到原owner回报：`06-primary-red-01.xml` 为1F/5.93秒；真实CallbackHandler的11042图片入站返回正常200，原文已保存，但原稳定event在source outbox中0行，公开断点符合预期。未预落中台媒体或直POST制造起点。该阶段为作者首红回执，主控尚未独立执行固定候选，不计验收通过。唯一内部执行者`image_source_handoff`负责两SCRM文件及具名相邻测试；owner继续11锁内标准视觉循环和04/05接缝，无扩围。

13:50作者回报source首绿1P，相邻51P/1F，源子执行已结束；业务、逐material和页面仍在实施，未固定产品。这些是作者阶段结果，非主控验收。UI三文件随后按已批准完整文件独占交一个内部执行者，固定候选前结束释放双轴槽，完整11产品锁及唯一owner不变。

13:53主控核协调products/tests相对精确f706全diff为空，清环境后独立运行既有`test_wecom_callback_reaches_same_workbench_as_one_purchase`，**1F/2.91秒**，确在source_batches旧完整字典期望处失败；原owner指出该预期漏已验收identity_mapping。工件为`runtime/connectivity-acceptance/06-f706-baseline-source-batches.xml/.log`。允许仅已授该相邻测试中补准确完整投影和身份断言，不删除输入、松字典或改身份逻辑。主控先以另一个`test_wecom_posting_evidence_distinguishes_group_echo_from_quote`误查，结果**1P/2.34秒**（06-f706-baseline-ingress-mapping.xml）；该阳性不代替真正失败或06最终验收，已向owner更正node。

作者`06-business-matrix-01.xml`首轮**17P/0F/0E/0S，34.351秒**已由主控解析XML及全部node；包含真实PNG求购/JPEG多商品、逐图材料、跨图/跨商品拼接、矛盾/错源/缺图/重复digest/图内URL，以及resolver/vision/过滤/长度/预算/提供方失败仍保留独立文字、recovery/重启。尚未固定产品，不能把此阶段结果当最终验收。原生图片来源拒发及实际同源码页面仍待完成。

Sol确认回看位置：下载/物化前的失败留SCRM原会话/媒体交接页面的安全状态与原因，不制造空media的connected批次；成功完整交接后resolver/vision等失败由原connected批次/issue回看。需要真实页面入口而非仅DB/私有方法，沿已授demo文件最小显示，不扩中台事件协议。正式媒体/视觉权限仍外缺。

## 首固定候选a104的独立验收

root核a104精确唯一parent=f706，13文件实际范围和diff检查通过；由git archive创建只读固定源码 `runtime/connectivity-acceptance/06-a104512-sol`。清全部真实运行配置继承、使用隔离venv及禁缓存后，执行本票业务/UI、wecom ingress及trade_media：**111P/0F/1skip，64.84秒**；工件 `06-a104512-sol-core.xml/.log`。唯一skip为Windows真实symlink创建不可用，不计通过；其它模拟reparse/替换防护正常。

作者同精确a104回报actual Orca页面 **1P/62.38秒**，覆盖正常买卖图片、原batch/issue/demand/runtime回看及SCRM/dashboard缺root安全原因，journal业务仅GET，临时资源finally清理。作者必要相邻 **215P/1skip/28.89秒**，与root独立结果分列，未跨阶段累计。实际工件仍待root核原件。a104及票远端精确一致由作者回报，root最终交付另行精确核验。

Standards发现独立组件只发布本目录，a104物化却动态导入middle_platform.media且组件requirements无Pillow；仓根夹具掩盖独立运行失败。Spec以正常回调/full公开链独立复现 **2F/5秒**：caption_image和image_image逐图均readable，但同商品256G/2台与512G/3台矛盾仍登记前者；原永久conflict例只依赖模型自报。探针及XML为 `runtime/connectivity-acceptance/06-spec-a104512/test_readable_conflicts.py` 与 `06-spec-readable-conflicts-a104512.xml`，历史失败保留。

Sol已在dispatch/06冻结最小返修方法：仅扩本组件具名物化helper及requirements，核心resolver不改；沿逐件材料验证增加有限明示字段冲突拒绝，保不同商品/互补材料阳性，永久公开反例及最终同产品页面重新验证。原owner继续原分支，无重派/解锁；正式缺项不因合成通过关闭。

Standards后续实测再发现两项P2：预检scope后、创建前替换Windows junction，完整76字节PNG已写到授权root外，事后验证失败未清外部文件；以及独占最终digest文件写入9/76字节后OSError残留，后续合法同图永久失败。探针以固定a104方法和resolver、临时目录/无网络执行，原件由审查者安全清理。主控已明确写前固定目录身份、受控临时文件完整校验再原子不覆盖发布、仅清本次自建残片的方法，保持原最小扩锁，不另改media.py。
