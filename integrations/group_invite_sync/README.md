# 自动拉人数据同步（微伴 + WeLing -> 飞书多维表格）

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
