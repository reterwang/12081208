04：系统字段与自定义文字变量贯通 S03 编辑、预览和实际发送

你是本批 Terra 执行者；Sol 已确定范围和方法。只实施本单，不派其他 Worker，不改全局模型或用户配置。遇到需要新外部数据、改变产品语义或扩大允许路径的决定，向本次 Orca 主控报告。

## 准确基线和交付策略

- 正式仓库为 `reterwang/12081208`（repo ID `1478760815`）；原 origin URL `https://github.com/reterwang/automated-group-operations.git` 仍重定向到同一仓库，保留既有登记。
- 本单唯一允许起点：`b732b04d94b4e56e8e2f8200a9d6d83496c604f2`，已验收 PR #13 的完整 head。不要跟随移动 main、分支或 GitHub 合成 merge ref。
- 写入前核对 HEAD、干净状态和远端对象可获取；不符即停止报告。新独立工作树由 Orca 创建，setup skip；不复制本机未提交目录。
- 原正式工单为 `.scratch/group-reply-configuration/issues/04-template-variables.md`，产品规格为 `.scratch/group-reply-configuration/spec.md`，共享合同为 `.scratch/group-reply-configuration/reply-plan-contract.md`。这些均在准确基线中可读；其中“候选 asus16”“本轮不派04+”“未创建PR／CI未运行”是发布前快照，已被用户最新确认覆盖。本单已授权在 laptop32 实施，01–03 已验收且上述 head 跨平台 CI 完整通过。
- 独立 `codex/` 分支提交、自测后推送分支交付完整 SHA。只由 Sol 更新唯一 PR <https://github.com/reterwang/12081208/pull/13>；你不推送总 PR 分支、不开另一个总 PR、不合 main、不部署。

## 目标与复用

运营在“自动化策略 → 群回复配置 → 商品帖缺少合规链接”分别编辑引用和艾特正文；固定文字直接可用，插入占位符后按模板渲染。提供可插入系统字段、自定义文字变量、全局／单群值及来源、恢复继承与预览，并让 S03 的实际新事件使用同一解析器和冻结快照。

已有的配置实体、四维路由授权、逐项继承／备用值、双版本 CAS、角色／CSRF／审计、草稿冲突保护、S03 两段及四组合、入站冻结、逐段账本、防重和未知不续发均已实现，必须复用。不得另建配置库、发送器、权限体系或第二个变量替换器。

一期最小系统字段：所有场景 `{群名称}`、`{商户名称}`、`{原消息内容}`；S03–S06 另有 `{违规类型}`。本单完整贯通 S03，其他场景只提供可复用字段目录和接口，不提前实施其业务。群名／商户名仅使用精确授权路由下可信群目录、已核验成员档案，原消息使用本次拟引用原消息；没有可信名称则缺值，不用 ID 或示例名补齐。原生艾特对象仍由已核验稳定身份确定。

## 允许修改路径（整单独占）

- `middle_platform/wecom_reply_configuration.py`，可新增一个纯文字模板辅助模块；`middle_platform/posting_compliance.py`、`middle_platform/posting_roster.py` 的最小可信上下文接缝。
- `middle_platform/web/workbench/admin.js`；展示缺项所需 `app.js` 及已有页面样式文件。
- 必要的 `middle_platform/business.py`、`workbench_runtime.py`、`workbench_api.py`、`workbench_bridge.py`、`workbench_remote.py` 接缝；只接本单数据和权限，不改其他业务。
- `.scratch/workbench-main-switch/local_posting_remediation.py`、`local_reply_backend.py`、`main_backend.py` 的实际消费者装配。
- `integrations/scrm106/scrm_wecom_test_quote.py` 的最小最终正文校验适配：目前拒绝任何花括号，会误伤变量值／原消息中的普通花括号；本单须让已经渲染的普通文字通过并覆盖真实契约，不能只放宽测试替身。身份、原帖、时效、指纹、幂等、原生发送及证据层次保持约束。
- 上述行为对应的 `tests/` 和 `.scratch/workbench-main-switch/test_reply_configuration_flow.py`，04 的准确交付记录／Comments、共享合同的本单扩展说明。

不要修改其他正式工单、全局执行状态或协调计划；Sol 负责回写。允许范围外确有必需改动时先向 Sol 报告具体路径／原因，不自行扩展。共享配置、前端、协议和装配在你整单交付验收前均由本单独占，不与另一机器并发写。

## 必须实现的行为与边界

1. 两段各一个正文框，无额外固定／模板模式选择；按场景显示可点插字段和自定义文字变量。每个变量可配全局值／本群覆盖、来源与备用值，恢复沿用不删本群备用值；名称与系统字段不能冲突。
2. 配置保存、预览、运行使用同一解析和渲染逻辑。自定义变量按文字替换一次，不执行表达式、脚本、递归扩展或外部查询；变量值本身包含花括号等普通文字时保留。
3. 先完成全局／本群继承，再检查启用段。保存拒绝未知变量名、坏语法、已知文字变量缺值，指出场景／正文段／具体变量。没有预览事件属于系统字段待事件，不能误判永久缺值。
4. 运行时任一启用段缺值、空渲染、不允许控制字符或最终超过 2000 字，整次引用与艾特都不提交；后台判定、违规记录／次数及台账继续且读回具体原因。关闭段缺值不阻塞其他段。
5. API／UI 保存 → 同一渲染器预览 → S03 新原消息 → 入站冻结有效变量、最终两段正文、版本与来源 → LocalPostingRemediation 协议替身和 WeComGroupOutbound 分段账本 → state／详情／前端读回，整条必须贯通。当前 `stage()` 只有 route，需要补可信事件上下文，不能留到发送时重新读配置。
6. 修改文字变量立即影响后续新触发；已入站、已排队、历史动作和 unknown 始终保留原快照，不因新值重渲染、补发或重放。全局修改仅影响沿用群；群 A 不污染群 B。
7. 正文中的姓名、普通 `@` 或占位符值不得改变原生艾特稳定目标；变量内容也不能改变引用原消息、路由或授权。不开启新场景／真实群开关。

## 验收命令与证据

使用 Python 3.12、Node 24 和已有 requirements-dev 依赖。所有用例只用临时数据、合成事件、禁网协议替身，不读取真实货盘、聊天或凭据，不启动工作台／SCRM／定时器。

2026-12-08 21:39 +08:00 已在 laptop32 自身 Orca 后台命令上下文核实：登记目录干净，后台 Git 可读正式远端且准确对象已获取；现有 `C:/Users/admin/AppData/Local/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe` 为 Python 3.12.13，requirements-dev 全部固定版本匹配且 `pip check` 通过；`C:/Users/admin/AppData/Local/OrcaDevTools/node-v24.22.3-win-x64/node.exe` 为 Node 24.22.3。执行下列命令时使用这两个已核实的绝对可执行路径，或只在当前测试进程临时前置其 PATH，不修改全局 PATH／用户配置，不安装另一套依赖。默认 `python` 实为 3.13.17，不能误用。默认 Codex CLI 0.172.0 的最小只读实际调用返回 READY／exit 0；`codex login status` 的 OpenAI “Not logged in”不代表当前自定义 provider 不可用，不因此切换 provider／模型或拷贝凭据。Worker 仍须在自己的实际上下文重新核实身份、HEAD及可执行路径。

先补必要的行为回归，再运行以下两组，及实际改动需要的专项。文件缺失必须报告，不删除测试或静默缩小覆盖：

```text
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_configured_patrol_outbound.py .scratch/workbench-main-switch/test_reply_configuration_flow.py --tb=short -ra
python -m pytest -q tests/test_workbench_wecom_reply.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_connectivity_reply_text.py tests/test_wecom_purchase_quote_mention.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_wecom_test_purchase_quote.py tests/test_group_posting_compliance.py tests/test_trade_group_patrol.py tests/test_workbench_posting_counts_ui.py --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

重点覆盖 T02／T03／T05／T06／T07／T17：继承与恢复备用值、合法与非法名称、关闭段缺值、运行整组不发且台账照常、系统数据缺失、渲染后长度、一次文字替换、普通花括号实际 SCRM 合同、热生效／旧快照不变、角色与版本冲突、UI 插入／预览及实际协议账本读回。不要增加照抄实现的测试；验证实际行为。

最终全场景变量和多违规合并组合留工单 14，但不能因此省略本单 S03 的完整接线和验收。不将离线替身结果描述为真群送达。

回报必须包含：工单号、执行机、实际 Run／Task／Dispatch，基线与交付完整 SHA，独立分支／远端可获取性，精确文件差量，实际测试命令和 passed／failed／skipped／cancelled，仍未接入／未验项，未触碰运行实例的事实。按 Orca 指引报告 worker_done；出现登录、Git、基线、范围、写锁或真实数据等阻塞时如实报告，不能自动换机器、重派或降级。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
