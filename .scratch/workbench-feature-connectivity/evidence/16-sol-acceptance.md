# 16 普通跟进与自动暂停：本机独立验收

状态：返修中，尚未接受、集成或增加已验收票数。用户已要求不用Orca，并先跳过06图片物化强阻塞；本票合法普通文字继续完成，图片来源保留具名阻塞。正式11029受理合同、自动用途机器权限和独立收件效果仍未核实，CI按本程序决定豁免。

## 固定产品与首次独立检查

基线`c67c8e18c4439dd42030372731748ce38115ddd6`，首固定产品`6ec333351ded8b1b73f62d3886e1cd96707889a4`。13个产品文件，701新增/33删除；主控逐文件SHA256与作者冻结清单核对一致。测试、helper和说明另行冻结，不把未提交文件混称已交付。

- 主控固定产品核心：新SCRM自动文字专项及四个自动恢复/配额释放行为，71 passed，86.95秒。工件`runtime/connectivity-acceptance/16-sol-core-6ec.xml`；两份前端Node语法及固定产品零增量检查通过。
- 作者报告同产品实际headless页面及Node共2 passed，13.81秒；正常策略保存、真实合成回调、标准full、connected、11029、自动暂停、页面直接恢复和两处有限回执展示已执行。主控最终同版独立页面复验尚待返修固定版本，不据作者报告直接关票。
- Standards轴：固定13文件0硬规范违反，1个不阻断的P3 Repeated Switches判断，见忽略的`runtime/16-standards-review.md`。按最小实现约束保留现有局部分支，不为此重构所有用途。
- Spec轴独立公开配对：2 passed、2 failed，12.03秒，工件`runtime/16-spec-review-probe.py/.xml/.log`。以下两个P2已由主控核实并交原owner原范围返修；首轮绿不能覆盖这两个失败。

## 必须闭合的两个P2

1. SCRM能力GET回包期间，正常`/api/events`已接受新的`catalog.changed`，该合成货盘同时撤空，但旧跟进仍POST 11029并宣称本群有3台。问题属于本地已知的新来源未处理，不是要求跨全部远端的原子快照；纯本地末核和相关pending保护须阻断旧文案，保留不变更的正常阳性及其它群独立工作。当前`_local_state`遗漏最新已接受货盘/相关待处理批次，`_current`未据此拒发。
2. 自动用途`ENABLED=false`且`KEY_FILE`是缺失路径时，正常回调已落SCRM outbox，但`deliver_once`被新增`_reject_automatic_followup_key`的`FileNotFoundError`中断。新用途关闭或自身凭据不可用不能拖停独立入站；可用密钥的内容/路径双向碰撞仍须拒绝，新用途自身继续fail closed。

返修不扩24旧测试、不恢复Orca、不放宽06图片边界。下一步固定新产品，独立复验原四个配对、新永久回归、标准full关键接缝和同产品headless页面，再核测试/说明增量，串行集成并push精确读回后才释放完整票锁。

## 第二固定候选与独立复验

主控逐12路径blob核对作者冻结清单并提交`ecb4863528bc0907c0be1744df4ab1dd84d1ea12`，直属父为6ec。23文件完整差异及干净状态已核，Node两份语法和diff检查通过。

- 主控最终候选专项：新SCRM、标准full/connected、普通业务/时钟及页面共168 passed，228.50秒，0 failed/errors/skipped；`runtime/connectivity-acceptance/16-sol-final-ecb.xml/.log`。其中实际headless Chrome用例13.57秒，正常策略→合成callback/outbox→真实11029→no_response→页面直接恢复、新起点、原动作与有限回执、防重均实际执行。
- 主控受影响鉴权和01/02/04/12白名单接缝37 passed，57.13秒，0 failed/errors/skipped；`runtime/connectivity-acceptance/16-sol-seams-ecb.xml/.log`。不与上项累计为跨版本结果，也不将CI豁免算通过。
- Spec独立原四配对4 passed、10.07秒，另白名单撤开与新合法来源2 passed、11.31秒；原两P2已闭合。Standards最终增量0硬违反，无新增实质判断项，首可选P3保留。报告`runtime/16-{spec,standards}-final-review.md`。

Spec继续公开核实出新增P2：末次route读取期间，另一个授权群通过正常bridge controls成功暂停（200）后，当前群合法跟进被`automatic_followup_control_changed`永久blocked；未暂停对照submitted。`runtime/16-spec-final-epoch-probe.py`及`16-spec-final-other-group-control-confirmed.xml/.log`为1 passed/1 failed、8.54秒。首轮探针目标群未进目录、没有实际成功pause，属于无效夹具，独立保留、不充当问题证据。

根因为本地基线比较包含全部management controls与全白名单实体；首次基线贯穿后，无关群变更被错误当作本动作变化。已交原owner在原锁内最小改为相关global/account/group controls及当前route的selection/epoch纯本地投影，保留相关pending/末核及相关群撤权拒发。新增公开成对回归后再固定提交、复验；ecb仍未接受、集成或释放16锁，19票代码与7票整票关闭不变。
