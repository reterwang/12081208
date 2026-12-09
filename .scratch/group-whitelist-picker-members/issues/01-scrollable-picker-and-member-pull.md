# 群白名单勾选下拉与全局员工/商户批量成员拉取修复

Status: in-progress
Type: task
Owner: Sol

## 目标与范围

在干净工作树的热修分支上修复运行中受管工作台的三个配置问题，不改动运行实例、真实群选择和发送边界。

- 群白名单（原生群接入）不再默认展开全部群的大表格；改为已选群摘要 + 可滚动、可搜索的勾选下拉。
- 全局员工/商户配置应针对已勾选的白名单群批量拉取成员并勾选；后端成员读取与原生证明沿用 origin/main 的 native_groups 适配器，部署时不得再混入旧版适配器。
- 勾选成员处必须显示群成员昵称（昵称来自 Weiling 11040，成员读取器已按 binding 级修订透传）。

## 变更文件

- middle_platform/web/workbench/admin.js：renderGroupWhitelist 原生分支改为摘要 + 勾选下拉；全局员工行显示群名。
- middle_platform/web/workbench/admin.css：admin-group-chips / admin-group-picker 样式。
- .scratch/workbench-main-switch/prepare_runtime.py：新增 native_group_onboarding 显式开关并写入部署配置。
- tests/test_workbench_group_whitelist_ui.py：原生分支下拉交互、保存载荷与摘要断言。

## 验收

- 原生分支不再渲染完整群表格；默认折叠，展开后可搜索、滚动勾选，已选群以标签展示。
- 勾选变更仍走“核对后保存”确认弹窗，PUT 仍提交全部路由，版本/冲突校验不变。
- 离线 UI 测试与受影响回归通过；不启动服务、不写真实库、不发消息。
- 部署阶段使用 origin 上 `.scratch/workbench-main-switch/` 的适配器与 `native_group_onboarding: true` 配置，串行更新原 19483/19484 实例。

## Comments

- 2026-12-09：只读排查确认 121 个候选群、2 个已选群；旧版 main-runtime 适配器与新快照契约不一致导致全局员工不可用且昵称为空。热修分支 `codex/hotfix-whitelist-picker-members` 基于 origin/main `4f3427b1d21c8edf301d045599049ef520e4496a` 建立。
