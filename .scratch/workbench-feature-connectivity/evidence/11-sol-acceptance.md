# 11 Sol独立验收：买家本人认证与实际生成链接

日期：2026-12-05，Asia/Shanghai。固定产品双轴审查、独立专项、最终同产品实际Orca浏览器、helper异常清理复审及串行集成接缝均通过。开发分支push精确读回后完整代码锁释放；正式提供方身份/可信交接及链接合同继续外缺，不计正式整票关闭。CI依用户决定豁免，未查询、触发、重跑或等待，不计通过。

## 固定对象与范围

- 原Run `run_9a35a14b3d78`、唯一总PR #10；本机原owner `/root/review_04_final`，独立树/分支 `connectivity-local-11`，无新远程Task/Dispatch。
- 开工 `23648a52b1066867379654d548914158224b5921`；首轮产品/永久测试 `bc11f1e0062f2188c4e721328b1526708cf2f2ac`；刷新转发P2返修产品 `c42e6050c0673eb36b836e8e954a7de580a5af5b`，parent为bc11，仅goods.js一行及两项UI永久配对。
- 第一版完整说明 `7627e2e5d7b728b1f2bca13adfe0fa503a21bf26`；异常清理返修helper `c4b418f635d8d2639af32de37897ad18984caa0a`；最终说明 `1e72741f65f180e7fcf231ee815ca91127916244`，parent为c4，仅作者证据变化。全部后续产品与c42逐文件零差异。
- 交付merge `b5b62eaa2f00ffd3400440a65625e273ab416d66`，双parents依次为1e和指定协调 `5fb5435fb182d16216a5d3e761fb28aa856d1a52`。主控核对完整11文件范围、固定票内容与1e相同、其它内容与5fb相同、干净票树及正式远端原分支精确读回；没有追latest。
- 完整11文件为6产品、2新增专项、1具名旧测试、`docs/buyer-access.md`及本票作者证据。未改goods.html、server、remote、contracts、存储、14产品或19文件；旧connected API修改限三个具名买家合同断言。

## 方法与必要边界

标准工作台工厂显式 `buyer_credential_reader=None`，仅connected无显式Authorization时消费外部当前请求中已验证的opaque credential，随后仍经既有Bearer/backend认证。没有凭据发行、登录/会话DB、TTL、任意插件或运营身份转换。reader缺失/异常、无上下文、坏/撤销凭据分别返回有限不可用/必需/失败状态，不泄露凭据或异常。

显式Authorization存在即优先，空、畸形或认证失败不fallback。bridge与service两次认证须同一主体，任何库存查询/链接生成之前检查；直接API仍独立认证，缺Bearer原401、伪造Bearer原403保留。

工作台按钮消费已持久result.link，商品消费backend.product_link，外部HTTPS的origin/路径/参数/片段不重建成本地地址；HTTP仅明确合成受控loopback例外。07严格查询回执用于实际主体、来源、范围、覆盖及matched/empty/unknown，失败清旧商品/身份。B合法转发按B当前全部授权及原条件重查，保留群优先/小计、其它授权群及真实最新入口。

仅显式simulation及原部署sandbox保留演练身份路径。full禁止sandbox，库存source.domain=synthetic不授身份选择。无原明确selected时，connected只展示本人，不反写URL/request；显式selected冲突仍拒绝。

## 独立发现与复审

独立Spec在bc11主控70项及首轮浏览器通过后证实P2：A正常刷新把authenticatedViewer写成viewer_id=A，复制该普通地址给B被误作主动A选择，合法转发失败。c42仅将身份参数来源改回initialViewer，保留显式冲突拒绝及演练路径。永久配对、主控36项及最终实际浏览器覆盖真实刷新复制地址；原发现与首轮工件保留。

Spec报告 `runtime/11-spec-review.md` 原P2及c42增量已闭环，新增缺失/越界/错误均0；曾怀疑的sandbox旁路已核配置排除，不冒称finding。独立Standards报告 `runtime/11-standards-review.md` 原9文件硬违规0，URL校验重复为低优先级非阻断smell，不扩围重构。

Standards另对新增helper/说明发现一项清理边界：服务在try前启动，环境/目录异常绕过释放；第一页close失败跳过剩余页。只在测试helper修正：预检先于资源、资源取得受finally保护、未启动线程仍关socket、逐页及服务清理继续、最终BaseExceptionGroup保留原流程和清理错误。原红4F、作者绿4P及主控固定archive4P保留；静态增量复审及最终证据关联均通过，当前硬问题0、产品新增问题0。

## 实际验证与浏览器

主控工件根 `runtime/connectivity-acceptance/`。不同版本及重叠范围不相加冒称最终全仓矩阵；作者其它红绿、37P1F的原401误预期与具名修正保留在作者证据。

| 对象与范围 | 实际结果 | 工件 |
| --- | --- | --- |
| 主控bc11固定archive，后端及UI两专项 | 70 passed，0失败/错误/跳过，90.97秒（XML） | `11-bc11f1e-sol.xml` |
| 主控c42固定archive，完整UI及旧条件/B转发/双认证/撤销配对 | 36 passed，0失败/错误/跳过，19.04秒（XML） | `11-c42e605-forwarding-sol.xml` |
| 作者helper确定性异常清理红→绿 | 4 failed / 1.70秒 → 4 passed / 1.13秒 | `11-red-browser-cleanup-faults.xml`、`11-green-browser-cleanup-faults.xml` |
| 主控c4固定archive，同四项异常清理 | 4 passed，0失败/错误/跳过，pytest 1.25秒 | `11-c4b418f-cleanup-sol.xml` |
| 作者c42产品/c4最终helper实际浏览器 | 1 passed，0失败/错误/跳过，86.920秒（XML） | `11-buyer-browser-final-cleanup.xml` |
| 作者交付合5fb后的本人HTTP、转发、刷新与显式冲突 | 4 passed，5.80秒 | `11-coordinator-merge-seams.xml` |
| 主控串行集成0db后，本人HTTP/转发、两刷新配对、14empty及10timeout | 6 passed，0失败/错误/跳过，10.41秒 | `11-integrated-sol.xml` |

首轮实际浏览器87.727秒使用canonical链接给B；P2中间86.21秒尚未同页主动点击刷新。最终产品第一次86.173秒已覆盖真实刷新复制，清理返修后的新86.920秒另用独立final-cleanup目录重验，不覆盖前报告。主控实际读XML、59步0error日志、receipt/cleanup并目视三张新截图：A本人及07范围/来源、B本人其它授权群/旧条件/真实最新入口、撤销后身份及商品清空。

最终浏览器通过持久SCRM→标准full生成结果→工作台真实按钮→独立合成provider HTTP账号密码表单/302→普通goods页；未塞cookie/header/token。A同页点击刷新后的实际地址 `http://127.0.0.1:11844/results/43aaa10beaf085962ffa07b3fc2f7b4d908e9a5d` 无viewer，再交provider认证B按B权限读取。两自建页均关闭，failed_page_ids与cleanup_errors为空，线程false、11844无监听、outbound=0；密码stdin、随机回环/临时库，不focus。

主控固定helper archive首次PowerShell输出参数被Git拒绝，尚未执行pytest；改为明确单参数后同固定SHA四项通过，没有产品失败或被覆盖报告。app.js/goods.js Node语法、完整diff检查均通过。

## 集成与边界

主控串行集成为 `0db99316ac671a60be21bb180d5b523b6155fa22`，无冲突。11全部产品/测试/说明与1e相同，相对集成前013只新增本票11文件，14/10/17及主控PR文档保留；六项接缝、Node及diff通过，普通push后正式远端精确读回同SHA。11完整代码锁释放，当前15/24票代码已验收集成，完整整票关闭仍7/24。

完整部署/使用说明已在docs/buyer-access.md交付。公共docs/integrations.md当前由19持完整锁，索引由Sol指令随19唯一文档写入及串行集成补齐，不并行争写；已向原owner指定精确链接，不涉及11产品尾工。

正式provider发行/可信交接、续期/退出/撤销、真实链接域名/范围/有效期及07证据仍须具名材料；合成读取器不证明正式买家访问就绪。未合main、部署、更新受管实例、启真实规则、读正式凭据/真库、调用真实模型/平台/飞书或群外发，25继续未授权。
