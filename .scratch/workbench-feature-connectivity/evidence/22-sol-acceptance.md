# 22 主控独立验收与集成

日期：2026-12-05，Asia/Shanghai。此票由当前Codex Desktop接续主控；沿用Run `run_9a35a14b3d78`与唯一PR #10，不伪造原Orca sender或新派单回执。

## 精确版本与范围

- 开工产品基线：`509369609df9869236d862853a59df024592fc9a`。
- 固定产品及全部测试：`15954858f51ad0ac8395f088a3602c737a63d994`。
- 最终交付：`8526a1eae3a81917b162ea6dbbf64218d2814b5b`，远端`refs/heads/codex/connectivity-local-22`精确一致，票树干净。
- 唯一产品改动为正常`app.js`，另两个获准测试与本票证据；固定产品至交付的产品/测试diff为空，基线祖先核对通过。
- 冻结app.js SHA256为`A436D4F547383E083ECBE66E46B08C1716E9DD315F991C7DB20DCC4112F669AB`；主控及独立reviewer均实际核对一致。

## 接通与独立复核

铃铛读取真实持久投递动作、配置/装载与后台观测、安全回执、受控重试条件和历史待办版本；可打开事项、原始来源及现有飞书issue深链。只读刷新有快照/断连与会话保护，不提供未知结果重发。受理与收件人可见/已读分别显示。

独立reviewer先复现迟到404遮挡新页面，作者永久红绿修复；取消后record-detail及posting409调用点同步处理，原导航和身份边界未放宽。最终冻结字节上的六项公开动作窄复核通过，未发现新增可复现P1/P2，不重复后端/浏览器矩阵。

作者最终核心43 passed、0 failed、4个按需浏览器skipped；四态实际Orca浏览器另显式执行为4 passed、0 skipped。成功场景使用既有CallbackHandler→原文SQLite/outbox→正常bridge→标准full与真实通知后台/Feishu notifier→connected铃铛/待办/version/原文/event/batch；仅HTTP外部依赖为合成。相邻111项的执行版本边界、装配首错及修正见[作者证据](22-issue-notifications.md)，不把历史次数累加为最终全量。

主控在精确产品SHA上独立运行持久SCRM黄金来源、迟到通知404与深链关闭回正常页面三个关键接缝，**3 passed、0 failed/skipped，4.26秒**；Node语法与diff检查通过。没有再跑全矩阵。

## 集成及解锁

- 唯一集成树串行merge为`1c4f20ca7306828453c24e0961f3b6c48b614aaa`；无冲突，相对最终交付的middle_platform/integrations/tests/docs全部diff为空。
- 同集成源码只复验持久SCRM→标准full通知→connected及深链关闭两个必要接缝，**2 passed、0 failed/skipped，2.98秒**；Node语法通过。报告保留在忽略目录`runtime/connectivity-acceptance/22-sol-targeted.xml`与`22-integrated-targeted.xml`。
- 普通push成功，正式远端集成分支精确读回`1c4f20ca7306828453c24e0961f3b6c48b614aaa`；至此22全锁释放。05从该精确版本在独立票树接力，不等用户下一批命令。

本票完整仓库接线验收通过，01–24累计6票完成。正式飞书应用、目的地和权限未读取或试发，收件人可见/已读未验，不宣称正式已启用；CI依用户决定未执行且不计通过。未合main、未部署、未修改受管实例或真实规则。
