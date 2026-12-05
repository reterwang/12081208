# 03原Worker返工：首查文案守卫不得污染合法新到货

继续同一03整票、原asus16 Worker及工作树`C:/Users/Administrator/orca/workspaces/automated-group-operations/houndshark`，独立分支`feat-03-effective-copy`。不是新票、换机、重建Run或18运输授权。

Run `run_9a35a14b3d78`，原Task `task_5e52001a0c72` / Dispatch `ctx_21fa2e95e77a`；固定开工基线仍`ed4289e54f690e996c2328b3fb641882c957e5fd`。Sol已正式远端读回/fetch首交付`232fad0c6fbc3071bdee25d5723c1f803ff738ce`，尚未验收、集成或解锁。原`dispatch/03-effective-reply-text.md`全部授权、验收及边界继续生效。

## 确证P2与根因

新`middle_platform/wecom_group_rules.py:642–645`在通用`_review_before_send()`中比较首查归档`first_reply_gate.reply_text`和当前有效文案；公共`before_send()`还被`WeComGroupArrivals._verified()`调用，后者核实旧empty求购的事实资格，而不是重发旧首查正文。

Sol独立实现轴在禁网/临时库对照ed4289e与232fad0的六个场景：两版不改配置均已有empty首查submitted，合法新货得到transition=1、隔离native call=1；只通过正常settings接口修改`new_seller_text`，或仅将`followup_hours`从12改13，旧`empty_text`始终未变，基线仍1/1，232fad0却返回`unknown/first_reply_text_changed`，transition=0、call=0且arrival_push缺失。`group_version`变化被误当为旧empty事实失效。不是缺真实通道、不是CI失败，也不是18新功能要求。

## 最小整票扩围与修复要求

- 原03完整文件锁继续保留；仅额外授予`middle_platform/wecom_group_replies.py`单文件产品写锁，限首查文案freshness的正确归属和既有同事务准备守卫接线，不改运输、动作键、目标、租约、适配器协议、回执或其它消费者行为。
- 将首查归档正文/有效版本freshness限定在**首查自身待发送/准备守卫**。公共来源/求购条件/引用/窗口复核不能仅因旧首查文案或无关设置更新而把仍有效的empty事实永久改成unknown。可复用共享解析/小守卫，不另造发送路径或复制一套渲染规则。
- 首查决定后有效配置改变仍须拒旧预览或按同规则重核；保持原动作键，not_sent/unknown/已提交结果不补发、不自动重试。不能通过删除来源/版本字段或降低对比强度来绕过03一致性要求。复核应仍在原native准备/提交事务内，并保留此前01/02门禁。
- 受限JSON/CSV样本实际提交的完整预览比较与`test_quote_preview_changed`继续有效；global inherit/override及三分支迁移/版本/草稿均不得回退。不得修改`wecom_group_arrivals.py`、arrival_push、outbound或后续票文件绕开问题；确有其它最小缺口先问Sol。

## 必需回归与交付

在原已授权`tests/test_workbench_connectivity_reply_text.py`新增行为反例，复用已有只读fixtures即可，不改其它到货测试文件：

1. 已有empty首查submitted后，分别仅改new_seller正文、仅改followup时长、继承时仅改无关全局分支；随后**新合格原帖**仍产生一个合法empty→matched transition和既有离线动作/建议，引用/路由/动作键正确且重复不增发。无配置变化阳性保留；覆盖适用同日和跨日建议接缝。
2. 首查决定后、实际准备前修改当前有效分支文案，仍拒旧正文并保原key；必要时分别覆盖override与inherit，未提交或不明回执不重试。
3. 不通过改求购条件、启用起点、来源、权限或名单来让阳性成立；原恢复/旧引用/未知来源反例保持。

先红后绿，记录首错；至少重跑03专项、本地样本实际提交文件、`tests/test_workbench_wecom_group_replies.py`、`tests/test_workbench_wecom_group_arrivals.py`、`tests/test_workbench_wecom_group_arrival_push.py`，以及原03规定矩阵及适用Node/diff。新增group_arrivals运行不等于授测试文件写锁。最终产品版正常connected配置/来源/版本、两种冲突草稿、保存零发送与随后新触发实际正文的浏览器证据需保持；SCRM按需跳过单列。

CI本轮01–24经用户明确豁免，不触发、重跑、等待或记通过；后续提交适用时加`[skip ci]`。不改workflow、全仓Actions、付费或分支保护，不重写旧提交。仍仅命令级准用`git -c user.name=Reterwang -c user.email=Reterwang@gmail.com`，不写Git配置或认证。

仅向原独立开发分支追加修复提交并push，精确读回完整ref/SHA；保留232fad0及固定基线为祖先，更新本票Worker证据，报告红绿测试/完整diff/最终版本/浏览器及缺项。主控brief、正式票、账本、派单、总PR由Sol唯一写入，不要修改。通过本次follow-up的preamble worker_done回报；全锁仍到Sol独立验收、集成复验和push读回后才释放。25、main合并/部署及真实业务仍未授权。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it and this is the original 03 Worker.
