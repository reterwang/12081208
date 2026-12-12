# 求购回查：小程序在架货源镜像 + AI 推荐（短链暂缓）

## 背景与边界

- 求购识别与结构化 SKU 抽取沿用既有识别链路，不重做。
- 回查数据源改为「小程序在架货源」：从 Doris 联盟货源表导出到本地，结构化抽取后存库，不再依赖 heromanage Cookie 接口。
- 召回候选自带价格（分转元），再交给模型挑选并生成推荐文案。
- 分享短链（collection/link 等）待后续确认，本期不生成链接，外发为纯文案。

## 链路

1. 商户求购帖按现有流程识别、登记为求购事项（群白名单内两个群均生效）。
2. 在架货源镜像按固定间隔从 Doris 导出：外部固定价视图 + 内部商品索引（terminal_source=2、在架状态 1），限量拉取并记录覆盖是否完整。
3. 本地抽取：机型目录/规则解析优先；目录无法命名的行由模型批量抽取（每轮预算受限），原文未出现的字段不得补造。
4. 求购生效条件按机型分支（含 model_options）匹配镜像，价格上下限硬过滤，机型/容量硬条件，颜色/成色作排序权重；导出失败或覆盖不完整一律不判「无货」。
5. 有候选时调用推荐模型，最多选 3 条并生成 300 字内文案；模型不可用则回退为候选清单文案。
6. 回查记录按求购事项存库，池版本或条件版本变化时自动重算；工作台求购规则记录展示状态、候选与推荐文案。
7. 外发：引用原求购并 @ 求购者，纯文案一条；受群「外发」开关、自动发送开关、工作时间与工作台管控约束；同一条件版本只发一次。

## 群配置

- 群接入沿用白名单：111测试群与麒麟贸易群已按测试/正式类别接入，收件/外发每群独立开关，前端可调；新增正式群走同一白名单入口，无需改代码。

## 配置

- 部署配置新增可选节 `alliance_onsale`：`enabled`、`refresh_seconds`（120–86400，默认 600）、`db_file`（绝对路径，默认与 deployment.json 同目录）。启用要求 `doris` 已启用。
- Doris 凭据、模型端点与密钥沿用既有部署配置，不进 Git。

## 验收要点

- 只读导出与匹配不产生外发；首次导出失败或覆盖不完整时回查状态为不可用/部分覆盖，绝不显示「无货」。
- 两个群都识别求购；外发默认关闭，前端可单群开启。
- 新测试：`tests/test_alliance_onsale.py`、`tests/test_alliance_recall.py`（全部离线合成）。

## 部署回执（2026-12-12）

- 来源：origin/main `420feca0e9fbce680469a7e8ee8b4e576f324124`
  （Merge PR #21 + Merge PR #25，远端
  `https://github.com/reterwang/12081208.git`）。
- 快照：`git archive` 导出 `source-420feca.zip`，SHA256
  `513E025D01579DEC926DF5824AC5EF18DA29013E7725DF9992389B6A8389229E`，
  解压至实例 `TradeWorkbench-main-5dc19ea-19483\source-420feca`。
- 实例配置：`main-runtime\deployment.json` 切至 420feca，新增
  `alliance_onsale`（enabled=true、refresh_seconds=600、db_file=
  `backend-data\alliance-onsale.sqlite3`）；改动前配置备份在
  `main-runtime\restart-backups\deploy-420feca-20261212-111258\`。
- 运行接线：`main-runtime\excel_reply_backend.py` 移植 alliance
  池/回查接线；`main-runtime\main_backend.py` 放行并校验
  `alliance_onsale` 配置节。
- 重启：19484 后端 / 19483 前端沿用原端口与既有测试库；healthz
  两端口 ok，running.json 记录 source_commit=420feca。
- 实测：Doris 首次导出 609 行入本地镜像（complete/available=1），
  模型批量抽取成功 30 行；重启后新批次 10 个全部确认处理；白名单
  麒麟=production、111=test，两群 intake 开、outbound 关（外发未开，
  短链暂缓）；UI 已服务含「联盟在架回查 / AI 推荐」列的新 admin.js。
- 待实测：111测试群发真实求购帖，核对结构化 SKU → 镜像回查 →
  AI 推荐候选落库与工作台展示（外发保持关闭）。

## 部署回执（2026-12-12，d400b48 工作台卡顿热修）

- 来源：`codex/deploy-receipt-alliance-420feca` 分支
  `d400b4866692ca6425d2726fda03459f6b35e048`（远端
  `https://github.com/reterwang/12081208.git`）。
- 快照：`git archive` 导出 `source-d400b48.zip`，SHA256
  `A23F37FE0B8A36E1AD9AD279482566906F352512B95D54A383851B733E8E463F`，
  解压至实例 `TradeWorkbench-main-5dc19ea-19483\source-d400b48`。
- 实例配置：`main-runtime\deployment.json` 切至 d400b48；改动前备份在
  `main-runtime\restart-backups\deploy-d400b48-20261212-121404\`。
- 修复内容：alliance 在架池刷新移入独立后台线程（不再占用
  `/internal/run` 与 bridge/state 的 run_lock）；工作台 snapshot
  按批次一次性建立 group→account 索引，替换原先每条事项全表重扫
  批次（实测 22-30s → 0.6-1.4s）。
- 重启：19484 后端 / 19483 前端沿用原端口与既有测试库，healthz 双端
  ok，running.json 记录 source_commit=d400b48。
- 实测：后台刷新期间 bridge/state 连续 5 次 562-746ms；前端代理
  `/api/workbench/state` 981ms；刷新完成后镜像 625 行
  complete/available=1。外发保持关闭。

- 合并：PR #27 已合入 origin/main，合并提交
  5b2bd32ee926c7ea4c70a6c16b3a53f6fa3b3f36（与现场 d400b48 内容一致，
  无需重新部署；下一批任务以新 main 为基准）。

