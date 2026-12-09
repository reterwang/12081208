# Excel 模拟商品源适配

本目录提供单群 Excel 样本查询及已有工作台的只读库存适配。代码不包含在用工作簿、群路由、运行配置、数据库或凭据。读取样本不代表正式库存、订单或成交已经核实。

## 组成与数据格式

- `excel_inventory.py`：每次查询重读指定工作簿，核对原帖对应 SKU、规格、报价、归属和当前状态。
- `excel_reply_backend.py`：沿用工作台的新消息处理器、身份与暂停门禁、原生引用合同和历史隔离，安装 Excel 货源适配。
- `check_connection.py`：运行合成离线回归，不启动服务或连接真实群。
- `test_excel_connection.py`：在临时目录自行生成工作簿、SQLite、身份和事件，使用替身模型与发送回执。

工作簿含 `商品资料` 和 `库存订单` 两张表，第 6 行 B 列起为表头，第 7 行开始为连续数据。准确表头由 `GOODS_HEADERS` 和 `STOCK_HEADERS` 定义。SKU 必须唯一且以 `TEST-` 开头；链接使用 `https://mock-goods.example.test/product/` 加 SKU，只是本地样本标识。

商品资料保存模拟卖家、品牌、型号、内存、容量、颜色、成色、报价及链接。库存订单保存在架状态、库存、当前一笔订单及数量、订单与认领完整性、模拟认领、版本和更新时间。输入字段禁止公式，商品与库存记录必须一一对应。

数据统一标记为 `synthetic=true`、`data_source=sample`、`dataset_id=local-excel-mock-v1`。Excel 行不会自动成为本群货源，须有新的合格原帖及核实商户身份。首次有效原帖绑定模拟卖家，其他商户不能冒用。

## 业务边界

仅查询本群已登记并可推荐的结构化货源，不直接搜索整张 Excel 或旧 JSON。匹配和提交前重新读取库存；缺货、下架、已认领、待发货或已发货整条排除。待付款、退款待核、未知状态、记录不完整或所需参数缺失均为待核，不能当作无货。

经核实的原生引用认领使唯一对应货源结束并退出活跃计数；刷新与重启不重新启用，不改写为真实成交，也不扣减 Excel 库存。历史消息、旧排队动作和未知提交不补发。

开启精确 `local_patrol` 配置时，已知样本商品链接可作为测试链接类型判据；这不跳过原帖来源、商品归属或可售状态核验。商品整改仍使用独立授权和现有两步发送能力。

## 显式配置与调用

脚本顶部 `USER_CONFIG` 可编辑，命令行参数优先。`excel_inventory.py` 的工作簿默认留空，必须提供已核对的绝对文件路径；不自动发现本机文件。工作台部署文件及 `excel-source.json` 留在私有目录，后者必须包含精确路由、工作簿绝对路径、商品资料指纹、数据集和 `seller_binding=first_verified_test_post`。

从仓库根设置该检出的导入目录；以下文件路径均为占位示例，运行前需有对应实例操作授权。

```powershell
$env:PYTHONPATH = [string]::Join([IO.Path]::PathSeparator, @((Get-Location).Path, (Join-Path (Get-Location) '.scratch/workbench-main-switch')))
python -B .scratch/local-excel-mock-data/excel_inventory.py --file C:/example/private/mock.xlsx --sku TEST-IP15P-256-BK
python -B .scratch/local-excel-mock-data/excel_reply_backend.py --config C:/example/private/deployment.json --excel-config C:/example/private/excel-source.json --check
```

`--check` 核对配置和工作簿，不创建应用、轮询器或发送器；正式启动仍须单独授权，并沿用经核对的原工作台端口与数据目录。

## 合成离线验证

在安装 `requirements-dev.txt` 的独立检出执行：

```powershell
python -B .scratch/local-excel-mock-data/check_connection.py
python -B -m pytest -q tests deploy/test_prepare.py .scratch/workbench-main-switch .scratch/local-excel-mock-data
```

专项工具支持 `--source-directory`、`--runtime-directory`、`--test-file`、`--junit-file` 和 `--test-filter` 覆盖顶部默认值。两种入口都从临时生成的合成工作簿开始，不读取本机历史工作簿。测试覆盖新帖入源、动态订单／库存、认领结束、归属与身份、发送前突变、重启隔离和巡检链接边界。离线通过与真实群收件验收分别记录。
