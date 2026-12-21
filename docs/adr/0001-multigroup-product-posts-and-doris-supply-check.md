# 0001: 多群商品帖热修与 Doris 货源核对

- 状态：已确认（2026-12-11 第一轮核对定稿；待第二轮细化项见文末）
- 后续变更：[ADR 0002](0002-trade-group-scope.md) 取代第 1、3、8 条中的双端名单、通用外发和启用批次约定。
- 相关词条：群白名单（本文更新其定义）、桥接表、货源核对、商品段

## 背景

线上受管工作台的入口门禁、商品帖收集、商户身份、消息供给四层均被原群
`R:10972453812205932` 单群锁死。本机企微账号已切换为机器人
（侠客联盟-AI小助手），需要 111测试群与麒麟贸易群双群收件；
Excel 货源核对链路改为 Doris 直连；商品帖存在一条消息多个商品的情况。

## 决策

1. 消息供给走 SCRM 转发：转发开关打开，URL 指向工作台 19484，
   群过滤从单群改为白名单群集合。
2. 入口放行：`POST /api/events` 对白名单 active 群放行，按该群 route
   注入 onboarding epoch，时间窗口校验使用该 route 的 epoch。
3. 群类别：每群两个标签——测试 / 正式；两类能力一致（都支持收件与外发），
   区别仅在用途。每群另有收件开关与外发开关，外发默认关闭，
   开启外发开关即视为对该群外发的运营授权。epoch 仅在类别变化时重签。
   未列入白名单的群不参与自动化。本条更新 GLOSSARY 中「群白名单」定义
   （原定义「测试群不向群内发送」作废）。
4. 路由改绑：部署验收后由本线程统一改绑——111测试群→测试、
   麒麟贸易群→正式，route 的 account/binding 改为机器人账号；
   改绑完成前两群不识别。
5. 起始时间：不回放历史；两群自部署验收起开始收件。
6. 多商品拆分：按 `#小程序://` 链接锚点切分；每个链接一个商品段 =
   一条候选记录；身份为 `event_id:slot`；无链接的消息整条一个商品段；
   解析失败的段进人工队列，不静默丢弃。
7. Doris 货源核对：沿用现有商品发布状态机与 60 秒自动重查
   （`middle_platform/business.py` 的 `_link_publication` 与
   `_maintain_publications`，`waiting_listing`/`price_conflict`/
   `waiting_reference` 到期自动再查），不新写轮询器；只把
   `backend.query_goods` 的数据源从 Excel 换成 Doris。匹配口径
   （现阶段）= 桥接后的商户 UID + 帖子原文解析出的商品条件
   （filters）查该群在架视图；存在即核对成功（linked），未找到进
   waiting_listing 轮询，多对一/价格冲突走既有状态。本热修不触发
   任何自动外发，quote 链路保持关闭。
8. 识别范围：出售帖与求购帖共用入口，两类都按白名单群恢复识别；
   外发受第 3 条开关控制。
9. 桥接表：在现有自动化飞书 Base 下新建一张表，
   键为 WeLing 发送者 ID（事件 `sender` 字段）↔ Doris 商户 UID；
   仅正式群维护映射，测试群不维护（其商品帖核对将标 no_bridge）；
   工作台只读；字段 weling_user_id、doris_uid、wechat_nickname、
   source、status、updated_at。
10. Doris 凭据放实例级配置（不进 git、不进部署快照）；
    受 Excel→Doris 切换影响的测试改为 Doris mock 版修复，不跳过。
11. 部署协作：基线对齐 origin/main（当前 `da22820`，含 PR #20）；
    分支操作（rebase/合并）由本线程自行决定，另一线程只收尾自己的
    任务。实现前先把工作树未提交改动落成提交，再把
    `codex/hotfix-multigroup-product-posts` rebase 到 `da22820`；
    部署前重新核对线上 SHA 未被其他线程更新。
12. 桥接自动化解密：按 01a25901 线程提供的 UDF（B2BHeroDecryptUDF /
    AesUtil）在本地复刻解密——流程为从 Doris 拉取成员表、本地解密
    `joined_wx_nickname`、再桥接。方案已实测验证：
    AES-128-CBC，密钥 = AES_KEY 十六进制解出的 16 字节、IV 全零、
    PKCS7 填充；实测解密结果为中文微信昵称（如「橙子数码 1号」、
    「金柏瑞二手3C数码肖子豪」），即该列存的是入群微信昵称密文。
    该列全表 131 行有值（`ENC:v1:<hex>` 格式），111 测试群 21 行
    全为 NULL。AES 密钥存实例配置，不入 git。
13. 货源核对取数口径（沿用 01a25901 线程定稿）：在架核对用
    `hero_commodity_index`（`terminal_source=2`）JOIN 最新状态流水
    `raw_mysql_dbzz_hero_hero_commodity_state_record_latest_full_rm`
    （无流水默认在售，即 `COALESCE(state,1)=1`）；联盟实时视图
    `dw_hero_alliance_fixed_price_info_detail_rt_view` 排除了
    `hero_own_uid` 内部卖家，内部卖家须直查底表 JOIN `hero_own_uid`；
    商户身份用 `member_period`（uid/external_user_id/union_id/open_id，
    仅 `join_type=1` 行有完整 ID）。

## 已确认（第二轮）

- 核对匹配口径 = 发送者 ID（桥接为 Doris UID）+ 帖子原文解析出的
  商品条件查群在架视图；轮询沿用现有 60 秒自动重查。
- 外发开关只放行该群外发，具体动作沿用各自既有开关。
- 商品帖候选行含：群名+群ID、来源事件 event_id、段序号、该段原文、
  小程序链接、解析型号/价格、解析状态、在架核对状态、桥接状态。
- SCRM 转发：开关打开、URL 改 19484、去掉单群硬比较、按白名单
  回执判定、起始时间为部署生效时刻。

## 已确认（第三轮）

- 桥接形态：从 Doris 拉成员表 → 本地解密出微信昵称 → 与 WeLing
  群成员名录昵称精确相等自动配对 sender↔uid；对不上走人工。
- 配对固化：首次配对成功即固化，昵称后续变化不影响已配对关系；
  新发帖人定时（每日）重跑解密配对。
- 自动配对仅接受精确相等；模糊相似、同名多人、对不上均不自动配。
- 飞书桥接表保留为人工兜底/覆盖层，人工行为优先；初始空表，
  建表放实施阶段；测试群不维护映射（其核对全部标 no_bridge）。
- 轮询沿用现有 60 秒自动重查状态机，不新写轮询器。
