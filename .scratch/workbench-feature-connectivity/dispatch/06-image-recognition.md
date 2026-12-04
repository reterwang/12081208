# 06 可信图片进入正常业务：本机完整接力合同

本文件为主控准备，尚未授产品锁、创建票树或指定开工SHA。沿用Run `run_9a35a14b3d78`与唯一总PR #10。04、05的产品接缝独立验收集成后，主控核对新的精确基线和完整文件锁再开工；不从未接受的05候选版提前开发。

## 必读与方法

读取AGENTS、GLOSSARY、tracker、docs/integrations.md、父spec、issues/06-image-recognition.md、CI豁免决定与主控忽略目录`runtime/06-local-preparation.md`。05最终来源校验及seller_intake须按实际开工SHA重核；准备笔记中的旧行号不作当前产品契约。

继续使用SCRM现有原图下载与落盘、原消息及source outbox、中台已有SHA媒体描述符与ScopedImageResolver、标准create_app/full和通用TradeRecognizer。只补获准图片跨组件物化、持久交接和业务证据接缝，不新建媒体HTTP、识图后台或另一套业务识别器。

## 完整产品锁预准

```text
integrations/scrm106/scrm_middle_platform.py
integrations/scrm106/wecom_customer_service_demo.py
middle_platform/recognition.py
middle_platform/purchase.py
middle_platform/seller.py
middle_platform/business.py
middle_platform/runtime_readiness.py
middle_platform/web/workbench/app.js
middle_platform/web/workbench/admin.js
```

新测试允许`tests/test_workbench_connectivity_images.py`与`tests/test_workbench_images_ui.py`；必要相邻可补`tests/test_wecom_workbench_ingress.py`、`tests/test_trade_media.py`及`integrations/scrm106/test_scrm_message_media.py`。说明仅`docs/integrations.md`、`integrations/scrm106/README.md`、`evidence/06-image-recognition.md`。其它文件只读；media.py、config.py、server.py或桥接确有断点时，先将公开反例和最小扩锁交Sol，不能机械扩围。

## 必须行为

1. 可信新回调保存原消息、完整原生身份/路由/时间和图片待交接身份；只对当前获准事件取得原图。原图成功且可由既有resolver核验后，物化到部署显式授权的scope/hash根，再以原稳定event提交同一source outbox。没有部署物化根时准确缺项，不读真配置猜路径。
2. 不先以`media=[]`提交图片再修改同event重投，不回扫历史、换事件ID或改接收时间绕起点。格式不支持、无原图、下载失败、超限或多图不完整持久保留原因，正常页面有待核；不能把半份图文作为确定文字意图执行。23的原图查看、人工图文与本地无时间消息兼容保留。
3. 描述符沿用`image`、`sha256:<64hex>`及PNG/JPEG。沿用全部数量、字节、像素、MIME/解码、SHA、路径/链接、symlink/reparse及读取期间替换约束，不因SCRM标记verified而放宽。多图逐项有完整来源；现有只取image_list首图的分支不能证明全部图片已取得。
4. 原始字节通过同一标准视觉模型与只读工具循环，继续参与04/05的目录、逐原帖、条件及归属校验。逐图识别事实与人工原文分别保留，不能把OCR文字覆写为用户原话或以文本回退冒充已看图。图文/图图矛盾、不可辨、未唯一型号、过滤/截断/预算不足均待核，确认前不排写入或外发。
5. 将逐图source event/native ID、digest/MIME、有限模型/调用与finish元数据、提取依据及失败原因随批次持久化，正常事项/待办和链路详情重启后仍能回看。只存必要安全字段，不存base64、模型原始回包、私人绝对路径或下载凭据。
6. 运行状态按真实装载和执行区分媒体交接、图片可读、视觉配置与不可用原因。视觉字段非空、文本模型兼容回退和历史模型名都不证明正式视觉就绪；无须新runner或暴露凭据编辑。
7. 复用01/02/23的四维授权、启动起点、暂停、防重与recovery只补入站。重复回调、断连恢复和重启均不重复业务候选、平台动作或消息；错误图片不吞同批其它独立可核实业务。

## 验证与交付

按父spec已授权的公开测试边界逐条红绿。复用wecom_workbench的CallbackHandler/原文outbox来源及04/05的标准full夹具；只替换外部原图下载、模型HTTP等依赖，不用预制Recognizer或create_app(service=...)作为主成功证明。

主链包含合成真实PNG/JPEG买货和卖货、多帖逐图绑定、正常connected证据及缺媒体/视觉/超限/图文冲突反例；覆盖重复与recovery持久化。底层安全用现有test_trade_media与组件专项，不另抄一套；保留原有SCRM人工图文接缝。仅必要相邻04/05/23回归，不机械重测12或全仓。

同最终源码实际Orca页面从正常批次、待办或事项读回图片依据与生效结果，使用`ORCA_CONNECTIVITY_IMAGES_BROWSER=1`及主控核实的`ORCA_BROWSER_WORKTREE`。不用被SCRM fixture清掉的SCRM前缀开关，不focus、密码stdin、随机回环端口、finally关闭自建页/服务；不接触受管19483/19484/18082/18079。

CI按用户豁免，不查询、触发、重跑或等待Actions，未执行不算通过，提交带`[skip ci]`。不合main、不部署、不读真库/凭据，不调用真实模型/飞书/平台或群通道，原脏树只读保护。

仅票分支commit/push，交付精确基线、最终产品与交付SHA、实际diff、远端读回、真实测试分列和首次失败/修正。正式媒体/视觉/目录权限、物化部署授权和真实效果仍单列，不能用合成通过关闭正式缺项。Sol独立验收、串行集成、必要接缝和push精确读回后释放锁，不自行接下一票。
