06：商品帖夹带引流独立配置与同帖多违规合并闭环

你是本批Terra执行者，唯一Sol已确定需求和最小方法。只实施本单，不派其他Worker，不改默认Codex的model／effort／provider或全局用户配置。涉及扩大路径、改变产品语义、外部取数或旧安全断言的决定，先向本次Sol报告，不自行放宽。

## 准确起点与唯一交付

- 正式仓库 `reterwang/12081208`，repo ID `1478760815`；保留原origin `https://github.com/reterwang/automated-group-operations.git`。唯一PR <https://github.com/reterwang/12081208/pull/13>，总分支为 `codex/group-reply-configuration-01-03`，仅Sol更新。
- 唯一允许基线为完整 **`b4fbeba2218ccf6a829ebb5c5d90dde732ba54ce`**，不是移动main、分支名或GitHub合成merge ref。它已包含01–04、05原交付及最小安全返工5171；直接父为 `c9633c43af58db98cfb2869bcac734462f0420c9` 与 `5171ada6ab0ec7b7d5413731a70a2c5c0b3d974a`，树为 `09217f8bb1d186d55a69b7f1d629b718c97ddc1a`。写入前核对自己的机器、HEAD及干净状态，不符即停，不从控制机未提交文件拼补。
- Sol已独立核实此准确head的总分支push [48122956906](https://github.com/reterwang/12081208/actions/runs/48122956906) completed/success，并读取四job及完整ZIP：Ubuntu／Windows workbench各949 passed，core各1356 passed／1 skipped，0 failed／0 cancelled；完整四根及矩阵保持。core各一skip按准确源码／环境判断为未设AUTOLOOP_TEST_REPO的真实队列条件，-q仅给汇总，不算已执行。准确head无pull_request run，PR open／未merged且与实时main `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80` 冲突；不修main冲突、不换基线或代算旧merge ref。
- asus16自身合法后台已核实完整b4fbeba可无交互获取、登记目录干净、独立交付分支dry-run push可用，固定Python／Node／依赖及默认Codex实际调用通过；这不代替你开工后的自身复核。由Orca创建新独立顶层工作树，setup skip。05整单写锁已由Sol释放，仅本单获得配置／UI／巡检／协议共享写锁，其他机器不得并行写。
- 完整读取 `.scratch/group-reply-configuration/issues/06-promotion-and-merged-remediation.md`、`.scratch/group-reply-configuration/spec.md`、`.scratch/group-reply-configuration/reply-plan-contract.md`。本派单及continuation-plan最新确认覆盖原“候选laptop32／本轮不派／下游未启动”等历史时点。以准确基线中已包含05扩展的合同为保留基础，不能拿旧控制文档覆盖05首查安全修复、旧指纹或渲染语义。
- 独立分支 `codex/group-reply-06-promotion` 提交、自测、非force推送供Sol按完整SHA取得；不开另一个PR、不推总分支、不合main、不部署。本单的worker_done不是Sol签收，不能自行开始07。

## 最小工程方法和完整行为

1. **只补S04与S03／S04合并。** 在现有配置实体注册 `publication_unrelated_promotion`，S03与S04各有独立引用／艾特开关、正文、通用／精确四维单群覆盖、变量及来源／版本，API／UI保存、恢复继承、预览和实际消费一致。复用已有角色／CSRF／审计／双版本CAS及草稿冲突保护，不建新配置库／替换器／权限／发送器。普通@及变量内花括号仍一次纯文字，可信名称缺失不能用ID或回调昵称代替。
2. **从提前return改为明确多命中证据。** `GroupPostingCompliance._judge`目前命中商品夹带引流立即返回，漏掉同帖缺链接。让同帖分别保存S03／S04已确认的判据及证据，不因先命中引流跳过链接检查；继续复用publication.check的可信判据。未知链接／字段不足不能升级成确定缺链接；夹带引流与独立广告是不同范围。本单不改分类器正常交流范围，不实施07的认领语境或08的独立广告语义。
3. **一原帖一身份／一次计数。** 沿用 `posting_record[event_id]`、`posting-issue:<event_id>`、`posting-reminder:<event_id>`；同一记录保存全部明确命中及证据，不按reason新建第二条记录／动作／计数。同帖一次违规计数，重复入站、刷新、重启及未来补艾特不增加；新原消息另计。全关或正文无效仍保留判定、后台事项及计数，确认违规帖始终不进入正常货源／推荐；不能让发送状态反写业务事实。
4. **入站逐场景冻结，判定后只选用冻结内容。** 当前stage只冻S03，reply_context违规类型写死S03，_check只给S03挂plan，必须一起补接。入站冻结所需场景的有效开关、来源、版本、变量／可信系统数据及正文；各自 `{违规类型}` 为当前场景，不把多命中名称塞给单一模板。判定后从同次冻结集合选择命中项再合并，不能重新读最新配置。保存只影响后续新事件，旧queued／unknown、M01／M02及历史单reason保持原快照、不补发或重渲染。
5. **按S03→S04稳定合并两份最终正文。** 先对各场景继承和启用段调用共享渲染器，再分别合并启用的引用文字及艾特文字，使用单个换行分隔非空片段并把分隔计入限制。不按类型各发一轮；每条原帖最多一次原生引用、同人最多一次原生艾特。关闭段不渲染、不提交，保留备用值；仅艾特不依赖主动关闭的引用。任一命中场景的启用段缺值／非法／空白，或任一最终合并正文超2000字／不可显示，整组禁止提交，读回具体场景／字段／缺项；业务事实保留。不能只校验各片段就绕过合并长度限制。
6. **显式保持legacy兼容。** 当前native及action_view以 `any(config_versions.values())` 选择legacy路径，不能让版本0的有效合并计划落回固定正文，亦不能用嵌套版本对象的真值误判。最小地明确新合并计划与旧计划的识别，保留既有全零S03路径、原S04固定行为和既有授权；不能把版本0一律当关闭。关闭S03不能连带关闭S04，新增配置能力不自动扩大外发，不在GET时迁移旧库或改既有启停值。旧形状请求／原持久动作仍用原语义；新计划元数据与各场景版本在读回中保留。
7. **普通native与实际Local→SCRM分别验。** 普通 `WeComGroupOutbound` 继续用原动作键加 `:quote/:mention` 的分段账本；实际 `LocalPostingRemediation` 必须消费合并计划并让真实 `WeComTestPostingCorrectionExecutor`接受S04配置形状，目前只白名单S03。优先复用现有reason及双段字段表达最终正文，不新造通道；确需新增请求字段先报告Sol。保留旧请求形状、指纹及持久结果，新字段进入新请求指纹。每段提交前仍独立核验原路由、原帖、原作者、租约、客户端、时效和暂停等；不能通过改sender或正文绕过身份。
8. **持久回执和前端读回。** record／action／state／详情显示全部明确证据、稳定合并顺序、各场景来源／版本、最终两份正文、原帖／原作者以及各段独立结果；关闭段显示配置关闭而非未知。引用失败／unknown停止艾特，仅原同次有限echo精确核实允许继续；只读inspect及刷新不续发。submitted、本机echo、收件可见严格分开，不能把HTTP200或离线替身算送达。保留S01／S02库存声明门禁、首查资格及S03已有配置／变量行为。

## 允许路径与停止条件

- 必要生产接缝：`middle_platform/posting_compliance.py`、`middle_platform/wecom_reply_configuration.py`、`middle_platform/web/workbench/admin.js`、`middle_platform/web/workbench/app.js`、`.scratch/workbench-main-switch/local_posting_remediation.py`、`integrations/scrm106/scrm_wecom_test_quote.py`。
- 确有本单因果时可作最小接缝：`middle_platform/wecom_reply_template.py`、`middle_platform/wecom_group_outbound.py`、`middle_platform/workbench_runtime.py`、`middle_platform/workbench_api.py`、`middle_platform/workbench_bridge.py`、`middle_platform/workbench_remote.py`、`middle_platform/business.py`、`middle_platform/group_product_posts.py`，以及 `.scratch/workbench-main-switch/local_reply_backend.py`、`.scratch/workbench-main-switch/main_backend.py` 和既有页面样式。优先原样复用，不能顺便重构首查／资格／业务路径。
- 对应 `tests/` 及两scratch目录内现有测试、06工单准确交付Comments、共享合同的06增量可改。独立脚本保留近顶部USER_CONFIG与CLI覆盖。不改其他工单／协调计划／CI工作流或测试根，不持久改Git／模型／用户配置；Sol负责全局状态。
- 已确知冲突的旧测试允许最小调整：`tests/test_scrm_wecom_test_correction.py::test_configured_correction_rejects_invalid_segments_and_other_scenarios` 中仅S04 reason拒绝参数应改为拒绝确实未知reason，并新增S04成功行为；其余坏形状、控制字符、长度、类型、原作者及零非法调用断言保持。`.scratch/workbench-main-switch/test_reply_configuration_flow.py::test_s03_configuration_does_not_disable_or_rewrite_s04_product_promotion` 的“没有reply_plan”旧实现断言可更新为新冻结／来源形状，但必须保留S03关闭不影响S04既有有效行为和真实两段／目标断言。其他旧断言若确实与批准06范围冲突，修改前报告最小因果，不删门禁或搬走原场景断言。
- 超出上述路径、旧合同冲突、新外部数据／凭据需求、机器／身份／权限不符时停在该决策处报告，不换机器／身份／模型，不自动降级。不得启动工作台／SCRM／定时器、操作真实业务数据或真实群开关。07／08／其他类型／13人工补艾特仍未授权给本单；14只做最终组合验收，不能替本单补线。

## 工具及必须运行的离线验收

asus16自身已核实Python `C:/Users/Administrator/AppData/Local/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe` 为3.12.13，requirements-dev固定版本匹配且pip check通过；Node `C:/Users/Administrator/AppData/Local/OrcaDevTools/node-v24.22.3-win-x64/node.exe` 为24.22.3。使用这些绝对路径，只在测试进程临时前置Node PATH，不用默认Python3.13／Node20，不安装新全局依赖。默认Codex0.172.0实际只读调用返回READY／exit0；OpenAI login status未登录不代表默认provider不可用，不因此改provider或拷贝凭据。

先补纵向行为回归，再完整运行三组及必要专项；以下文件和两目录均已在准确基线核实存在，不删除或静默缩减范围：

```text
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_workbench_wecom_group_replies.py tests/test_configured_patrol_outbound.py tests/test_workbench_posting_counts_ui.py --tb=short -ra
python -m pytest -q tests/test_posting_publication.py tests/test_group_posting_compliance.py tests/test_trade_group_patrol.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_purchase_quote_mention.py --tb=short -ra
python -m pytest -q .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
```

新增至少验证：S03／S04独立保存与继承／变量、各自四组合及跨类型混合组合；入站冻结后热保存不改旧计划；双命中明确证据／稳定次序／一次计数／原帖目标；未知链接不升级；全关仍后台及货源隔离；任一启用成分无效整组不发、关闭缺值不误阻；合并后超长；全零legacy及旧S04／旧指纹兼容；unknown停后段与重启不续发；权限／冲突和台账UI读回。

**不能只用手写回执替身。** 既有scratch配置流目前手写协议回执，本单须另用合成SQLite／原帖／机器授权／事件、真实Local装配及真实SCRM执行器，仅在最底层原生命令处禁网替身，贯通配置API→入站→多判据→合并计划→真实协议执行→持久结果→state／详情／UI；普通native分段账本也须独立贯通。不得读取真实货盘、聊天、工作簿、运行库或凭据；不实际发送。

05已保留echo真实时钟失败历史，当前基线两个受控时钟测试及50ms／1ms生产期限不变；不要改旧echo测试或生产期限。发现测试失败保留实际结果，不能删除断言／缩覆盖换全绿。最终源码调整后重新完整跑三组，不以最后小专项代算最终完整验收。

## 提交与回报

独立分支自测后保留准确基线祖先，非force推送并ls-remote／按完整SHA获取核对可取，结束干净。若本机没有Git作者元数据，本次可仅用单命令 `git -c user.name="Orca Worker asus16" -c user.email="orca-worker-asus16@users.noreply.invalid" commit -F <本机UTF-8说明文件>` 使用透明Worker元数据，不写永久配置，不更换Git远端认证。

按本次Task／Dispatch回报worker_done：实际机器和用户、实际Run／Task／Dispatch、基线与完整交付SHA、分支和远端可取性、精确文件差量、实际命令和各组passed／failed／skipped／cancelled、未接入／未验项及未触碰运行实例。只读核对／离线全绿不等于Sol签收或收件人可见；Sol独立验收、接回同一PR并核新准确head完整CI后才释放下单。禁止合main、部署、重启、真群外发与历史补发。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
