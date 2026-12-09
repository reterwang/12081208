# 14 有限交付：离线证据矩阵与未通过门槛

更新日期：2026-12-09。本文是本机Sol对已签收成果的证据盘点与真实验收准备，不是全14验收报告。**07、12、13未完成，T08完整、T10、T12、T18未通过；本次不部署、不开能力、不读真实聊天或货盘、不外发、不补历史。**

## 1. 准确来源与交付边界

| 对象 | 准确事实 |
| --- | --- |
| 历史已合批次 | 01–06／08／09／10经[PR13](https://github.com/reterwang/12081208/pull/13)普通合入，main为`4f3427b1d21c8edf301d045599049ef520e4496a`；顺序父`8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`／`42cc61201fd976ff38213207c097f5fd0cba7c95` |
| 11离线签收来源 | [PR14](https://github.com/reterwang/12081208/pull/14)，head `7d11f74004dcb8a88e191262c755e1d1504c1e01`，唯一父`7eb32145b1e74a417289c927bf598f786331e098`，tree `a3369b7792dd4c9fef91bcbe6d97113a318d26ae`；PR未合main |
| 本文证据基线 | 准确7d；所有源码和测试定位均以该对象解释，不以当前移动分支代替。基线已包含上述历史批次和11，但没有07／12／13实现 |
| 本次14范围 | 独立文档分支；只添证据、阻塞和逐场景前置卡，并更新相关工单状态。生产、测试、适配器和CI的mode/type/blob必须与7d全同，不通过文档状态补造功能 |
| 后续交付 | 本次文档PR叠在已验11分支上，交付head及其CI以PR实时精确对象为准；不是main已包含11，也不自动合并未来成果 |

7d与其源7eb只有四项签收Markdown差量，其余341路径相同。laptop32自身已按完整SHA仅对象fetch核7d／PR合成对象及登记可取性，固定工具链、依赖、原树与引用不变通过。该执行会话能读CI状态，但日志及attempt ZIP为403；完整八片日志由Sol自己的获准身份独立读取，不声称目标也核完日志，不复制凭据。

## 2. 已核完整CI，不重复代算

两套均attempt 1、completed/success。实际完整四根为`tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data`；Ubuntu／Windows各用`-k workbench`及`-k "not workbench"`互补分片，未删根或缩覆盖。

| 事件／实际检出对象 | 分片 | passed／failed／skipped／cancelled | 完整日志对应job |
| --- | --- | --- | --- |
| push／7d11f74004dcb8a88e191262c755e1d1504c1e01 | Ubuntu workbench | 1039／0／0／0 | [148195062784](https://github.com/reterwang/12081208/actions/runs/48272899857/job/148195062784) |
| push／7d11f74004dcb8a88e191262c755e1d1504c1e01 | Ubuntu core | 1466／0／1／0 | [148195062413](https://github.com/reterwang/12081208/actions/runs/48272899857/job/148195062413) |
| push／7d11f74004dcb8a88e191262c755e1d1504c1e01 | Windows workbench | 1039／0／0／0 | [148195062661](https://github.com/reterwang/12081208/actions/runs/48272899857/job/148195062661) |
| push／7d11f74004dcb8a88e191262c755e1d1504c1e01 | Windows core | 1466／0／1／0 | [148195062759](https://github.com/reterwang/12081208/actions/runs/48272899857/job/148195062759) |
| pull_request／37f16b2ac06f2472f5a825b6c4fafbd41bc5764e | Ubuntu workbench | 1039／0／0／0 | [148196248097](https://github.com/reterwang/12081208/actions/runs/48273246621/job/148196248097) |
| pull_request／37f16b2ac06f2472f5a825b6c4fafbd41bc5764e | Ubuntu core | 1466／0／1／0 | [148196247510](https://github.com/reterwang/12081208/actions/runs/48273246621/job/148196247510) |
| pull_request／37f16b2ac06f2472f5a825b6c4fafbd41bc5764e | Windows workbench | 1039／0／0／0 | [148196247986](https://github.com/reterwang/12081208/actions/runs/48273246621/job/148196247986) |
| pull_request／37f16b2ac06f2472f5a825b6c4fafbd41bc5764e | Windows core | 1466／0／1／0 | [148196247965](https://github.com/reterwang/12081208/actions/runs/48273246621/job/148196247965) |

PR实际检出37f，顺序父为准确main4f／head7d，tree同7d，不冒称直接检出head。每个core的一项skip按准确[源码](../../tests/test_autoloop_bridge.py)第233行及Node已安装、`AUTOLOOP_TEST_REPO`未设置的环境归因真实队列条件；`-q`只给汇总，不是逐条skip理由，也不算已执行。相同用例的源CI、push、PR和定向复测不累计为新增覆盖。

11返工源7eb的Worker最终四组为625／493／454／24 passed；Sol在准确7eb独立实跑8项TEMP撤销／中断／同文探针、98项完整Excel文件及454项完整协议组，均0 failed／skipped／cancelled。Sol未在7eb重跑前两组及完整API组，不能把源ab313的旧全量代入。上述准确7d八片完整CI另列，不由本次文档盘点再冒称本地P-ALL重跑。历史main的独立push run为[48228056545](https://github.com/reterwang/12081208/actions/runs/48228056545)，不代替7d或本文交付head。

## 3. T01–T18证据与剩余范围

“已有离线证据”仅指已签收场景的合成、禁网和临时库路径及准确CI，不指真实实例。下列测试定位用于核对覆盖形状；单有函数存在不算执行结果，执行证据按第2节和原工单记录解释。

| 验收项 | 已签收范围的主要定位 | 本次14结论／未完成范围 |
| --- | --- | --- |
| T01 场景隔离 | [配置解析](../../middle_platform/wecom_reply_configuration.py)、[S03／S04纵向](../workbench-main-switch/test_reply_configuration_flow.py) | S01–S04／S06–S09有离线证据；S05未实现，不能记全场景通过 |
| T02 全局与单群 | [配置API](../../tests/test_workbench_reply_configuration.py)、[真实消费者逐项继承](../workbench-main-switch/test_reply_configuration_flow.py) | 已签收场景有逐项来源／版本及群隔离；不扩大群权限，不用通用第二群测试代替S09专属第二群纵向 |
| T03 恢复继承 | [备用值／双版本](../../tests/test_workbench_reply_configuration.py)、[UI草稿](../../tests/test_workbench_reply_configuration_ui.py) | 已有离线证据；恢复继承保留原备用值，不表示业务启用 |
| T04 四种组合 | [S03／S04／S06实际Local](../workbench-main-switch/test_reply_configuration_flow.py)、[Excel实际S07／S09](../local-excel-mock-data/test_excel_connection.py)、[S08实际Local](../workbench-main-switch/test_local_reply_backend.py) | 已签收场景有组合证据；S07卖家引用／买家艾特分别核验，S05与人工续办不在其中 |
| T05 模板与变量 | [同解析器与变量](../../tests/test_wecom_reply_configuration.py)、[原生变量账本](../../tests/test_configured_patrol_outbound.py) | 固定文字、系统字段及文字变量已有证据；系统值不能用ID／示例名补足，S05及全场景交叉组合仍不全验 |
| T06 缺值整组不发 | [Local缺值及关闭段](../workbench-main-switch/test_reply_configuration_flow.py)、[原生缺值](../../tests/test_configured_patrol_outbound.py) | 已签收范围有整组零命令／后台仍留痕证据；不能把关闭段当失败 |
| T07 热生效与历史 | [冻结／启用后不补旧消息](../workbench-main-switch/test_reply_configuration_flow.py)、[Excel冻结](../local-excel-mock-data/test_excel_connection.py) | 保存只作用于后续合法新触发；旧计划、unknown和原期限保留，不重放历史 |
| T08 分类边界 | [S06与正常交流门禁](../../tests/test_group_posting_compliance.py)、[Local巡检](../workbench-main-switch/test_local_patrol.py) | S06／正常交流有离线证据；S05缺可信认领语境及确无引用事实，**完整T08未通过** |
| T09 同帖多违规 | [原生同帖合并](../../tests/test_configured_patrol_outbound.py)、[实际SCRM与计数](../workbench-main-switch/test_reply_configuration_flow.py)、[UI计数](../../tests/test_workbench_posting_counts_ui.py) | S03＋S04两证据、一原帖一次计数、每段合并正文及缺值整组不发已有离线证据；不新造配额／队列 |
| T10 到货／跟进裁决 | [12工单](issues/12-arrival-followup-deduplication.md) | **未通过**；无可信共同mutation及S07触发lineage，也没有当前严格资格下合法同次双合格样本。两路同时启用不准安排验收 |
| T11 引用不明阻后段 | [原生分段](../../tests/test_configured_patrol_outbound.py)、[SCRM归属／竞争](../../tests/test_scrm_quote_echo_sequence.py) | 已签收场景有unknown／中断／重启不续发证据；echo不证明收件可见 |
| T12 人工仅补艾特 | [13工单](issues/13-manual-mention-continuation.md) | **未通过／未实施**；预检缺可信纯读当前成员／批准／角色接缝，不能借S09守卫或旧partial解锁 |
| T13 业务资格 | [S07](../../tests/test_workbench_wecom_group_arrival_push.py)、[S08](../../tests/test_workbench_wecom_new_seller.py)、[S09](../../tests/test_workbench_wecom_purchase_followup.py) | 已签收场景有撤销／暂停／时窗／额度证据；实际生产reader和真实业务事实未由离线测试补齐 |
| T14 旧数据兼容 | [配置兼容](../../tests/test_workbench_reply_configuration.py)、[步骤／回传](../../tests/test_scrm_quote_echo_sequence.py) | 已有离线保护；M01／M02和既有unknown保持原状态，未读取真实历史来重新确认 |
| T15 权限与冲突 | [真实runtime角色／CSRF／伪造](../../tests/test_workbench_reply_configuration.py)、[Remote／Bridge](../../tests/test_workbench_bridge.py) | 配置权限与业务身份分开；文案账号不因本卡获得业务原文／续办权限，新增13业务权限尚无实现 |
| T16 首查回归 | [首查正文](../../tests/test_workbench_connectivity_reply_text.py)、[实际Excel](../local-excel-mock-data/test_excel_connection.py) | matched／empty／unknown及固定模拟来源声明保留；无动态Excel降价合同，首查文案改版仍暂缓 |
| T17 前端一致性 | [配置UI](../../tests/test_workbench_reply_configuration_ui.py)、[冻结读回](../workbench-main-switch/test_reply_configuration_flow.py)、[巡检计数UI](../../tests/test_workbench_posting_counts_ui.py) | Node UI合成读回已有证据；本轮未启动浏览器或运行中工作台，不称真人页面验收通过 |
| T18 真实群闭环 | [逐场景前置卡](14-live-acceptance-cards.md) | **未执行／未通过**；无部署／开能力／真人输入／独立收件人证据，本文件不授予执行权限 |

### 3.1 实际消费者的可复核测试入口

| 场景／路径 | 准确7d中的测试函数与行号 | 证据上限 |
| --- | --- | --- |
| S01／S02 native与CSV | `tests/test_workbench_wecom_group_replies.py:196`的`test_first_lookup_uses_independent_segments_and_stable_buyer`；`tests/test_wecom_purchase_quote_mention.py:23`的`test_csv_first_lookup_uses_shared_configuration_through_scrm` | 各自四组合、原买家目标及声明；不互相代证 |
| S01／S02 群货源／Local／Excel | `tests/test_wecom_test_purchase_quote.py:377`的`test_verified_group_supply_first_check_consumes_shared_configuration`；`test_local_reply_backend.py:556`的`test_fresh_sample_runner_consumes_shared_segments`；`test_excel_connection.py:513`的`test_excel_first_check_uses_shared_configuration_and_native_receipt` | 实际消费者分别有纵向测试，不把只有配置预览算接线完成 |
| S03／S04／同帖合并 | `tests/test_configured_patrol_outbound.py:171`的`test_patrol_combines_confirmed_violations_once_from_frozen_plans`；`test_reply_configuration_flow.py:533`的`test_local_api_to_real_scrm_and_persistent_merged_readback` | native及实际Local→SCRM临时SQLite→state／详情／Node UI，双证据一次计数 |
| S06 | `test_reply_configuration_flow.py:591`的`test_local_s06_configuration_uses_real_scrm_and_persistent_readback` | 四组合、变量、unknown及实际持久读回；不涵盖S05语境 |
| S07 | `test_excel_connection.py:309`的`test_actual_excel_arrival_freezes_and_executes_both_source_roles`；`tests/test_workbench_wecom_group_arrival_push.py:46`的`test_arrival_segments_require_both_current_roster_identities` | 实际Excel四组合、卖家quote／买家mention与缺名整组不发；reader为合成来源 |
| S08 | `test_local_reply_backend.py:386`的`test_fresh_runner_exposure_with_real_seller_recognizer_and_scrm`；`tests/test_workbench_wecom_new_seller.py:321`的`test_last_submit_gate_refuses_changed_state` | 真实runner／recognizer／SCRM工厂，底层模型／网络和历史事实为禁网合成注入；最终否决不保留旧qualified |
| S09 | `test_excel_connection.py:160`的`test_actual_excel_followup_reuses_scrm_factory_and_live_step_guard`，含`repeat_quote`参数；`tests/test_workbench_wecom_purchase_followup.py:60`的`test_native_original_target_price_drop_and_shared_quota` | 实际Excel guard四组合、库存1→2→3同文两ID／两额度及人工出站阻断第三；native另核可信降价 |

短文件名分别位于上表已链接的两个scratch根。上述分布式场景证据不等于已建立“8个注册场景×全部变量×四组合×角色”的完整笛卡尔积测试；S03＋S04代表性合并与各自四组合也不表示全部16种交叉组合均有持久用例。`test_scrm_quote_echo_sequence.py:102`的S09连续同文归属测试将step_guard设为允许，只支持协议归属合同，不能替代实际Excel业务guard纵向。第二群共同接入／角色／白名单回归不能冒称另一授权群的S09专属成功纵向。14仍须按实际未覆盖项补齐独立组合验收，不能仅凭当前CI全绿签收全部需求。

## 4. 三个强阻塞和所需最小事实

| 工单 | 当前状态与已发生工作 | 恢复门槛；不得采用的替代 |
| --- | --- | --- |
| 07／S05 | blocked-before-start；未实施 | 可信认领语境和可核实的确无引用方法，贯穿真实入站。当前裸`1／１／一`的unavailable不是none；最近商品、昵称或模型结论不补事实 |
| 12／T10 | blocked-before-start；未派实施Task、无源码 | 源可解析的issuer／stock_ref／mutation_ref、不可复用前驱及S07触发lineage，并有合法双合格业务样本。原帖ID、本地token、当前数值、时间／hash／publication版本不能拼成共同变化身份 |
| 13／T12 | blocked-before-implementation；实际laptop32预检后停止，Task `task_68ca1a5c5b56`／Dispatch `ctx_85b06b95d7df`，无源码／测试／提交或交付SHA | 已接线的可信纯读当前成员、批准和角色事实，含membership／binding／identity代次、离群／重入／缺席或丢事件失效。不能用旧确认／缓存／TTL／S09许可或query_only代替；不造空框架 |

13静态确证来源：Local `local_reply_backend.py:255`固定force_refresh；`wecom_members.py:330`有11035／11040及缓存变化，`sample_inventory.py:104`有黏性撤销；`posting_roster.py:110`可能迁移写、`wecom_group_whitelist.py:162`可能协调写。SCRM `wecom_customer_service_demo.py:12116`的group_members更新为分页upsert／逐页commit，没有完整快照或缺席失效合同；通用membership.changed仍resolve。当前缺的是事实接缝，不是把SQLite设置query_only就能修好的权限开关。仅静态研究，未把潜在同步回入锁风险写成已复现死锁。

同样的事实／回调前提须进入S09未来真实启用检查：11的严格守卫和合成装配离线通过，并不证明真实Local默认刷新链已经满足纯读、无回入及持续失效要求。原生历史／首单reader仍默认缺失；新增Local／SCRM能力仍默认关闭。Excel的动态降价和同批多帖生产隔离边界保持原局限。

## 5. 本次完成与停止点

- 本次可交付的是准确对象／CI／覆盖形状／缺口对照及[逐场景前置卡](14-live-acceptance-cards.md)；不勾选14全部验收项，不新增功能、事实源或模拟“已通过”记录。
- 文档交付以独立PR的准确head和CI分别核对；原控制树、原已提交成果、运行库及实例不更新。PR14／文档PR均不自动合main。
- 全14恢复须先独立签收07／12／13的真实方法与实现，在包含所有成果、远端可取的准确head重跑必要完整CI及新增组合验收；T18仍须另外授权和独立收件证据。不得用当前绿灯或安全降级宣称全部通过。
