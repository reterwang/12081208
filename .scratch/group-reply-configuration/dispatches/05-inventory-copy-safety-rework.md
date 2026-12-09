05：恢复既有首查库存声明约束及被移位的旧安全断言

这是原05的最小返工，不是06或新的产品决定。继续默认Codex，不改model／effort／provider。唯一Sol已独立获取你的交付 `be27a65fa514997fb02493e89ab96d92a800a545`，直接父提交准确为 `2aebaac5dd6105eae9b7b732c87fda9a559ad932`，21文件及分支可取性已核实；本单尚未签收，不更新总分支或PR。复用原05独立工作树和分支 `codex/group-reply-05-purchase`，先核对HEAD完整be27及干净状态，不换基线，不接入移动main或控制机未提交文档。

## 两项确证问题

1. 新配置API和实际首查绕过旧 `render_reply_text`／`validate_reply_text` 的未核验库存声明保护。Sol在准确be27的隔离快照上，以禁网的既有真实API／runner／OfflineWeComChannel独立复现：S02开启引用正文为“保证有货，现有99台，可直接下单”，或正文引用一个取该值的自定义文字变量；旧校验均拒绝，新API均返回200，业务判定确为empty，但冻结正文仍是上述承诺，通道提交该正文且回执submitted。没有真实发送。相关接缝为 `wecom_reply_configuration.py` 的统一解析和 `wecom_group_rules.py` 的 `_purchase_reply`，不是协议层身份故障。原派单明确要求样本标识和已核验结果安全约束不因变量可用而放宽，本次未授权取消这些库存声明约束。
2. `tests/test_wecom_test_purchase_quote.py` 在原 `test_linked_post_enters_supply_then_verified_stock_matches_and_uses_existing_quote_contract_offline` 的最后一条 `quote.case.forbidden.assert_not_called()` 之前插入新参数测试，使该断言现归属另一fixture的新测试，原场景失去零非法调用门禁。恢复到原测试末尾，新测试也可保留自己的同类断言；这是测试保护退化，不宣称生产已经发生越权调用。

## Sol确定的最小方法与范围

- 复用／最小提取旧首查对未核验数字、链接和销售承诺的约束，接入S01／S02的统一保存、预览及实际计划解析。仅对当前有效且启用的段、运营填写的模板字面文字及本次实际使用的自定义文字变量检查；先继承再判断，不让关闭段备用文字或未使用变量阻断另一有效段。
- 保持数据来源区分：现有可信系统字段、原求购原文、已核验库存结果和消费者自身添加的模拟声明／Excel商品证据，不等于运营可凭空编造的库存结论，不能把整个已合成正文机械交回旧正则而误拒它们。不新增外部取数或虚构已核验数量／可下单证据。旧兼容 `group_result`／`other_result` 仍仅由已核实结果提供，不允许文字变量抢占。
- 04已确认的纯文字语义保持：普通 `@` 不改变原生目标，变量值里的普通花括号不递归渲染，不因为复用旧校验而重新解析变量或拒绝这些已允许的普通文字。S03和其他场景的正常数字、网址及已有变量行为不受首查专属约束影响。
- 已知不安全的启用配置在保存／预览时明确报告场景、字段及原因。运行时若继承值或已存配置不安全，整组两段不提交，仍保留已确认的matched／empty、货源证据与后台事项，不能降成unknown或仅发另一段；真实unknown仍不套无货正文。热保存、旧快照、指纹、幂等和逐段unknown保护均保持。
- 最小新增回归经新API至实际消费者，证明字面文字和使用中的自定义变量不能在无货时声称保证有货／虚构数量／可直接下单；覆盖引用与艾特启用段、继承、关闭备用段不误阻塞，并保留普通@／非递归花括号、可信原文、模拟声明和Excel已核验证据。至少贯通通用非test及一个样本／Excel实际入口，不只测辅助校验器。
- 允许路径沿用原05自足派单，包括 `middle_platform/wecom_inventory_reply.py`、`wecom_reply_configuration.py`、`wecom_reply_template.py`、`wecom_group_rules.py` 及必要既有UI错误读回接缝、对应测试、05交付Comments和共享合同的本单修正。只改确有因果的文件，不扩成首查新文案设计，不改其他工单／CI／生产期限／旧echo测试。若上述方法与已有合同有具体冲突，先报告最小冲突和建议，不自行取消旧安全约束或整段禁止所有系统字段。

## 验证、提交与交付

Sol准确be27独立配置／UI／首查组已为184 passed、0 failed／skipped／cancelled；协议组和两个scratch测试根仍在本机隔离进程执行，尚无完整结果，不把Worker自报或进行中命令当Sol通过。原交付源分支push run `48109161299` 最近为in_progress，仅属于be27，不代算返工后准确对象。

修复后按原05自足派单完整运行三组pytest、双JS语法和diff检查，并运行新增定向回归；报告各自passed／failed／skipped／cancelled及实际最终调整后的复跑范围，重复计数不累计为新覆盖。只用原已核实Python3.12.13／Node24.22.3和临时合成数据／禁网替身，不启动业务服务。

允许本次返工提交仅用单命令 `git -c user.name="Orca Worker laptop32" -c user.email="orca-worker-laptop32@users.noreply.invalid" commit -F <本机UTF-8说明文件>` 沿用透明Worker元数据；不持久改Git配置、凭据或远端认证。保留be27历史，以它为直接父提交交付一个最小纠正提交，非force推送原独立分支，核对完整SHA可取与工作树干净。不能更新总PR分支或PR、不能开始06、不能合main、部署、重启、真群外发或历史补发。最终按本次Task／Dispatch回报worker_done；Sol独立核对后才决定签收。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
