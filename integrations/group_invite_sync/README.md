# 自动拉人数据同步（微伴 + WeLing + Doris -> 飞书多维表格）

## 只同步微伴标签名单，不指定群

在连接非模拟后端的电脑端工作台，以管理员身份进入「自动化策略 → 微伴标签名单」。可先预览，再仅写入本次或写入并开启定时同步；默认每 30 分钟更新。此功能不需要开启群邀请同步、自动拉人或指定任何群。

1. 在「群邀请同步」保存微伴接入和启用的微零账号，各账号填写不同的绑定 `user_id`。在名单卡片点「读取账号」，勾选本次允许查询的账号。账号地址和 `client_id` 以工作台已保存配置为准，不在前端硬编码。
2. 输入微伴企业标签名或标签 ID，每行一个，最多 50 个。多个标签取并集；同名标签须改用 ID。粘贴飞书 **专用数据表** 链接，格式如 `https://example.feishu.cn/base/Example?table=tblExample`，也支持带 `table` 的知识库链接。后端以本机 `lark-cli` 的用户身份读写。
3. 选填微伴跟进员工 ID 或姓名；如填写，请为每个勾选的账号指定不同的员工。留空时用所选账号的绑定 ID 或不重名的账号名称核对微伴员工。若微伴未给出可识别的员工字段且没有手动映射，才在所选账号中查找。已识别员工但对不上账号时保留名单行，不跨账号补 ID。
4. 点「预览名单」核对各标签人数、微零匹配、端内报名关联、冲突、待匹配、新增、更新以及拟补的文本列。预览会读取微伴、微零、Doris 和飞书，不改表。微零暂时离线时仍保存微伴报名行，并保留已核对的好友字段；后续同步会再次补全。Doris 端内数据读取失败时整次同步失败，不把已有端内报名信息覆盖成未报名。核对后点「仅写入本次」或「写入飞书并开启定时」；后者默认每 30 分钟执行一次。使用同一份配置重新读取并比对，变化则需要重新预览。后台完成后自动显示结果，也可点「刷新状态」。

名单同步仅用微零 `11035` 核实绑定账号、`11037` 读取其外部联系人，不读取群成员，不拉人，不发消息。只按微信昵称规范化匹配，不用备注和群昵称。不同微伴客户在同一查询范围内同名、或微零命中多个不同客户 ID 时标为冲突；无匹配、无客户 `user_id` 或无对应员工时标为待匹配。账号或好友分页暂不可用时标为待匹配，并保留该账号上次已核对的好友字段。相同 ID 命中多个账号时，来源账号和会话按相同顺序分行记录。昵称是弱证据，结果不作为自动外发授权。

端内报名以只读 Doris 实时表为准，不在仓库保存连接或凭据：

- `hero_user_info_wx` 的 `uid` 与 `raw_mysql_dbzz_hero_hero_alliance_application_full_rt` 的 `uid` 关联；后者同一 UID 可能有多条申请，展示 `submitted_at` 最新一条，时间相同按申请序号和行 ID 稳定排序，同时保留该 UID 曾报名的语义。
- 三系统仅在规范化后的微信昵称精确相等时关联。端内默认占位昵称（`用户_数字`）不参与匹配。未匹配、重名、端内重名或微伴名单内重名均不自动选取 UID；“未匹配到端内用户”不等同于未报名。
- 端内匹配结果单独写入「端内匹配状态」等列，不覆盖微零的「匹配结果」「匹配说明」。重名待核实含微伴同名客户、端内登录表多个同名 UID；默认占位标待核实。
- 只读取 UID、昵称、申请状态、有效性、提交时间、店铺名，不读取手机号或个人介绍等加密字段。

目标表可为空白表。确认后补齐预览中的文本列：微信昵称、报名来源、external_userid、微信 user_id、来源企微账号、匹配结果、同步键、微伴客户ID、微伴跟进员工、备注名、WeLing 微信昵称、企微账号ID、私聊会话ID、acctid、匹配说明、侠客汇 UID、小程序昵称、是否报名、报名时间、店铺名称、审核状态、报名有效性、端内匹配状态、端内匹配说明。标识用文本保存；未返回的值留空。仅按同步键更新本轮名单，未命中行和其他列不动，不按昵称覆盖已有手工行。微伴有客户标识时按该标识合并标签；缺少标识时按标签、昵称、备注、员工和出现次序分开保留，改名后可能新增行。报名来源列反映本轮选择范围与历史并集，建议每次用同一组标签。

写入后回读核对，失败时可能已有部分列或记录写入，请先重新预览。多人或多台电脑不要并发写入同一张表。名单表与下方群邀请使用的表分开。

## 按群配置同步

以「微伴企业标签客户」为主表，按微信昵称关联并补充「WeLing 群成员
（11040）」的字段（微信 user_id / acctid / 群内昵称等），优先用群成员
接口按昵称关联 user_id；匹配不到时回退到「WeLing 个人好友（11037）」。
结果写入飞书多维表格，作为自动拉人的数据底座。WeLing 侧不单独成行；
程序本身只同步数据，不执行拉人。

默认走「群配置表模式」：同步范围由飞书「自动拉人群配置」表驱动，不在脚本
里写死群。也可以 `--weiling-group` 显式退回「固定群模式」。

## 飞书表

- Wiki 节点：`https://zhuanspirit.feishu.cn/wiki/KSr0w0Ct3idzK1k5VMJcTCKznle`
- app_token：`CynNbLb2aaxk25sDCOAcDR5bncd`
- 数据表：`tbld2T2a85tePs4c`（表名「成员映射」，30 个字段）
- 群配置表：`tblr30zU5h5SeD4v`（表名「自动拉人群配置」）

群配置表字段：`群名称 / 微伴标签名 / WeLing conversation_id / 启用 / 备注`。
每个「启用」行对应一个同步范围：按「微伴标签名」拉客户，按「群名称」经
11038 自动识别并回填 `WeLing conversation_id`（只回填空值），随后把
`企业标签 / 来源群ID / 来源群名称` 一并写入主表对应行。

字段分四组（已按需精简，共 19 个）：

- 微伴侧：微信昵称（主表键）/备注名/群昵称/external_userid（成员
  `ext_id`，企微外部联系人ID）/来源群ID/来源群名称/是否已退群。
- WeLing 侧：`WeLing 微信昵称`（独立一列，标注 WeLing 来源，与微伴昵称
  区分，避免混淆）/client_id/微信 user_id/acctid/私聊会话ID。
- 关联：数据来源/匹配状态/冲突说明。
- 拉人状态：拉人状态/拉人失败原因/目标群（由后续拉人程序回写，本程序
  更新时不覆盖）；另含最近同步时间。

## 运行

```powershell
cd integrations\group_invite_sync
# Cookie 已放本目录 cookie.txt（gitignored）；本机 lark-cli 写飞书
python sync_group_members.py --once --dry-run
python sync_group_members.py --once
python sync_group_members.py --loop --interval-minutes 30
```

多电脑部署：群所在电脑只装 WeLing，工作台/脚本经局域网调
`http://<电脑IP>:8060/api/client/ExecCommand`（本机 WeLing 监听
0.0.0.0:8060）。同一份脚本也可用账号组参数：

```powershell
python sync_group_members.py --account "本机汪威,http://127.0.0.1:8060/api/client/ExecCommand,2,1688856455833132" --account "二号机,http://192.168.1.20:8060/api/client/ExecCommand,1,<绑定user_id>"
```

工作台接入后建议由「自动化策略 → 群邀请同步」卡片统一调度，不另建任务计划。

## 配置

默认值在 `sync_group_members.py` 顶部 `USER_CONFIG`，命令行参数覆盖默认值：

- 微伴：`--cookie` / `WB_COOKIE` / `cookie.txt`；`--tags`（标签名或标签
  ext_id，默认 `侠客联盟麒麟贸易群-符合标准`）、
  `--tags-union or|and`、`--member-limit`（每次上限）。
- 微伴：`--cookie` / `WB_COOKIE` / `cookie.txt`；`--member-limit`
  （每次上限）。群配置表模式下标签以表内「微伴标签名」为准。
- WeLing 账号组：`--account name,base_url,client_id,binding_user_id`
  （可重复）；每个账号先经 11035 按「绑定 user_id」探测当前 client_id
  （client 漂移自动找回，探测失败按账号失败处理），再调 11037/11040。
  不填账号组时用 `--weiling-base-url` + `--weiling-client`。
- 固定群模式：`--weiling-group R:xxx`（提供后不再读群配置表）、
  `--tags`（默认「侠客联盟麒麟贸易群-符合标准」）、`--tags-union`。
- 飞书：`--app-token`、`--table-id`、`--group-config-table-id`，或环境变量
  `FEISHU_APP_TOKEN` / `FEISHU_TABLE_ID`；应用凭据直连走 `FEISHU_APP_ID` /
  `FEISHU_APP_SECRET`，本机用户身份写表用 `--feishu-via cli`（默认 cli）。
- 模式：`--group-config` / `--no-group-config` 强制切换；默认 auto。

飞书应用需要被加入该多维表格为「可编辑」协作者，并具备 bitable 记录读写
权限。

## 昵称关联规则

- 微信昵称规范化：全角转半角（NFKC）、去空白、大小写归一。
- 微伴侧取 `name`（成员名称），WeLing 侧按 `username / realname / nickname`
  顺序取第一个非空值，群内昵称取 `room_nickname`。
- 优先匹配 WeLing 群成员（11040）：一个微伴成员对应唯一群成员 ->
  「已匹配」，以群成员的 `user_id` 填充，并把备注名、群昵称补充到空字段
  （微伴已有值不覆盖），WeLing 侧昵称单独写入 `WeLing 微信昵称` 列；
  群成员匹配不到再回退到 WeLing 好友（11037）；多个同昵称 ->
  「冲突」（冲突说明列出 user_id）；无对应 ->「待匹配」。
- 昵称是弱键：冲突行请在表内人工核对，程序不会自动选边。
- 多账号命中同一人：按账号组顺序保留先写入的 user_id，其余不一致的
  user_id 记入「冲突说明」；同一 user_id 被多账号命中时合并数据来源。
- 主表行键为「昵称 + 企业标签 + 来源群ID」；旧表已有行（无标签/群字段）
  通过裸昵称键一次性迁移补字段，不会产生重复行。

## 商户换号联动

- 换号记录表：`tblvfggUKwDgqtGA`（表名「商户换号记录」，同 Base）。
  - 人工必填：`旧微信昵称`、`新微信昵称`；人工选填：`备注`。
  - 系统自动：`旧微信 user_id`、`新微信 user_id`（按昵称在主表精确匹配
    唯一行后回填）、`状态`（待确认 → 已生效）、`生效时间`（立即生效，
    写生效时刻）、`匹配说明`（匹配结果/缺失侧）。
  - 两条昵称都匹配成功 → 已生效：主表旧号行写「换号指向」（冻结，自动
    拉人候选排除），新号行写「换号继承」并在其拉人状态为空/待拉取时
    继承旧号状态。
  - 微伴后台只需给新号打「侠客联盟麒麟贸易群-符合标准」主口径标签；
    旧号标签可留可删，换号判定只读本表，不依赖微伴标签。

## 数据源

- 微伴：`POST /api/group/common/list`（搜群）、
  `GET /api/group_manage/member/list`（群成员，字段见 Demo）、
  `GET /api/external_user_tag/list`、`POST /api/external_user/list/v2`（按标签
  客户）。认证为浏览器会话 Cookie，会过期，失效时更新 `WB_COOKIE`。
- WeLing：`POST /api/Client/ExecCommand`，`type=11040` 群成员列表（含
  user_id/room_nickname 群内昵称，主关联源），`type=11037` 外部联系人
  列表（个人好友，兜底），`type=11035` 当前登录账号信息（client 探测），
  `type=11038` 会话群聊列表（按群名找 conversation_id，`has_more` 翻页）。
  注：本机 WeLing 接口 11037/11040 实际返回不含
  `total/total_page`，按 `has_more` 翻页；好友字段实际为 user_id/username/
  name/remark/avatar/corp_id/conversation_id/category/wechat_id 等（无
  unionid/acctid）。

## 已知边界

- 多机并行写同一飞书表时没有跨机事务，30 分钟粒度下重复行概率很低；若出现
  重复行，按「企业标签 + 来源群ID + 微信昵称」人工去重即可。
- 群配置表 conversation_id 只在值为空时自动回填；手工填写的值不会被覆盖。
- 群「侠客联盟麒麟贸易群」不在当前本机账号（汪威）的群列表里，本机运行时
  会跳过该配置行并记录原因；在群所在账号的电脑上运行可自动识别回填。
