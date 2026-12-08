10最小返工：最终业务复核拒绝必须清除旧qualified正向结论

你继续原10的Terra角色，只修本单独立验收发现的资格读回问题。保持默认Codex，不改model／effort／provider，不派其他Worker。原Task task_40c53ced0d51／Dispatch ctx_96a483c7a3ad是本跟进来源；新实际Task／Dispatch按Orca本次回执记录，Sol协调Run run_d892ced028a8、asus16原Worker实际Run run_e9a05746c0a5分开。

## 准确基线与安全边界

- 仓库canonical reterwang/12081208，保留原origin及登记；复用你原10独立工作树，不新建或清理工作树。写前核对完整HEAD为 `85fe25872b707a8e03b5a78026aa4703fae9ebd7`、工作树干净、唯一父为完整 `ff68ba4d3e05fe1e922dbe31b9df85ef25c16df2`、tree `7bf30cbcfbc0fb46963d094e68cb3b49214fc6a2`，后台权限及固定工具链沿本机自身验证，不符停报。
- 原交付三组274／214／687通过及早期替身失败保留，不追写成Sol已签收；原总分支／唯一PR #13仍完整ff68ba4，原85fe尚未集成。本单共享写锁继续独占，不能开始09／11或其他场景。
- 仅在原独立交付分支 `codex/group-reply-10-new-seller` 增加返工提交，保留完整85fe直接父／历史，非force推送；不更新总分支／PR／main，不合并、部署、重启、启用真实能力、触碰运行实例／真实数据、外发或历史补发。
- 沿用仅提交进程获准的透明元数据 `git -c user.name="Orca Worker asus16" -c user.email="orca-worker-asus16@users.noreply.invalid" commit -F <本机UTF-8说明文件>`，不写永久配置／环境、不换远端认证或借用自然人身份。

## 确证问题与最小方法

`middle_platform/wecom_new_seller.py` 的 `_evaluate` 在初次完整资格通过时写入 `qualified=True`，但之后 `_prepare` 的最终业务复核若读到已核实首单、覆盖失效、待处理认领、商品不再可推荐等拒绝事实，返回的新facts未明确覆盖qualified。`_prepare` 使用 `{**row, **facts}`合并，沿用旧True；snapshot／state保留True，admin.js据此错误显示“满足业务资格”。发送拦截本身有效，但读回不实。

Sol已在准确干净85fe隔离树以禁网合成数据独立复现三种末次变化（首单已发货、订单覆盖不全、off_shelf）：三例均0发送且reason正确，但qualified仍True，断言三例全失败，20.21秒。探针仅在Sol临时目录，未改仓库；你自行在本机既有测试内新增行为回归，不引用或复制Sol临时路径。原交付三组完整Sol回归正在同一不变快照运行，结果会另列，不代算新返工后的验收。

采用最小、清晰、完整的资格事实更新：每次评估都显式给出当前资格状态，业务资格尚未核过／最终证据拒绝／证据异常／历史缺计划等不能继承旧True；只有本次完整业务资格已通过才True。不要只在UI隐藏标签或按reason字符串打补丁。保留原业务证据与正向事实：若业务资格已通过、仅配置全关或启用段无效，资格仍可True，机会不耗、该旧帖不重试。发送门禁、完整资格／最后重验、父子机会、绝对期限、入站冻结、SCRM及隐私／权限均不改变。

## 允许路径

- 生产仅 `middle_platform/wecom_new_seller.py` 的资格事实初始化／最终合并最小修正。
- `tests/test_workbench_wecom_new_seller.py`、`.scratch/workbench-main-switch/test_local_reply_backend.py` 的相应合成行为回归，必要时在既有Node UI测试中对实际否例投影加断言。
- `.scratch/group-reply-configuration/issues/10-new-seller-reply.md` 仅追加Comments，记录缺陷、最小修正、最终完整命令／计数与初轮失败事实。
- 不改其他路径、合同、生产期限、echo测试、旧安全断言、CI、requirements、部署或状态计划；若确有必需扩大先报路径和因果。

## 完整验证与交付

新增最小行为回归至少证明：完整初次资格通过并占位后，在最终prepare出现已确认首单、覆盖不全／过期、商品不可推荐和pending claim时，零发送且当前qualified不为True，reason／首单证据／gaps如实保留；native与actual Local runner均有覆盖。证据异常不能残留True。必要state／授权规则／现有Node UI不得再显示正向资格标签。已有配置全关／无效但业务资格通过的True和不耗机会断言保留，旧记录不重渲染或补发。

最终源码完整运行原三组，不减路径／覆盖：

```text
python -m pytest -q tests/test_workbench_wecom_new_seller.py tests/test_workbench_wecom_group_rules.py tests/test_workbench_wecom_group_replies.py tests/test_workbench_wecom_group_arrival_push.py tests/test_workbench_connectivity_reply_text.py tests/test_workbench_group_product_evidence.py tests/test_workbench_group_product_posts.py tests/test_trade_business.py tests/test_group_posting_compliance.py --tb=short -ra
python -m pytest -q tests/test_wecom_reply_configuration.py tests/test_workbench_reply_configuration.py tests/test_workbench_reply_configuration_ui.py tests/test_configured_patrol_outbound.py tests/test_workbench_posting_counts_ui.py tests/test_workbench_remote.py --tb=short -ra
python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_wecom_test_purchase_quote.py tests/test_wecom_purchase_quote_mention.py tests/test_scrm_wecom_test_correction.py tests/test_scrm_quote_echo_sequence.py tests/test_scrm_local_test_quote.py .scratch/workbench-main-switch .scratch/local-excel-mock-data --tb=short -ra
node --check middle_platform/web/workbench/admin.js
node --check middle_platform/web/workbench/app.js
git diff --check
git diff HEAD^ HEAD --check
```

使用原已核实Python3.12.13／Node24.22.3绝对路径或仅测试进程PATH，不安装／更改全局依赖。回报机器／用户／实际Run／新Task／Dispatch、准确父子完整SHA、精确差量、原独立分支ls-remote及完整SHA无引用fetch、干净状态、三组passed／failed／skipped／cancelled及最后改动后完整重跑事实。保留真实reader默认None、Local及SCRM能力默认关闭、真实收件／已读／上线未验。按本跟进Orca指引worker_done；Sol独立签收、唯一PR接回及新准确完整CI／执行机自身可取性通过后才释放下一单。

Placement: asus16 (environment 0f09929b-c61d-46a6-aaac-4068bf64518a), the user named it.
