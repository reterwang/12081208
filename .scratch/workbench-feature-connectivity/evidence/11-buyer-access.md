# 11 买家本人认证与受限页面：隔离交付证据

日期：2026-12-05。复用 Run `run_9a35a14b3d78`、总 PR #10 与原 owner `/root/review_04_final`，没有新建 Run、Task、Dispatch 或 PR。

- 开工基线：`23648a52b1066867379654d548914158224b5921`，开工 HEAD 精确一致且干净。
- 独立票树：`C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-11`，分支 `codex/connectivity-local-11`。
- 首轮产品及永久测试固定提交：`bc11f1e0062f2188c4e721328b1526708cf2f2ac`。
- 独立 Spec 发现刷新误绑定查看者后的最终产品提交：`c42e6050c0673eb36b836e8e954a7de580a5af5b`，只在首轮上修改 goods.js 的一行 viewer 选择和新增两项 UI 永久配对。原报告保留。
- 首次实际浏览器永久 helper 提交：`524e73443280fb1521ea51947ad8d098f31198e3`，含 A 同页点击「刷新货源」后复制实际地址交给 B 的步骤；产品与 `c42e605` 完全一致。Standards 异常清理返工后的最终 helper 为 `c4b418f635d8d2639af32de37897ad18984caa0a`，见下方独立记录。
- 产品仅 6 份：`business.py`、`workbench.py`、`workbench_api.py`、`workbench_bridge.py`、`web/workbench/app.js`、`web/workbench/goods.js`。没有改 `goods.html`、contracts、server、remote、配置或存储实现。
- 新增永久后端/UI测试；旧测试只精确修改 `tests/test_workbench_connected_api.py` 三处买家合同断言。浏览器 helper 与本说明在后续提交，产品相对 `c42e605` 零变化。
- 说明为 `docs/buyer-access.md`；未改并行 14 的 `docs/integrations.md`，未写主控状态或其它工单。

本记录对应本方隔离接线与保护。正式提供方本人认证和链接合同仍外缺，不能据本票的合成通过宣布正式买家访问已启用。产品已交主控固定对象独立验收；是否集成及最终交付 SHA 由主控最终回执关联，不追随未指定协调 tip。

## 最小实现与保留合同

1. 标准工作台工厂显式接受 `buyer_credential_reader=None`，只消费当前请求中经外部验证、已经发行的不透明 credential，再交既有 Bearer/backend 认证。不发行、缓存、持久化或回显凭据，不新造买家登录、续期、退出、TTL、凭据库或动态插件加载。
2. 显式 Authorization 只要存在就优先，空值、坏格式或认证被拒绝均不回退。无读取器/提供方异常为 503 `buyer_auth_unavailable`，无上下文为 403 `buyer_auth_required`，坏凭据/撤销/主体冲突为 403 `buyer_auth_failed`。页面只消费有限错误码，不展示提供方异常。
3. bridge 与 service 的两次认证主体在任何库存查询、商品链接生成前核对。直接 service/API 仍独立认证，直接 server 缺 Bearer 保留既有 401，伪造 Bearer 保留 403。
4. connected 结果按钮使用实际保存 `result.link`；商品使用实际 `backend.product_link`。HTTPS 保留外部 origin、路径、参数、片段；不把外部同形地址悄悄本地化。HTTP 例外仅明确合成来源加受控 loopback，provider 来源的 HTTP loopback 拒绝。
5. 商品查询复用 07 `query_goods_snapshot`，结果/商品页面消费一致的权限、实际主体、查询范围、来源、完整覆盖与 outcome。缺项、冲突、超时和拒绝清旧内容，不显示可信 empty；源观测缺失仍为缺失。
6. 有权 B 打开 A 的结果按 B 全授权范围重查；保留旧条件、优先群排序/小计及其他获准群，不要求 B 等于原买家，不强制原群。最新条件入口仍取实际生成 URL。
7. 只有显式 `mode=simulation` 保留本地演练按钮及测试 viewer。既有显式 sandbox 与合成库存来源分别核对：标准 full 不启 sandbox；full 的 synthetic 库存来源不会开放身份选择。
8. connected 无原显式 viewer 选择时，只展示认证主体，不将其自动反写 URL 或下一次请求。A 刷新后的普通地址可供 B 本人认证重查；原显式 selected=A 则继续拒绝 B，不放宽一致性校验。

## 公开来源与合成认证夹具

`BuyerCase` 从既有持久 SCRM 入站出发，使用标准 full 工厂、正常识别与业务生成结果；运行前装配外部合成 `BuyerBackend`，没有构造成功 service 后替换结果。SCRM、服务与 connected 工作台使用独立临时数据，外发关闭。

独立 `SyntheticBuyerProvider` 只在测试中作为单独 Flask 应用挂载。它经真实 HTTP 账号密码表单发行 opaque context/credential，自己保存关联与撤销；浏览器通过该表单取得 HttpOnly 上下文，再由产品 reader 验证并提交 backend 认证。主 HTTP 阳性使用独立匿名买家 client；实际浏览器先证明管理员登录本身不能查看，再完成该独立认证。没有直接注入 cookie、全局 Authorization、手工 header 或在产品放固定 token。密码使用 stdin 填写，日志脱敏；没有读取真实提供方或正式凭据。

## 永久红绿记录

报告根：`C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol/runtime/connectivity-acceptance/`。原报告不覆盖，失败与误写测试如实保留。

| 场景 | 红例及实际原因 | 绿例 |
| --- | --- | --- |
| 默认 reader 未就绪 | `11-red-default-reader-public.xml` 1F：正常 SCRM 生成及外部认证后原响应 403，没有准确表示接入缺项 | `11-green-default-reader.xml` 1P |
| 真实结果/商品链接 | `11-red-generated-browser-handoff.xml` 1F：未返回 `result_link`；`11-red-generated-product-public.xml` 1F：商品入口被重建成本地路径，丢 origin/参数/片段 | `11-green-generated-browser-handoff.xml` 1P，含重启 |
| 同次认证不同主体 | `11-red-authenticated-subject-change.xml` 1F：原来 200，页面 viewer A、query_receipt viewer B，实际按 B 查询 | `11-green-authenticated-subject.xml` 2P：冲突在查询前拒绝，正常访问仍通过 |
| 坏认证主体 | `11-red-invalid-authenticated-identity.xml` 4F；bridge 修正后 `11-red-direct-invalid-identity.xml` 2P2F：直接 service 仍接受空白/控制字符 | `11-buyer-auth-query-final.xml` 38P，直接 API 及 bridge 均在查询前拒绝 |
| UI 实际保存结果链接 | `11-red-ui-persisted-result-link.xml` 1F | `11-green-ui-persisted-result-link.xml` 1P |
| UI 初始未认证状态 | `11-red-ui-initial-auth-state.xml` 1F | `11-green-ui-initial-auth-state.xml` 2P |
| UI 查询依据展示 | `11-red-ui-query-evidence.xml` 1F | `11-green-ui-query-evidence-v2.xml` 3P |
| UI 严格 07 证据 | `11-red-ui-strict-query-proof.xml` 8F1P | `11-green-ui-strict-query-proof.xml` 12P |
| UI 三类认证错误/重新认证 | `11-red-ui-auth-errors.xml` 3F | `11-green-ui-auth-errors.xml` 15P |
| UI 外部商品/最新入口 | `11-red-ui-generated-navigation.xml` 2F | `11-green-ui-generated-navigation.xml` 17P |
| UI 缺范围/受控 loopback | `11-red-ui-scope-and-loopback.xml` 3F | `11-ui-final-and-07.xml` 32P |
| 纯 simulation 精确兼容 | `11-red-local-simulation-compatibility.xml` 1F1P：实际复现纯演练按钮指向 `sandbox.invalid`；connected 合成库存外部 HTTPS 阳性保持 | `11-green-local-simulation-and-ui.xml` 34P |
| Spec P2 刷新后转发 | `11-red-refreshed-forwarding-identity.xml` 1F1P：A 首次成功后刷新自动写 `?viewer_id=merchant-ui`，将普通地址绑定 A；显式 selected 冲突拒绝原本通过 | `11-green-refreshed-forwarding-identity.xml` 5P / 2.17s：A 刷新不反写、B 上下文同源入口、显式冲突拒绝、simulation 与初始隐藏保持 |

非产品红例与精确测试修正：

- `11-red-reader-unavailable.xml` 1F 是 fixture 把 bound method 直接替换到 `OpenerDirector.open`，使 SCRM probe 失联。改成 lambda 按原调用形式转交后，才得到上述真实默认 reader 红例；不将该夹具错误计产品缺陷。
- `11-red-generated-product-link.xml` 1F 是测试错误假定 07 有 `query.scope=all_authorized`。真实合同为显式 `group_id/seller_id` 的空串表达全部授权，精确纠正后再跑真实商品链接红例。
- `11-green-ui-query-evidence.xml` 名称含 green，实际 2P1F；正则跨越源观测与我方查询时间，改为对应 `dt/dd` 语义节点，v2 通过。不覆盖旧报告。
- `11-buyer-auth-query-pairs.xml` 实际 37P1F；唯一失败是直接 server 缺 Bearer 误期望 403，既有合同为 401。经主控核对，只改该具名断言；伪造 Bearer 403 与独立认证阳性保留，产品 server 未改。后续 `11-buyer-auth-query-final.xml` 38P。
- `11-existing-buyer-first.xml` 31P3F：两份参数化旧用例期待无 reader/无 credential 仍 200，改为 503/unavailable 且不调用 runtime，并保留 selected+合法 Bearer、补无 selected+合法 Bearer 阳性；另一份上游故障用例只加合法买家 Bearer，让它到达原 runtime 故障，原 503/不回退/脱敏断言保留。未给通用 fixture 装 reader，未批量允许任意凭据。

## 最终专项与必要接缝

| 验证 | 实际结果 |
| --- | --- |
| 本票后端主矩阵 `11-buyer-auth-query-final.xml` | 38P / pytest 74.25s |
| 补充 provider 来源 HTTPS 原样/HTTP loopback 拒绝 `11-provider-link-pair.xml` | 1P / 3.02s；归一化 provider 源夹具，不是正式提供方验收 |
| 本票 UI + 原有 07 UI `11-green-local-simulation-and-ui.xml` | 34P / 9.32s：31 本票 + 3 原 07 |
| 必要旧 buyer/remote/转发接缝 + 直接 API 具名修正 `11-existing-buyer-compatible.xml` | 35P / 8.17s，202 deselected；含与本票主矩阵重合用例，不把各报告数相加冒充唯一用例数 |
| 主控固定 `bc11f1e` archive 独立后端及 UI 两专项 | 主控回报 70P / 90.99s；不是本票自测替代独立审查 |
| 独立 Spec P2 返工后的具名 UI 接缝 | `11-green-refreshed-forwarding-identity.xml` 5P / 2.17s；未为一行 UI 改动机械重跑全部 70 项 |
| 两份 JS `node --check`、`git diff --check` | 通过 |

主矩阵覆盖管理员/自填 viewer 不能替代本人、显式空/畸形/伪造 Bearer 不回退、坏 reader 返回、提供方异常、撤销、selected 冲突、两次认证变化、有权 B 转发、旧条件及其他授权群、权限变更和无权商品、缺列表/覆盖/身份/来源及查询失败、坏商品链接。使用提供方夹具实际撤销证明失效拒绝；没有据未知正式 TTL 编造过期时间测试。

## 实际 Orca 浏览器

显式运行 `ORCA_CONNECTIVITY_BUYER_BROWSER=1`，选定 `ORCA_BROWSER_WORKTREE=path:C:/Users/admin/orca/workspaces/自动化群运营系统/workbench-connectivity-sol`。首轮实际产品为 `bc11f1e`，后续 Spec P2 返工为 `c42e605`；新增浏览器 helper 仅写本票测试。首轮正常路径总是给 B 使用 canonical 保存地址，不能替代刷新后复制实际地址的返工验证。

`11-buyer-browser-first.xml`：**1P / 87.73s**（JUnit suite 87.727s）。正常生成结果 `43aaa10beaf085962ffa07b3fc2f7b4d908e9a5d`，最新结果 `4a82b349585a192d0cfb39bd910ca70ecc67e434`；临时 origin `http://127.0.0.1:3506`。

正常步骤：工作台账号表单登录 → 求购详情真实「打开买家结果」按钮 → 新页面先明确需要买家认证且无货源 → 独立合成 provider 表单登录 A → 按 A 两授权群显示商品和 07 依据 → 实际生成商品入口/返回/刷新 → 原条件保留并点击实际最新条件 URL → provider 正常认证 B 打开 A 旧链接，只显示 B 其他授权群的原条件货源 → 缺覆盖清除旧商品 → 来源恢复重新核对 → provider 撤销后再次刷新清除商品、详情与身份。没有测试身份选择器、公开数据或模拟身份回退，外发记录 0。

工件目录：`runtime/connectivity-acceptance/11-buyer-browser-first/`，包含 `buyer-browser-log.json`、`buyer-browser-receipt.json`、`buyer-browser-cleanup.json` 与从 Orca 临时截图复制保存的 `buyer-browser-1.png`（A/07）、`buyer-browser-2.png`（B/旧条件/新入口）、`buyer-browser-3.png`（撤销清空）。55 条浏览器操作记录无 error，日志未包含合成口令、context 或 credential。三张截图由本票及主控分别目视。

清理读回：自建页 `d201fc8f-db92-4ba3-851b-446f72e9a960`、`cf684faf-5ba5-438a-9247-986af5cc07cb` 均关闭，工作树 tab 列表为空；服务线程 `false`，3506 已无 listener。未碰受管 19483/19484/18082/18079。默认 opt-in 测试跳过不计通过，本次单独实际运行计上述 1P。

P2 返工的浏览器前置记录 `11-buyer-browser-refreshed-forwarding.xml` 为 1P / 86.21s；其 helper 在 A reload 后复制实际地址，尚未强制同页点击「刷新货源」。该报告保留，但不据此声称刷新绑定问题已被真实浏览器反例覆盖。最终 helper 另增加同页真实刷新、等待、检查 URL 无 viewer，再读取 snapshot.url 供 B 通过外部 provider 表单认证，使用独立 final 报告。

最终 `11-buyer-browser-final.xml` 为 **1P / 86.17s**（JUnit suite 86.173s），使用 `524e734` 的永久 helper、`c42e605` 的最终产品。A 已认证后实际同页点击「刷新货源」，再从正常浏览器 snapshot 取得 `http://127.0.0.1:6804/results/43aaa10beaf085962ffa07b3fc2f7b4d908e9a5d`，无自动 `viewer_id`；把该实际刷新地址交给外部提供方认证 B，B 正常按本人其他获准群看到原条件结果。其余商品/返回/最新生成入口、未知清空、恢复及撤销清空步骤也通过。

最终工件在 `runtime/connectivity-acceptance/11-buyer-browser-final/`：日志 59 条操作、0 error，receipt 明确保留 `forwarded_refreshed_browser_url`，cleanup 与三张 PNG 已保存。自建页 `8ea840da-dcdc-4fd5-a2e2-9bf794342078`、`e866493e-9add-4fb9-9b22-0ad933adb7db` 均关闭，服务线程 false，6804 已无 listener，工作树 tab 列表为空，外发为 0。没有用 canonical 保存地址替代该新阳性，也没有放宽原显式 selected 的冲突拒绝。

## Standards 夹具清理边界返工

产品两轴审查及前述实际浏览器证据保留。独立 Standards 随后发现永久 helper 在建立 server、启动线程之后才读取必需 `ORCA_BROWSER_WORKTREE` 和创建证据目录，且这些步骤位于 try 之前；前置环境/目录异常会绕过资源释放。原 finally 在第一个 tab close 失败时也会跳过其余自建页。正常路径通过不能证明这两条异常路径已正确清理。

仅在本票测试文件作最小返工，固定 helper SHA 为 `c4b418f635d8d2639af32de37897ad18984caa0a`，产品相对 `c42e605` 零变化。环境及目录先完成预检，server/线程取得和启动都纳入 try；关闭各页分别捕获错误，仍继续尝试其余页、shutdown、server_close 和线程等待。未成功启动的线程不调用会等待 serve_forever 的 shutdown；服务关闭和日志写入的错误也保留。清理有错误时用 BaseExceptionGroup 同时保留原业务异常和清理异常，不把失败吞为成功；cleanup 记录实际已关闭/失败页和有限错误类型。

确定性验证只替换该测试 helper 对宿主资源/Orca CLI 的边界，不访问真实浏览器或后台资源：

- `test_buyer_browser_preflight_failure_starts_no_resources` 两参数分别验证缺必需环境与目录被文件阻断；两者都须在 server/thread 工厂调用前失败，启动数为 0。
- `test_buyer_browser_thread_start_failure_still_closes_the_created_server` 验证 server 已取得、线程启动异常时仍关闭 socket，且不向未启动线程调用 shutdown/join。
- `test_buyer_browser_first_close_failure_still_closes_other_page_and_service` 注入原浏览器流程失败和第一个 close 失败，验证另一页仍关闭、服务 shutdown/close、线程 join，最终异常组同时保留原流程和 close 错误，cleanup 明确记录失败页。

`11-red-browser-cleanup-faults.xml` **4F / 1.70s**，分别实际暴露过早 server 调用、线程启动失败后未关闭 socket、以及只尝试关闭第一页。最小修正后 `11-green-browser-cleanup-faults.xml` **4P / 1.13s**，40 deselected。未为夹具清理改动机械重跑 70 项产品矩阵；成功实际浏览器路径另存 final-cleanup 报告，原 final 工件不覆盖。

使用固定 `c4b418f` 再次实际运行同一浏览器节点，`11-buyer-browser-final-cleanup.xml` 为 **1P / 86.92s**。独立目录 `runtime/connectivity-acceptance/11-buyer-browser-final-cleanup/` 保存 59 步、0 error 的日志、receipt、cleanup 及 3 张 PNG。A 同页刷新后的实际地址为 `http://127.0.0.1:11844/results/43aaa10beaf085962ffa07b3fc2f7b4d908e9a5d`，随后 B 认证、本人范围、实际商品/返回/最新条件、未知与撤销清空均通过，外发为 0。

清理实读：`b1b19a57-4549-4c75-9cde-fdcc918330a0` 与 `c3ae221c-9e57-4aa6-8977-8d2ce26db89b` 两页均关闭；`failed_page_ids=[]`、`cleanup_errors=[]`、`server_thread_alive=false`；11844 无 listener，工作树 tab 列表为空。没有覆盖先前 final 的 1P / 86.17s 或其它历史报告。该返工只有 helper/故障测试与本票 evidence，六份产品仍与 `c42e605` 完全相同，等待主控 Standards 增量复审及指定精确协调 tip。

## 交付边界

提交均带 `[skip ci]`；本轮用户已豁免 CI，不查询、触发、等待或把 CI 计为通过。没有合 main、部署、更新受管实例、读取真库/正式凭据、调真实模型/平台或真实群外发。没有把已有工作树删除作为清理步骤。

正式提供方身份与可信交接、发行、续期/退出/撤销，以及生成 URL 的域名、授权范围、有效期仍需具名合同。缺少正式读取器时保持未就绪；本方隔离成功不会关闭正式访问缺项。最终 Spec/Standards 独立结论与串行集成由主控记录。
