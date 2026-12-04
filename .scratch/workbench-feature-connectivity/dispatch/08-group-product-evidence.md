# 08 本群原帖、证据复核和认领语义：完整本机接力合同

本文件为主控正式本机接力派单。沿用 Run `run_9a35a14b3d78`、唯一集成分支和总 PR #10，不伪造新的Orca Task/Dispatch。07的本方查询/短链代码已独立验收、串行集成并push精确读回；本票基线固定为 `9cebdd67d680f449c099e0dccd130fbbdae9e206`。正式平台合同不足继续保留外部阻塞，不把下游隔离开发或替身成功计为正式接通。

执行者 `/root/review_04_final`，独立树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-08`，分支 `codex/connectivity-local-08`。开工前再次核对 HEAD 等于上述SHA且干净。本文件全部10产品及明确测试/说明文件的完整排他锁现已授予；除主控协调文件外，其它票不得写入这些文件。主控最终独立验收、集成接缝和push读回前不释放。

## 必读和方法

读取根AGENTS、GLOSSARY、tracker、docs/integrations.md、父spec、issues/08、CI决定、07已验收证据、05已集成原帖证据及本票公开反例 `evidence/08-claim-semantics-probe.md`。只读准备在主控树 `runtime/08-local-preparation.md`，不把准备的旧行号/SHA当当前源码。

复用现有TradeStore、原帖、规则读源和connected链路，不新增库存、订单、权限系统或调度器。标准 `create_app(settings, trade_adapters=...)` 已有显式注入，不以预构造service或构造后赋值替代正常装配。

## 完整写锁

```text
middle_platform/group_product_evidence.py
middle_platform/group_product_posts.py
middle_platform/business.py
middle_platform/server.py
middle_platform/config.py
middle_platform/workbench_bridge.py
middle_platform/workbench_remote.py
middle_platform/workbench_api.py
middle_platform/wecom_new_seller.py
middle_platform/web/workbench/app.js
```

`wecom_new_seller.py`仅为认领投影改变后的安全兼容，不能提前做19的窗口/模板/执行改造。允许新增 `tests/test_workbench_connectivity_group_product_evidence.py`、`tests/test_workbench_group_product_evidence_ui.py`；必要精确相邻修改限 `test_workbench_group_product_evidence.py`、`test_workbench_group_product_posts.py`、`test_workbench_wecom_new_seller.py`、`test_middle_platform_api.py`、`test_wecom_whitelist_enforcement.py`、`test_workbench_connectivity_runtime.py`。说明仅 `docs/integrations.md` 与本票 `evidence/08-group-product-evidence.md`。其他具体兼容失败先交主控决定最小扩锁，不批量改断言。

主控后续批准 `tests/test_workbench_wecom_group_rules.py` 仅一个具体送前晚到claim用例的精确兼容：公共recheck现应持久claimed/transaction_claimed且仍零发送，不能再要求零03投影。连同既有锁内unknown claim覆盖、stale_observation及新卖家缺口优先原因共五处旧断言可精确更新；保留零quota/零发送和后续完整阳性，不修改fixture填覆盖或扩大其它规则重构。读源TypeError/KeyError也须经公开红绿落安全unknown，不能500保旧recommendable。

新卖家原 `test_ineligible_target_does_not_consume_quota` 含quote_status缺失的独立1时，后续同卖家新帖仍受历史认领缺口阻断；主控批准完整保留这个危险输入并断言后续仍unknown/零外发，另增明确可信quote_status=none的配对场景证明不可推荐首帖不耗quota、下一合法帖可submitted。不得改原反例输入凑阳性。

## 必须贯通的行为

1. 正常群货盘提供明确的单原帖受控复核，贯通workbench API、remote、bridge和service，沿用当前操作者权限、CSRF、版本冲突及完整四维路由/白名单。GET、展开、刷新页面只读；复核不启用规则、不外发、不写平台、不创造原帖。撤群/换代及身份不明不得用旧可推荐状态冒充当前结果。
2. 保留原文、原短链、原生event/message、稳定卖家和商品关联。逐次复核分别显示我方读取时间、源观测时间和源覆盖依据，失败/缺覆盖/错关联应回读unknown及安全原因；历史claim/shipment等正证据继续保留。不能发明TTL、用查询时间代源观测或用库存complete代订单/认领历史覆盖。
3. 修复主控已复现的认领当成交：准确引用独立 `1/１/一`只产生交易认领，显示“已认领”及来源，不能标为“首台成交已核实”或平台发货。使用最小投影区分认领和严格关联的shipment；如保留既有`first_sale`字段，单claim不得继续以无区别的`confirmed`表达成交。认领始终排除推荐并抑制新卖家提醒；未知seller提取不得覆盖已有认领/发货的排除事实。保留乱序/重投/重启和同短链不同原帖隔离。
4. 对正常群规则的送前复核，已接受且尚待批次处理的有效认领不能被遗漏。无法证明当前覆盖时unknown，不用直接调用私有observe或改库来造成功。订单/发货/退款的历史正证据不因读源失败或后续空列表消失；确无订单的完整覆盖与缺省orders必须成对测试。
5. 通过现有受控复核承担08变化读取入口；合法catalog事件继续保留旧普通需求/待核publication刷新语义，不以单帖reader替代该业务。08不接membership读取及09的实际成员同步。

## 开工前已明确的最小接缝

主控已审阅`runtime/08-contract-preflight.md`。正常connected入口使用具名`recheck_group_product_post(identifier, payload, operator)`，工作台与bridge各在既有前缀下增加`POST group-product-posts/<identifier>/recheck`；客户端只提交`expected_revision`，完整路由、卖家、商品与操作者取服务端已收录原帖和认证会话。simulation不显示可执行按钮，明确说明该受控接入在connected模式提供，不为此扩大runtime产品锁。

现有原帖`_version`不随证据读取变化，不能单独承担复核并发保护。返回由服务端现有原帖版本、证据读取/认领投影版本及当前白名单epoch组成的不透明`recheck_revision`；初次未读也有可比较版本。在现有运行锁/事务边界中校验，过期返回409且零读源。读源返回后再次核对原帖关联与当前路由/epoch；途中撤权或换代不能把旧结果持久为当前可推荐。复用已有记录，不建立新的版本服务。

公共`GroupProductPosts.recheck()`承接两个已经确认的遗漏，正常规则和显式按钮共用：按该原帖完整四维路由及当前epoch检查已持久接受、尚待批次处理的原生引用认领；可信reader的完整声明不能抹去本地最新认领或未知缺口。seller待核不再提前返回而漏读严格关联的负向事实；认领/发货仍可排除，一帖多件或提取待核保持`product_id=None`且永不因复核提升推荐资格。现有`test_claim_gaps()`的无参单群坐标不能直接套用于managed多群。复核不run批次、不写平台、不外发。

必要旧测试可精确修正两类预期：仅claim的成交断言改为认领并保留排除/抑制；seller待核的reader调用0改为允许受控负向读取且保持待核或排除。其余原文、多件、blocked/resume、无publication和零执行阳性全部保留。旧sandbox/ingress等未授修改的文件继续只读，新增兼容阳性写本票新测试；确需扩锁先交主控具体失败。

## Sol已决定的最小事件来源授权

保留 `/api/events` 现有载荷和事件去重，不信客户端 `source`、`synthetic`或任何自报权限。普通 `api_key_file` 仅授权 `wechat.message` 与既有SCRM handoff probe。新增两种独立可选的catalog和membership机器凭据文件/部署配置，各自默认未配拒绝；必须与彼此及既有服务/操作员等凭据区分，错误类型、消息凭据或页面会话不能发布相应变化。08只做共享入口的静态授权接线，保留既有合法membership域内行为，09仍负责该来源时效、真实状态核验及执行/核对整票。不要修改内部已受控的 `TradeService.ingest` 域内事件契约，合法catalog/member在新具名可信凭据下仍可处理。

只有服务端已明确配置 `settings.sandbox_enabled` 的既有隔离sandbox可保留其旧同key合成事件能力，以兼容 `SandboxSourceEndpoint`回投catalog；不能由event中的synthetic字段、任意scope或full模式来开启例外。现有探针不落业务批次、不触发发送的语义不变。事件凭据和普通页面会话各守边界，不提供网页密钥编辑或新增成员权限后台。

这是机器入口按事件类型的最小授权校验，不是新权限体系。必须用公开HTTP永久验证普通消息成功、正确catalog和旧合法member行为成功、缺/错类型key及消息key伪造catalog/member拒绝、同event重复无副作用、sandbox既有合法回投不坏。旧HTTP测试若曾把普通消息key当全事件授权，保留其domain业务阳性并改为明确可信的对应凭据；尤其01的标准full回归保留合法member执行和重复去重阳性，不能删除、改成拒绝或跳过而推迟到09。

## 验收与交付

按已批准公开接缝先红后绿。主成功为合成SCRM回调→持久原文/outbox→标准full→connected正常群货盘复核/结果，配同最终源码实际Orca浏览器；覆盖可推荐、认领、待发货、发货、缺订单历史、无权/超时/错关联、撤群和重启。GET零读源/零执行及认领抑制需永久保留。07的provider/分页/观测合同与正式订单历史依赖分别记录，不拿替身接线关闭正式缺项。

先专项及必要原帖/新卖家/事件授权/规则送前接缝，不重跑无关整仓或已验收12全矩阵。浏览器使用独立 `ORCA_CONNECTIVITY_GROUP_PRODUCT_BROWSER=1`和主控核实的 `ORCA_BROWSER_WORKTREE`，finally关页/随机回环fixture，不focus；不用被SCRM夹具清除的SCRM_*标志。

CI用户豁免，不查询、触发、重跑或等待Actions，commit带 `[skip ci]`。不合main、不部署、不访问正式凭据/库、不调真实模型/平台/通知、不群发或启用真实规则。只在票分支提交推送，交固定基线/最终完整SHA、远端读回、范围、首次失败/修正和实际结果；主控独立验收、串行集成、必要接缝/push读回后释放整票锁。
