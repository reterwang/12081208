04 后续：稳定异步 echo 等待测试，解除准确集成 head 的 CI 阻塞

你仍是本批 laptop32 的 Terra 执行者。此派单是原04跟进链的最小返工，覆盖上一只读任务的“不得写源码”限制，但仅授权下述一个测试文件内的两个函数；不是05开工，不改产品范围或全局模型／provider／effort，不派其他Worker。

## 已核实事实与准确起点

- 仓库为 `reterwang/12081208`，保留原origin `https://github.com/reterwang/automated-group-operations.git`；唯一PR为 <https://github.com/reterwang/12081208/pull/13>，总分支 `codex/group-reply-configuration-01-03` 仅由Sol写入。
- 本机协调Run为 `run_d892ced028a8`；原04交付为 `374f87abe471bf1adae864f7b39e1514f1e82171`，原Dispatch `ctx_df422e0f2a6d`，上一只读跟进Dispatch `ctx_5028738f8a57`。本次新Task／Dispatch以实际Orca回执为准，远端server Run如不同须分别记录。
- 唯一返工基线为完整 `d17ab3159c3dafeb1777edf5cf2b0a0a06259243`；其中已包含04和全部已发布协调文档。main仍为 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`，不合入、不换基线、不处理PR主线冲突。
- Sol已用自身合法身份独立读取准确head的push CI <https://github.com/reterwang/12081208/actions/runs/48083715198> 及完整日志：Ubuntu workbench 921 passed；Ubuntu core 1328 passed、1 failed、1 skipped；Windows workbench 921 passed；Windows core 1329 passed、1 skipped；四片均0 cancelled。唯一失败为 `tests/test_scrm_quote_echo_sequence.py::test_authorization_change_during_echo_wait_prevents_the_mention[lease]`，sleep发生但得到unknown而非partial。两片core的skip为未设置 `AUTOLOOP_TEST_REPO` 的真实队列集成条件，不是本次返工目标。
- 此测试只替换sleep，没有控制monotonic。同步SQLite回调写入耗时可能超过测试设定的50ms，导致实际确认期限已过；生产代码保守返回unknown并不续发是正确行为。准确旧基线 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2` 同样复现，临时受控时钟诊断通过。保留旧失败记录，不能追改成Sol独立339全过。

## 工作树与Git边界

1. 仅使用你已有的Orca独立工作树 `C:/Users/admin/orca/workspaces/automated-group-operations/moonjelly`。先核实机器、自身身份、HEAD仍为原交付、干净状态、原独立分支 `codex/system-fields-variables-s03` 和合法后台Git。若不符即停止报告，不reset／clean／switch，不覆盖任何未提交工作。
2. 用机器自己的合法凭据无交互核实总分支及 `refs/pull/13/head` 均为完整d17对象；允许 `fetch --no-tags --no-write-fetch-head origin d17ab3159c3dafeb1777edf5cf2b0a0a06259243`，核实原交付是其祖先。仅在以上条件满足时，明确授权现有独立源分支执行 `git merge --ff-only d17ab3159c3dafeb1777edf5cf2b0a0a06259243`，将本任务起点快进到准确d17，不创建第二个工作树或分支。快进后再次核实HEAD和干净状态；不能快进就停止。
3. 本次仅新增一个返工提交，父提交必须为完整d17；差量只含下述测试文件。自测后可常规非force推送原独立源分支供Sol获取，不能推送总PR分支、不能创建或写任何PR、不能更新main或Git持久配置。缺作者配置时沿用原交付的单次命令身份，不更改全局用户配置。报告完整SHA、实际差量和ls-remote／按完整SHA获取证据。

## 唯一允许改动

仅 `tests/test_scrm_quote_echo_sequence.py` 的以下两个测试函数内局部时钟与sleep替身，不扩展到公共fixture或其他测试：

- `test_echo_arriving_during_the_bounded_wait_continues_without_requoting`，1例。
- `test_authorization_change_during_echo_wait_prevents_the_mention`，保留lease／client两个参数，2例。

按相邻既有受控期限测试的模式，在每个函数内使用独立模拟单调时间，局部monotonic补丁读取该时间；sleep替身接收seconds并在每次调用时推进相应时间，然后保留现有真实echo持久化和授权变化操作。推进必须在“echo尚不存在”条件之外，不能返回常量时间或只首次推进，避免缺少echo时无限循环。保留 `ECHO_WAIT_SECONDS=0.05`、`ECHO_POLL_SECONDS=0.001`，不要用扩大预算掩盖时序。

不能mock `_confirm_quote`、`_local_echo`、数据库查询、回执或发送结果。必须保留opaque同步响应、sleep调用、真实回调写库、本地echo证据、submitted／partial、quote submitted、mention blocked与命令序列的全部原有断言；授权撤销仍发生在sleep替身内部，不能提前。可加非脆弱断言证明模拟时间确有推进且及时确认没有越过预算，不通过删断言、标skip／xfail或减少参数让CI变绿。

现有 `test_missing_echo_exits_at_the_configured_deadline_without_real_sleep`、`test_echo_first_observed_after_the_deadline_cannot_continue`、`test_attempt_token_change_during_wait_preserves_the_new_owner_without_mention` 已受控，原样保留。其他零等待、同步响应、锁库和历史echo测试不改。生产代码、期限、unknown保护、CI工作流和测试根均不得改变。工单Comments、合同和协调文档由Sol记录，本次不要修改。

## 验收与交付

沿用已核实Python 3.12.13绝对路径 `C:/Users/admin/AppData/Local/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe`，不误用默认3.13，不安装新依赖。仅临时／合成数据库和离线协议替身，不读取真实业务数据、不启动任何服务。

1. 完整运行 `python -m pytest -q tests/test_scrm_quote_echo_sequence.py --tb=short -ra`，包含所有独立deadline／late-echo／attempt／unknown边界。
2. 分别以全新pytest进程运行目标3例，共5轮：`python -m pytest -q tests/test_scrm_quote_echo_sequence.py -k "echo_arriving_during_the_bounded_wait or authorization_change_during_echo_wait" --tb=short -ra`。逐轮报告passed／failed／skipped／cancelled和deselected，不把定向重复计作新增覆盖。
3. 完整运行 `python -m pytest -q tests/test_scrm_wecom_test_correction.py tests/test_wecom_test_purchase_quote.py --tb=short -ra`，保持真实SCRM正文契约和组合发送边界。
4. `git diff --check`、提交后的 `git diff HEAD^ HEAD --check`，以及准确d17到交付的name-status／统计；只能有允许的一个测试文件。失败如实报告，不自行扩大范围或重跑／取消GitHub工作流。

此处定向返工不替代完整CI。Sol在独立验收后接回唯一PR，重新核对准确head的Ubuntu／Windows × workbench／core和完整四根 `tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data`，门槛通过才释放05。你不开始05，不等待未来业务工单，不合main、不部署、不重启、不真群外发或历史补发。

最后按本次实际Task／Dispatch报告worker_done，给真实执行机、Run、完整基线／交付SHA、原分支可取性、单文件差量、实际命令与计数、未验项及未触碰运行实例的事实。Git／身份／基线／脏目录／允许范围不符即停止报告，不更换身份、机器或终端绕过。

Placement: laptop32 (environment 125b28b5-44c1-402d-a8b1-90fc79ae363a), the user named it.
