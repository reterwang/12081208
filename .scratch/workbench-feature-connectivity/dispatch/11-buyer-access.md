# 11 买家本人认证与受限页面：完整接力准备合同

主控已授本票完整锁。沿用Run `run_9a35a14b3d78`、唯一集成分支与总PR #10，复用原10 owner `/root/review_04_final`。固定开工 `23648a52b1066867379654d548914158224b5921` 已独立验收集成并push精确读回，主控创建并核对干净独立票树 `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-11`、分支 `codex/connectivity-local-11`。07及10所需代码已验收，正式提供方认证/链接合同继续外缺；与14完整产品/测试/说明无交锁，11与13共享bridge须串行。开工再次核HEAD/干净状态，不追latest或借原Desktop脏树。读取根AGENTS、GLOSSARY、tracker、父spec、issues/11、07及10最终验收、CI决定及主控忽略 `runtime/11-local-preparation.md`、`runtime/11-auth-decision-preflight.md`。无新远程Task/Dispatch。

## 已确定的最小认证方法

现有买家Bearer认证与remote/bridge/backend链保留。仓内未找到买家凭据发行、浏览器交接、续期/退出的既有实现；运营remember cookie、operator桥接session和SCRM设备租约是不同主体，不能借用。普通goods.js已有同源请求，可携带外部既有认证上下文，但另一个无关域登录不自动成为本域认证。

仅在工作台标准 `create_app` 增加显式依赖注入的具名 `buyer_credential_reader`（默认None），不创建发行、登录、凭据数据库、会话或通用插件加载器。它是部署提供的可信边界：从当前浏览器同源请求中验证外部已有认证上下文，取得外部已发行的opaque credential，交给现有Bearer链并再次由backend核本人；不在页面/JSON返回credential。生产provider实现/信任材料缺失时默认拒绝，准确显示“买家认证接入未就绪”，不能凭函数非空宣称真实身份就绪。

显式Authorization优先且语法必须合法，畸形或被拒绝的Bearer不回退到交接reader。仅无显式Bearer时允许reader验证其自己的外部上下文；返回缺省、错误、坏类型或无效credential均拒绝。不能从viewer_id、URL/body、任意未核header、运营cookie或自填商户产生凭据；外部实现必须独立于运营身份。客户端始终通过普通goods页请求，不要求用户从开发工具添加header。reader只在本次请求使用凭据，不写日志、audit、URL、静态资源或local/sessionStorage；不自行定义TTL、过期或撤销规则，消费提供方真实合同。

合成主成功必须使用独立、明确标记的外部认证fixture，经正常浏览器认证/交接取得其可验证上下文，再打开正常业务生成的链接。不能直接塞cookie、浏览器全局Authorization、手工HTTP header或管理员登录掩盖页面断点。fixture的上下文证明、撤销/失效由该合成来源真实实施，不冒称正式提供方已经支持。

## 链接、身份和查询

正常工作台按钮使用业务实际保存的已核实生成URL，不能只凭result_id把提供方URL重建成本地路径。普通goods页的结果/商品/返回/最新条件链接保持已核实的origin及路径合同，不能把任意外部同形URL悄悄本地化。仅明确合成环境可使用其受控回环fixture地址；正式HTTPS/允许范围按提供方实际证据，不猜域名/TTL/结束即撤销。

同一次访问的页面确认主体和实际查询主体须一致。若bridge先认证、service.results再次认证，应检查两者一致或安全复用已核实主体，同时保留直接service/API入口自身认证；不能简单删掉直接入口保护。保留有权B打开A转发结果时按B本人权限重查、原结果原条件不变、all_authorized与preferred群优先。不得一律要求viewer等于原买家或一律按原群过滤。

2026-12-05独立Spec返工：bc11固定候选首次本人A访问后，正常刷新会把展示用authenticatedViewer自动写为URL及请求的viewer_id=A，B打开该正常复制地址被误作显式A冲突。普通刷新后复制浏览器地址同样属于上述转发合同，不能仅保证持久canonical链接。仅修原正常goods页：无原明确selected时，connected认证展示主体不得反写成URL或请求的身份条件；实际查询仍由后端认证，不放松主动显式selected冲突拒绝。保留显式mode=simulation及既有部署sandbox的演练路径；07库存source.domain=synthetic不能开启身份选择。补A首次→刷新→复制实际地址给B按B权限/旧条件重查及显式冲突反例，新产品另冻SHA独立增量复审；原70项与实际浏览器1项通过不抹去，也不冒称修后全矩阵。

消费07同一query_receipt/权限/来源/覆盖合同。只有可信完整empty显示确无匹配，缺权限/列表/覆盖、身份变化及查询失败明确拒绝/unknown，清除先前商品。正常页展示实际核实身份、来源/条件/范围及源观测缺项；凭据不出现在DOM、错误或证据。认证失败没有simulation/公开回退。

## 完整产品锁预准

```text
middle_platform/workbench.py
middle_platform/workbench_api.py
middle_platform/workbench_bridge.py
middle_platform/business.py
middle_platform/web/workbench/goods.js
middle_platform/web/workbench/app.js
```

`goods.html`仅在现有节点无法表达认证状态的具体必要性下窄扩，不新建自填身份登录表单。remote现有Bearer转发、server直接API、contracts默认只读；具体字段/同次身份检查确需扩锁先交主控。已有standard full工厂不新增任意provider导入。

新增测试 `tests/test_workbench_connectivity_buyer_access.py`、`tests/test_workbench_buyer_access_ui.py`；必要精确相邻修改限 `tests/test_workbench_bridge.py`、`tests/test_workbench_connected_api.py`、`tests/test_workbench_remote.py`、`tests/test_trade_group_priority.py` 和 `tests/test_trade_business.py` 的买家范围。其它测试先只读选回归，不批量改夹具。说明仅具名 `docs/buyer-access.md`（本人认证交接、实际生成链接及按查看者重查的部署/使用边界）和本票 `evidence/11-buyer-access.md`；不写其它并行票的docs/integrations.md，由主控串行集成时补该文档的索引链接。

## 公开验证与交付

逐条红绿：合成持久SCRM→标准full生成实际结果/商品链接→正常工作台按钮→独立外部合成认证/交接→普通goods页→按本人凭据重查→商品/返回/刷新/最新条件链接。配有权转发与旧条件/跨授权群阳性；仅管理员/自填viewer拒绝、畸形显式Bearer不回退、provider错误、撤销/失效、选定身份冲突、两次认证不同人、无权商品、源冲突/不全和查询失败清旧内容。

先专项与必要已有buyer/业务接缝，不机械重跑全仓。同最终源码实际Orca浏览器使用独立 `ORCA_CONNECTIVITY_BUYER_BROWSER=1` 和核实 `ORCA_BROWSER_WORKTREE`，真实页面完成外部fixture交接及实际生成链接访问；密码stdin、随机回环/临时库，finally关自建页与服务，不focus、不碰受管端口。合成HTTP例外仅fixture，不降低正式生成URL合同。

只票分支commit/push，交完整基线/产品/交付SHA、精确远端读回、实际范围、永久红绿、浏览器及真实测试分列。CI豁免不查/触发/重跑/等待，提交带 `[skip ci]`。不合main、不部署、不读正式凭据/库、不调真实provider/模型/平台或群。正式外部上下文发行/信任、续期/退出/撤销、真实链接范围/有效期仍待具名合同，不能据薄交接边界或fixture关闭正式访问验收。主控独立验收、串行集成、必要接缝/push读回后解锁。
