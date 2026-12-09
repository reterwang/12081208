# 05：本次单命令提交作者决定

本次已授权的确切提交作者名为 `Orca Worker laptop32`，邮箱为 `orca-worker-laptop32@users.noreply.invalid`。Sol 已独立读回原 04 提交 `374f87abe471bf1adae864f7b39e1514f1e82171` 和当前准确基线 `2aebaac5dd6105eae9b7b732c87fda9a559ad932`，两者的 Author／Committer 均为这一透明 Worker 标识；不是用户、Desktop 或 Sol 身份。

允许仅对本次 05 已授权差量使用以下单命令提交，提交说明文件由你在本机以 UTF-8 准备：

```text
git -c user.name="Orca Worker laptop32" -c user.email="orca-worker-laptop32@users.noreply.invalid" commit -F <本机UTF-8提交说明文件>
```

不写用户、仓库或系统永久 Git 配置，不修改凭据或远端认证，不设置其他人的作者，不 amend／改写既有历史。Git 远端认证继续使用 laptop32 自身原有合法后台身份。只向既定独立分支 `codex/group-reply-05-purchase` 非 force 推送，不写总分支、PR 或 main。若实际提交或推送仍失败，报告原错误，不换身份或复制凭据绕过。

提交前再次核对准确父提交和仅本单允许的暂存路径；交付仍按原派单报告完整 SHA、实际差量、测试各项计数及远端完整 SHA 可取性。当前自报通过不等于 Sol 签收，05 写锁仍由本单持有。
