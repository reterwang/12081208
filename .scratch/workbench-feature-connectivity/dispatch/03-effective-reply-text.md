# 03 有效文案到实际正文：整票实施

你是Orca Terra执行Worker，仅交付03整票，不是本程序主控。Sol为`orca_session_id:95f6226c-4953-4c48-ac08-5455275d463a`，唯一Run `run_9a35a14b3d78`，唯一总PR #10。完整01–24由Sol自主持续推进，25未授权。

## 基线、当前授权与开工闸门

- 唯一正式远端`https://github.com/reterwang/automated-group-operations.git`。
- 固定完整开工SHA：`ed4289e54f690e996c2328b3fb641882c957e5fd`。该版本串行集成01、23及02返工6af5b2c，包含当前CI豁免文档；本派单仅在Sol完成接缝复验、开发分支push精确读回和释放02整票锁后启动。不得从Worker6af分支或主控未提交目录开工。
- 开工先读`git rev-parse HEAD`、`git status --porcelain`、`git remote get-url origin`，必须是上述精确SHA、干净检出及正式远端，否则停止写入问Sol，不reset/switch旧目录。实际Worker身份复核后台Git读取、隔离Python依赖和现有默认Codex/Magpie可用性，不复制凭据、不新登录、不改模型/路由。
- 必读本检出`AGENTS.md`、`GLOSSARY.md`、`docs/agents/issue-tracker.md`、`docs/agents/triage-labels.md`、`docs/integrations.md`、本程序`spec.md`、`orca-program-brief.md`、`issues/03-effective-reply-text.md`、`decision-ci-waiver-2026-12-04.md`及相关ADR（若存在）。按tdd技能先写真实行为反例；ticket-drafts只是历史，实际基线和当前授权以本自足派单为准。
- 03无业务前置。02完成后整票取得下列全部文件锁，04/05/07/12/20/22如争同文件仅调度等待，不新增业务依赖。每台默认一个Worker；本票asus16，默认Codex，不传model/effort，新工作树setup=skip。
- **CI本轮经用户明确豁免**：不主动触发/重跑/等待Actions，不以计费阻塞交付；后续本票commit/merge消息适用时加`[skip ci]`。只记豁免而不记CI成功；不重写已交付提交、不改workflow/全仓Actions/付费/分支保护。产品缺陷、必要测试/浏览器和Sol验收仍不可跳过。

## 一次性整票写锁

允许修改但不要求全部修改的产品文件仅限：

```text
middle_platform/wecom_inventory_reply.py
middle_platform/wecom_group_rules.py
middle_platform/workbench_runtime.py
middle_platform/web/workbench/admin.js
middle_platform/web/workbench/app.js
.scratch/workbench-main-switch/sample_inventory.py
```

允许现有测试文件：

```text
tests/test_wecom_inventory_reply.py
tests/test_workbench_wecom_reply.py
tests/test_workbench_wecom_group_rules.py
tests/test_workbench_bridge.py
tests/test_workbench_connected_api.py
tests/test_workbench_remote.py
.scratch/workbench-main-switch/test_sample_inventory.py
.scratch/workbench-main-switch/test_local_reply_backend.py
```

仅预准新增`tests/test_workbench_connectivity_reply_text.py`及本票证据`.scratch/workbench-feature-connectivity/evidence/03-effective-reply-text.md`。证据记录本票Task/Dispatch、基线/实际分支、真实命令与结果、首次失败及修正、浏览器/版本/行为和外部缺项。正式票、账本、brief、dispatch与总PR由Sol唯一写入。

首交付232fad0独立审查后的最小扩围：额外授予`middle_platform/wecom_group_replies.py`单文件，限首查文案freshness守卫从公共业务来源/条件门禁分离并正确接入既有首查准备事务，不改运输协议/动作键/目标/租约/回执。完整返工条件与新增反例见`03-rework-first-reply-freshness.md`。03原锁继续保留，未验收集成或解锁；不得修改arrival/outbound或后续运输票绕过问题。

API/remote/bridge产品当前已有payload透明转发，本票不默认授锁；business/server/config、启动脚手架、SCRM、原生运输、其它测试/票/证据均不在写锁内。若有确实必要缺口，先问Sol具体单文件扩围，不先改或拆半票。

## 必须贯穿正常入口与实际动作

1. **明确有效关系。** matched、empty、new_seller均可在正常配置页明确选择继承全局默认或分群覆盖；读回保存值、实际生效值、来源和版本。不用空白表达继承；全局A和群B同时存在时，明确覆盖才使用B，继承使用A，两套入口不能各自宣称不同的当前有效正文。
2. **旧配置无损。** 旧分群三个正文原样保留为已有覆盖，即使等于旧默认也不能推断继承；未配置的群沿既有默认。新增全局new_seller必须兼容旧matched/empty两字段持久记录，不直接索引缺字段报错、不重置旧值或版本。旧无版本写请求采用确定迁移或拒绝策略，不盲写覆盖新版配置。不要改变规则启用、等待时长/窗口、实例范围、暂停起点或业务数据。
3. **一个有效解析和渲染规则。** 当前全局matched/empty有`{group_result}`和`{other_result}`占位符、分群三文案却是普通正文；不能只合并字典而让消费者发出裸占位符。兼容既有事实安全校验；new_seller是独立分支，不强迫它带库存结果占位符。matched、empty、unknown分别处理，未知或缺依赖不能套无匹配文案。仅渲染已核验值，不产生未核实数量、链接、可售承诺。
4. **修实际样本硬编码覆盖。** 当前`LocalSampleRules._test_reply_preview()`先取父预览、后重写硬编码正文；接通配置必须落到随后的实际受限提交，不只改详情预览。保留最多三件、可信型号/内存/容量/成色/价格/数量、固定样本声明、无链接/无@、准确求购引用、dataset_id/product_ids和原授权限制。从正常配置入口保存后，用**新合法求购触发**捕获隔离通道实际正文，与本次预览一致；保存本身零发送/零启用/零旧动作重放。
5. **版本及来源不串义。** 用独立文案来源/有效版本字段，不覆盖库存provenance现有`source=sample-miniapp-json`或CSV来源。元数据能够辨别确切路由、文案分支、继承/覆盖来源及参与版本。预览决策后配置变化不能静默混版或发旧正文；可沿现有完整预览比较拒绝`test_quote_preview_changed`，等待新的合法触发，不换key补发。
6. **冲突保留草稿。** 全局、分群均验证适用版本；陈旧编辑准确返回冲突，UI保留草稿并可载入新值。切换群/继承模式、刷新、重启后有效值与版本/来源一致；未保存草稿不展示为已生效。不绕CSRF/角色/审计或另造发送入口。
7. **后续接缝而非提前关票。** 首查、到货、新卖家消费者可共用本票的有效解析/渲染规则，14/18/19各自验其正式实际运输正文，本票不接管其文件和成功声明。整改固定正文继续不可自由编辑。保留01进程起点、02各层未来起点、SCRM原时间recovery零自动外发，以及未知/中断/已提交动作原key与inspect语义。

## 验收矩阵与命令

至少覆盖全局继承→群覆盖→明确切回继承、两群隔离、全局A/群B的正确来源；matched/empty新触发实际正文捕获；unknown/缺查数/来源/权限零提交；样本声明及可信明细完整；new_seller全局/分群及共享解析持久化；旧全局两字段、旧分群完整值、恰等旧默认、重启无损；两个编辑端冲突/保留草稿；决策后改配置、空白/过长/非法字符/错误占位符拒绝；保存/刷新/重启不发、重复或不明回执不重试。

使用本机隔离项目Python，不用真实SCRM环境。先运行新增专项（若创建），随后至少：

```powershell
$python = Join-Path $env:LOCALAPPDATA 'OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe'
& $python -m pytest -q tests/test_workbench_connectivity_reply_text.py
& $python -m pytest -q tests/test_wecom_inventory_reply.py tests/test_workbench_wecom_reply.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_bridge.py tests/test_workbench_connected_api.py tests/test_workbench_remote.py
& $python -m pytest -q .scratch/workbench-main-switch/test_sample_inventory.py .scratch/workbench-main-switch/test_local_reply_backend.py .scratch/workbench-main-switch/test_main_backend.py .scratch/workbench-main-switch/test_local_admin_ui.py
& $python -m pytest -q tests/test_wecom_test_purchase_quote.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_wecom_new_seller.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_runtime.py tests/test_workbench_connectivity_scrm_recovery.py tests/test_workbench_end_to_end.py
node --check middle_platform/web/workbench/app.js
node --check middle_platform/web/workbench/admin.js
git diff --check
```

以最终交付产品版本走正常connected配置页，证明全局/群覆盖/继承、有效来源与版本、冲突草稿保留、保存零发送；实际新触发正文捕获也必须同版。先读当前`orca skills get orca-cli --reference references/browser.md`，tab不focus、密码stdin、PowerShell引用`'@eN'`、清浏览器进程ORCA_ENVIRONMENT/ORCA_PAIRING_CODE。SCRM按需浏览器若跳过单列，不用工作台页面冒充SCRM验证。

测试清真实SCRM/WeCom/Trade/Middle Platform/Autoloop/Q13/工作台环境覆盖，使用空env、独立数据/DB/回环端口和合成适配器。不占19483/19484/18082/18079，不读正式货盘/凭据、不重启受管服务、不改回调、不调真实模型/通知/平台写入/外发。standalone脚本如新增/修改须顶部USER_CONFIG及CLI覆盖；不新增内联注释、单字母变量，不修无关问题。

## Git交付、返工与停止条件

- 仅本票独立开发分支获准commit/push，不推main/总集成分支，不另开PR。该机缺作者配置时，本票明确准许仅命令级`git -c user.name=Reterwang -c user.email=Reterwang@gmail.com`，不写local/global/system配置或改认证；提交消息适用时加`[skip ci]`。
- 交付前fetch正式总集成分支；若出现新已验收产品SHA须合入重验，纯主控账本文档不无限追赶。机械/业务冲突交Sol，由本Worker修本票功能；Merger不代补尾工。
- 推送后精确读回完整ref/SHA，报告固定基线祖先、完整diff清单、版本、正常入口→持久配置→新触发→实际正文/元数据→页面读回，passed/failed/skipped/cancelled分别记录，历史失败保留。CI经用户豁免，不将其未运行记为通过或等待它。
- 按本次preamble用worker_done回报。缺权限/协议/范围/方法需变时向Sol提最小问题并结束回合等答，不转问用户、不换模型/机器、不拆半票或抢后续票。全锁保留到Sol独立验收、集成复验、push精确读回后释放；03不是完整程序结束，25仍待另授权。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
