# 本机工作台与 SCRM 适配

本目录保存单个已授权本机实例的适配工具。工作台继续使用固定提交的源码快照和已有数据目录；SCRM 负责原生入站及技术回执。配置文件决定目标实例，仓库中的脚本不携带在用实例的路径、身份或凭据。

## 结构

| 文件 | 职责 |
| --- | --- |
| `main_backend.py`、`prepare_runtime.py` | 核对源码、已有数据库、完整群路由及运行参数；提供保持业务队列暂停的基础后端。 |
| `local_admin_ui.py` | 在显式开启时，为指定回环地址上的同源页面导航建立本机管理员会话。 |
| `local_main_inbox.py`、`patch_scrm_release.py` | 检查本机 SCRM 注册信息并准备独立收件箱适配；不会凭空创建绑定或替换共享路由。 |
| `wecom_members.py` | 通过绑定实例的原生只读接口读取当前成员，核对账号、分页完整性和入群身份。 |
| `sample_inventory.py` | 校验 JSON 货盘指纹，按已审核角色及当前入群身份查询样本，并生成明确标注的样本求购结果。 |
| `local_reply_backend.py`、`configure_local_reply.py` | 为启动后的新求购提供专用机器引用回复；单独检查来源、启用状态、时间窗口和提交回执。 |
| `start_workbench.py`、`start_workbench.ps1` | 读取显式提供的私有部署配置，默认展示启动计划；另加启动参数才运行。 |
| `state_backup.py`、`verify_local_reply.py` | 备份、读取备份指纹及逐项核对本机就绪状态和原有数据保留情况。 |

## 身份与外发边界

隐式管理员身份仅由 `local_admin_ui.py` 的 `local_admin_auto_login_enabled=true` 显式启用。入口同时核对回环来源、配置的 Host/端口和同源导航；普通部署的登录、会话和 CSRF 规则继续生效。启用该功能意味着本机访问者能进入管理员页面，应由部署者在私有配置中明确选择。

SCRM 的本机免登录收件箱是独立的只读网页模式。它限制可读取的群路由及页面/API 范围，使用只读数据库连接，拒绝网页发送、设置修改及其他写入；它不会赋予商户身份，也不会把浏览器会话当作机器发送凭据。

机器引用回复需要另一份独立授权和机器密钥。通用发送、自动提醒与普通回复规划保持各自开关；本机样本回复不借用普通群回复通道。发送前重新核对原生求购事件、当前绑定与成员、启用轮次、暂停状态、剩余数量、时间窗口，以及再次查询的商品 ID 和完整预览。恢复消息、重启前记录、已见到有效原生引用回复的求购，以及不确定的提交结果均不自动重放。通道 `submitted` 仅证明提交，不证明接收方可见。

本机样本适配器沿用群规则的 `purchase_reply_mention` 参数。管理员在授权测试群选择「引用回复时是否 @ 求购人」：默认否；选是后，新的有匹配与已核实无匹配求购先引用，提交成功才另发单人 @。SCRM 需同时更新包含 `scrm_wecom_quote_mention.py` 的同版组件，沿用既有独立机器凭据。两步分开保存，引用回传不证明 @ 完成；切换参数、核对旧回执或重启不会给历史消息补 @。源码与离线验收完成不代表已更新受管实例；保留原测试库、部署身份及实例更新授权边界。

JSON 货盘用于模拟小程序查询，固定指纹且每次读取复核。样本商户只来自显式角色清单与启动时核实的成员；离群或重新入群会使本次运行中的资格失效。员工、未知成员和无法核验的成员不能查询。样本商品使用合成标识，不绑定历史群原帖，不制造原生消息 ID、短链或真实卖家关系；预览固定带有样本声明，不可作为真实可售库存或下单依据。查询失败或相关商品缺少显式条件字段时返回未知，不能说成无货。

## 私有配置与工具调用

部署 JSON、账号/绑定/群标识、成员角色清单、原生查询证明、密钥、聊天数据、数据库、备份和运行回执存放在获准的私有目录，不能加入 Git。提交中只保留适配代码、合成测试与不含真实值的文档。示例身份可用 `synthetic-member`、`R:synthetic-group`；不能用示例代替实际授权核验。

本机工具必须显式提供目标参数。先检查每个脚本顶部的 `USER_CONFIG` 和 `--help`，命令行参数覆盖可编辑默认值；没有完整私有配置时应停止，不发现、猜测或回退到在用实例。读取 `verify_local_reply.py` 同样属于针对指定实例的操作，须显式给出部署和备份目录。`--check`、默认计划模式、`--write`、`--apply`、`--start` 的含义按对应脚本区分，不能把一次配置检查当作启动授权。

工作台保留原前端 `19483`、后端 `19484` 和原样本 SCRM `18082`。`--scrm-port`、`members_options.route`、样本角色、巡检与样本引用地址仍对应原授权，不要整体替换端口。SCRM 启动器还须显式核对原回调路由器及原生接口端口，不会替换已有监听进程。

运营账号与样本账号不同时，在私有 `deployment.json` 中一次性指定以下字段（身份均为示例）：

```json
{
  "native_group_onboarding": true,
  "native_scrm": {"listen_port": 18083, "binding_id": "synthetic-binding", "account_id": "synthetic-wecom-user"}
}
```

`account_id` 是微灵登录身份 `weling_user_id`，不是注册库的内部账号编号。新建配置时可向 `prepare_runtime.py` 同时传 `--native-scrm-port`、`--native-binding-id`、`--native-account-id`；已有部署不要重新生成。预检只读核对唯一有效的本机实例、工作台地址与作用域、注册绑定及在线状态。实际读取再核对微灵登录身份；不改写 SCRM 注册库或运行状态。缺少整段 `native_scrm` 时保留原账号模式，部分指定或校验失败不会回退到样本账号。

切换须另行授权，SCRM 也须在 `continuous` 下启用 `MIDDLE_PLATFORM_WECOM_NATIVE_ONBOARDING`。此后群列表、成员和入站都使用运营账号；在工作台选择新群即可，不维护第二份群名单。目录读取与保存不授予新群外发权限。

以下 PowerShell 命令仅展示参数形式。`C:\example\private` 是占位目录，需要替换成已经核对并获准使用的私有配置位置；这些命令不会主动寻找实例。

```powershell
$env:PYTHONPATH = (Get-Location).Path
python -B .scratch/workbench-main-switch/main_backend.py --config C:\example\private\deployment.json --check
python -B .scratch/workbench-main-switch/local_admin_ui.py --config C:\example\private\deployment.json --check
python -B .scratch/workbench-main-switch/start_workbench.py --config C:\example\private\deployment.json
python -B .scratch/workbench-main-switch/state_backup.py --verify C:\example\private\backup\receipt.json --source C:\example\private\state
```

`state_backup.py` 的逐行比对允许增加行，但要求原有行仍在且原有字段的值未变。合法的新消息可能更新会话摘要、未读数或队列状态等旧行，从而使严格比对失败；这说明快照之后状态有变化，不能直接推断数据丢失，也不能放宽校验后宣布保留通过。需要停写后的对应快照，或逐项审阅变化原因。核验及备份回执也可能包含私有路径和数据指纹，不能随 PR 提交。

## 合成离线检查

在独立检出中使用 Python 3.12、Node 24 和 `requirements-dev.txt`。将 `PYTHONPATH` 指向该检出，不从另一个脏工作区导入代码，也不设置连接真实服务的环境变量。

```powershell
$env:PYTHONPATH = (Get-Location).Path
python -B -m pytest -q tests deploy/test_prepare.py
python -B -m pytest -q .scratch/workbench-main-switch
```

定向测试使用临时 SQLite、合成路由、成员、模型决策及通道回执，拦截真实网络。覆盖只读页面与管理员边界、原生账号信封、完整成员读取、角色/入群变化、货盘指纹及规格匹配、原生来源预览、专用机器引用门禁、重启历史隔离和备份保留。离线通过不能替代另行授权的真实群接收端验收。
