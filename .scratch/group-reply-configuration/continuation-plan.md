# 群回复配置 04–14：已确认的持续执行安排

更新：2026-12-08；本文件记录用户最新确认，优先于同目录发布前快照中的候选分配和“本轮不派 04+”。

## 授权、唯一写入者与接棒

用户已确认在两台物理机完成 04–13，最后本机执行 14；每单验收后自动继续，不逐单再问是否开始。强阻塞单先挂起，继续具备前置且没有整单锁冲突的其他工单。未授权合入 main、部署、重启、真实群开关、真实外发或历史补发。

正式 Orca 受管主控成功接收本文件并核实自己的身份后，取得本批唯一派工、集成写入与验收职责；原 Desktop 主控冻结派工和 Git／PR 写入，只读观察，避免双主控。新主控先在本文件追加真实 session／terminal 和 Run 身份，再派工；未确认接收时不得声称已经转交或已启动。新主控仍承担 Sol 的需求、方法、排程和最终验收职责，不把 Worker 回报当作签收。

原 Desktop 聊天能连接 Orca，但没有自己的 Orca caller；普通辅助终端已验证 `run-current` 可返回空 Run，仍不具备已注册 Agent 的自动唤醒身份。本次使用官方 `orca agent launch` 建立真正的受管 Codex 主控，不借旧终端句柄，不伪造 `--from`，不修改模型默认值。新主控只能使用自己的身份；若仍缺失，停止远派并记录具体回执，不重复新建主控。

## 已验收起点与唯一 PR

- 仓库当前 canonical：`https://github.com/reterwang/12081208`，repo ID `1478760815`；原 `origin` URL `https://github.com/reterwang/automated-group-operations.git` 仍指向同一仓库，不改登记和 remote。
- Orca project ID 沿用 `github:reterwang/automated-group-operations`。
- 唯一集成 PR：<https://github.com/reterwang/12081208/pull/13>，本次重新读回为 open、未 merged。
- 首单准确基线：`b732b04d94b4e56e8e2f8200a9d6d83496c604f2`，分支 `codex/group-reply-configuration-01-03`；本次读回本机 HEAD 和 PR API head 一致。
- 01–03 已由 Sol 离线签收；上述准确 head 的 PR run `48049407518`、push run `48049400351` 均成功，8 个 checks 全 success；每个平台 `2235 passed, 1 skipped, 0 failed`。唯一 skip 是未设置 `AUTOLOOP_TEST_REPO` 的真实上游集成，不冒充已执行。
- main 曾合入另一个 PR #12；不能因其移动或 PR 显示不可合并而擅自换基线、合入 main、混入另一项目成果。本批按用户明确授权从已验收 PR head 接棒。真正交付／最终集成时如发现冲突，单列问题并审查精确差量。
- 控制工作树：当前文件所在仓库。原 Desktop 脏目录及运行数据保持不动，禁止 reset、clean、switch、复制脏目录或批量 add。
- 当前控制工作树新增的本文件及 dispatch 文件是已授权的协调文档，尚未提交；不能同步成 Worker 源码。Worker 使用已发布准确对象和自足派单。Sol 后续可将协调文档按精确路径与验收成果一起提交。

## 确认的分配与顺序

| 顺序 | 执行位置 | 工单 |
| --- | --- | --- |
| 1 | laptop32 | 04 → 05 |
| 2 | asus16 | 06 → 07 → 08 → 10 |
| 3 | laptop32 | 09 → 11 → 12 → 13 |
| 4 | 本机 Sol | 14 |

每台默认一个 Worker。配置解析、前端、API、运行装配、SCRM 合同等共享文件采用整单写锁；一整单验收释放前，另一机器只读准备／审查，不因工作树独立或修改不同函数而并行写。06／07／08 还共享 `posting_compliance.py`。不以共享文件串行伪造业务硬依赖。

业务硬依赖仍为：04–11、13 依赖 03；05 不硬依赖 04，09 与 11 互不硬依赖；12 必须等 09、11 都签收，且起点确实包含二者；14 依赖 04／05／06／07／08／10／12／13，传递包含 09／11。若 04 强阻塞，可从已验收 03 做固定正文的 05；变量的全场景组合留 14，但各单自身实际消费不能留到 14 才接线。

## 机器现场与开工预检

2026-12-08 21:17–21:22 +08:00 已刷新 host、setups、Agent 发现及 Worker 资源查询：

| 机器 | environment ID | 该机 repoId | 项目路径 |
| --- | --- | --- | --- |
| laptop32 | `125b28b5-44c1-402d-a8b1-90fc79ae363a` | `50442dbd-a55f-4999-978b-ed3bb769c1a2` | `C:/Users/admin/OrcaWorkspaces/automated-group-operations` |
| asus16 | `0f09929b-c61d-46a6-aaac-4068bf64518a` | `e085d02f-93c7-4f19-9a1f-d49b1c727ac7` | `C:/Users/Administrator/OrcaWorkspaces/automated-group-operations` |

两机 `kind=environment`、Git、`hostId=local`、`setupState=ready`，均发现 codex／claude，`terminal-state=active` 和 `release_unknown` 查询均为空。历史其他目标 retained／succeeded 记录不归本批所有，不恢复、关闭或借用。以上不是 Codex 登录、Git 后台权限、精确对象或依赖已通过的证明。

受管主控依当前 Orca 帮助在机器自身执行上下文核实：后台 Git 可读正式远端并获取上述准确 SHA、干净登记目录、Python 3.12、Node 24、`requirements-dev.txt` 依赖、Agent 实际认证。优先复用机器自身已有合法凭据；不复制本机凭据，浏览器登录不作证明；`codex login status` 与自定义 provider 可用性要分开判断。不安装／更改全局模型或用户配置来绕过门槛。

预检可以用官方受管后台命令终端，不启动业务工作台、不运行 setup、不碰在用 SCRM。获准拉取只取本次精确 SHA，不自动更新 main 或改现有工作树。开发工作树只能由 Orca 创建，默认 `new-top-level`、`setup skip`。

## Run、派单与回执

1. 首先读取当前安装的 Orca orchestration 指引和 placement reference；用新主控自己的 `orca status --environment local --json`、`run-current` 核实身份。已有相同目标 Run 则复用；本次 Desktop 只读 run-list 未找到群回复配置目标，没有创建 Run／Task／Dispatch。
2. 同一目标使用一个本机 Run，记录真实 ID。`--environment local` 固定 Run 归属，`--on` 只选择上述配对 environment，不用同名 SSH 行。
3. 工单 04 使用 [自足派单](dispatches/04-template-variables.md)。先核实派单基线仍为已验收完整 SHA、目标机可解析，再 `worker-start --environment local --run <实际ID> --on <laptop32环境> --worktree new-top-level --repo id:<laptop32 repoId> --base-branch <完整SHA> --agent codex --setup skip --spec-file <本机派单绝对路径> --json --full`。Agent 沿用 Codex 默认，不传 model／effort。
4. 后续派单根据对应正式工单动态生成自足 spec，写入本次已验收完整 SHA、允许路径、禁区、测试和停止条件；不能预填未来未知 SHA，也不能只说“使用最新 PR”。
5. Worker 可在独立 `codex/` 分支提交并推送供 Sol 获取，不能更新总 PR 分支、开第二个总 PR、合 main 或部署。若需要临时审查链接，由 Sol 决定并保持用户唯一 PR 策略；通常用分支／commit 直接交付。
6. 收到 `worker_done` 后，Sol 独立核对实际 commit、base ancestry、diff 和允许范围、测试／CI及缺口，必要时返工交回原 Dispatch。测试成功不等于真群送达。随后唯一写入者将已签收差量接回 PR #13，保留历史提交、不 force push；核对新的完整 SHA、前置和所需 CI后再释放下一单。
7. 不后台循环消费 `check`；遵循 Orca 唤醒和当前指引。回执不清按原 Dispatch／request ID 恢复，不换 ID、机器或新 Worker 盲派。某单确实阻塞则记录并重新计算可执行项，不能越过真实硬依赖或写锁。

## 全批验收底线

- 每单都包括配置 → 实际消费者装配 → 协议替身 → 持久回执 → 前端读回，禁止只交模块或预览。
- 变量先继承再校验；任一已开启段缺值／无效，整次两段都不发，后台识别、违规／业务台账照常；关闭段缺值不误阻其他段。
- 固定文字与占位符共用渲染器。系统字段只取可信原消息和精确路由档案；不得把 ID 或示例名当作已查得名称，不新增外部取数。
- 09 分别核验卖家原帖作者与原求购者，不能通过改 sender 字段绕过作者核验。
- 12 用真实已有资格裁决同次变化；不为构造重叠放宽 11 的资格，不重复占额度。
- 13 仅在引用已经核实成功且艾特明确未发送时人工补原艾特；unknown、超时、500、accepted 都不解锁，不重发引用，保留原快照；历史 M01／M02 不因本单上线而补发。
- 14 在本机做离线总验收和逐场景真群前置卡。完整回归保持当前 CI 四个测试根与 Ubuntu／Windows × workbench／core 矩阵，不删覆盖。T18 真群仍待另行授权与真人输入，不以离线替身冒充验收。

## 记录位置与接手时要更新的旧快照

`execution-record.md`、`orca-plan.md`、`ticket-plan.md`、`reply-plan-contract.md` 和 spec 尾部仍保留发布前事实；本文件已经明确其时点。实际开始后由唯一新主控回写当前授权、机器分配、PR／准确 head／CI和每单 Execution status，保留历史 Comments，不把历史“本轮不派”当现行禁令。不改已确认产品需求或重复开发 01–03。

发布前历史快照：01–03 已验收／CI通过；04–14 未开始。当时没有本批 Run／Task／Dispatch，不填虚构 ID。受管主控接收和 Worker 真正开工后的更新如下。

## 2026-12-08 21:31 +08:00：受管 Sol 接棒记录

- 本批唯一新主控为本机 Orca Codex chat，真实 caller 为 `orca_session_id:6d208fd2-07a4-4023-af74-a78e6241c7e5`；`orca status --environment local --json` 返回 `live: true`，`orca agent show` 核实 `kind: chat`、`agent: codex`、`hostId: local`，工作树为当前控制工作树。chat 无 terminal handle，不借用其他终端。
- 本机 runtime ID 为 `c62215ea-4158-474e-b796-2a641457e905`，Codex thread 为 `01a255d8-afea-76e0-a1ee-936150c02959`，Orca CLI 为 `1.4.295`。未传 model／effort，未更改模型或用户配置。
- 接棒前 `run-current` 返回 `runId: null`；完整 `run-list` 未发现本目标，现已成功创建 `run_d892ced028a8`。创建回执 request ID 为 `6ceaed64-9cc6-4db0-a6e7-6e9ca1d20e17`，时间 `2026-12-08T13:31:50Z`。本 Run 只服务群回复配置 04–14，不接管其他 Run。
- 原 Desktop 主控按用户确认自此只读。本机起点仍为 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2`；六个既有协调文档改动完整保留，不 reset／clean／switch，不将未提交源码复制给 Worker，不因 main 移动而换基线。
- 已按交接补充把 04 自足派单中的 spec／合同改为明确的仓库相对完整路径；其他范围、测试、分配及授权边界不变。两机 environment／setups／Codex 发现已实时核对通过；后台 Git、准确对象、依赖及实际认证仍待受管命令预检，04 尚未派发，Task／Dispatch 尚无。

### 21:39 +08:00：两机后台预检完成

- `run-current --environment local` 已读回绑定 `run_d892ced028a8`；本批 `worker-list` 在派发前为空。04 派单中 15 个独立测试文件均存在，路径补充已只读复核。
- laptop32 实际后台身份为 `ZZ-20260807WMKK/admin`，登记目录干净；asus16 为 `ZZ-20241028SWYS/administrator`，登记目录干净。两机自身 `git -c credential.interactive=never ls-remote` 均读回 PR 分支 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2`，`fetch --no-tags --no-write-fetch-head origin <完整SHA>` 与对象解析通过；未改 main／remote／工作树。登记目录当前旧 HEAD 分别为 `92a657444858359a64521877bbc568fd2c048ba3`、`a7f25a624b28065c5ee8ef01d65775d2f6ef2874`，这不替代开发工作树的新准确 HEAD。
- 两机已有 `%LOCALAPPDATA%/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe` 均为 Python 3.12.13；Flask 3.1.2、gunicorn 23.0.0、Pillow 12.0.0、jsonschema 4.26.0、openpyxl 3.1.5、pytest 8.4.0、tzdata 2026.6 全部匹配，`pip check` 均返回 No broken requirements found。已有 `%LOCALAPPDATA%/OrcaDevTools/node-v24.22.3-win-x64/node.exe` 均验证为 Node 24.22.3。后台默认 Python 3.13.17、asus16 默认 Node 20.18.0 不能直接用于验收，使用已核实的绝对工具路径，不改全局配置。
- 两机 Codex CLI 均为 0.172.0。OpenAI `login status` 均为 Not logged in，但默认 provider 的只读 `codex exec --ephemeral` 实际调用均返回 READY、exit 0；默认 provider／model 原样保留，未指定 model／effort，未复制凭据。启动 Worker 后仍复核其自身上下文。
- 本次自建后台命令终端为 laptop32 `term_905b190c-b55b-439d-8471-1a178ef0387e`、asus16 `term_68a722a7-3e2c-4a37-bc8d-8e39ceecc79b`，仅用于预检，不作为主控 sender、不使用其他线程终端。首轮自动退出终端读回为空不算预检通过；第二轮保留终端取得完整输出。长命令曾触发 PSReadLine 渲染异常，后续仅在自建 shell 卸载该会话内的 PSReadLine 并用短命令取得证据，未改用户配置。
- 本机再次 `ls-remote` 核实 PR 分支仍为批准起点，main 为 `8f33868c8e575fbe4ebdfa99bdf3c34a4be73c80`；不换基线。04 现已满足派发前置，整单共享写锁仅授予待启动的 laptop32 04，asus16 暂无写入任务。

### 21:41 +08:00：04 已实际开工

- 本机 Run：`run_d892ced028a8`；工单 04 Task：`task_2945215c173b`；Dispatch：`ctx_df422e0f2a6d`；远端 server Run：`run_2e917e7d019c`。派发 request ID 为 `28bcb4af-bf45-4cd5-a27e-5f700a0fd9bd`，回执 `state=ready`、`turnStart=observed`，包含 `input_accepted`／`turn_started`，随后 `worker-show` 从 laptop32 读回同一 Dispatch 为 ready。
- 执行机为指定 laptop32 environment，Orca 创建独立顶层工作树 `C:/Users/admin/orca/workspaces/automated-group-operations/moonjelly`；Worker terminal 为 `term_6a2a01b5-a64d-4747-a7ad-1b30b88f4b3f`，只作为回执记录，后续只按 Dispatch 发信／读回，不操作其终端。
- `setup=skip` 生效；Agent 为 codex，requested/effective model／effort 均 null，沿用默认值。完整固定起点仍为 `b732b04d94b4e56e8e2f8200a9d6d83496c604f2`；04 独占整单共享写锁，05–14 均未开工。回执仅证明开工，未证明交付、测试通过或 Sol 签收。
- 按 Orca 指引等待其唤醒，不后台轮询／消费 check。接到回执后在原 Dispatch 独立审查／返工，签收差量、接回唯一 PR #13 并核实精确 head／CI后自动继续05及已确认顺序，不再次询问是否开始。合 main、部署、重启、真群外发和历史补发仍禁止。

### 22:33 +08:00：04 离线签收，正在接回唯一 PR

- `worker_done` 属于原 Task／Dispatch；Sol自行获取远端 `codex/system-fields-variables-s03`，完整交付为 `374f87abe471bf1adae864f7b39e1514f1e82171`，批准起点是其祖先，只有1个交付提交，17文件（新增1、修改16，+561/-75），路径均在04授权范围内。没有接入移动main。
- 本机由Orca创建准确快照验收工作树，setup skip、无业务服务；Python 3.12.13及独立临时venv、Node24。配置／流程100 passed，UI／local_patrol 34 passed；协议／巡检338 passed、1 failed、0 skipped、0 cancelled。失败为既有echo租约变化用例的50ms真实单调时钟期限，未涉04改动的子类校验；普通复跑仍失败。只读探针记录交付提交61.096ms，准确旧起点也有53.029ms并同样失败；旧起点普通单项另有1 passed。临时进程受控时钟诊断1 passed，明确不当成未修改测试的正式复跑。没有放宽生产期限、unknown保护或修改该旧测试，完整失败事实见04 Comments。
- Sol另外核对两消费者、零版本兼容、可信名称与稳定目标、继承／备用值和旧快照；三轴只读复核无可证实P1/P2。真实SCRM普通花括号契约有独立回归；双JS及交付diff静态检查通过。交付SHA的完整CI run `48078391309` 为completed/success，Ubuntu／Windows × workbench／core四片全success，测试根与工作流未缩减。
- 04按其功能范围记为`accepted-offline`，但05仍未释放。控制工作树原六项协调改动与自足派单已按精确路径先保存为 `3dca9f2efdad2547d7de5e7d2ab452a5092a6a21`；随后保留原交付提交历史进行整合，唯一文档冲突为04 Comments，保留主控历史及Worker交付说明双方内容，不覆盖原修改。新集成完整head、远端可取性和必要CI尚待读回。
- 当前PR仍open、未merged；与已移动main的可合并性为dirty，不能据此换基线或合入main。04源分支CI成功不冒充待核的新集成head CI。05只读准备发现通用非test引用商品帖、Excel固定单引用两处既存差量，均须纳入05实际入口验收，而不是只验另一个样本入口。合main、部署、重启和真实／历史外发均未执行。
