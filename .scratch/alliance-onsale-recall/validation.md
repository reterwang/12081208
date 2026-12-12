# 验证记录

## 本地离线验证（未触网、未发消息）

- `tests/test_alliance_onsale.py` + `tests/test_alliance_recall.py`：21 项全部通过，覆盖导出入库、确定性/模型抽取、伪造模型拒绝、预算上限、失败降级、截断标记、裁剪旧行、多机型分支匹配、推荐校验、条件版本幂等、外发门禁与一次发送。
- 相邻回归：`test_workbench_wecom_group_rules.py`、`test_workbench_wecom_group_replies.py`、`test_doris_supply.py`、`test_supply_bridge.py` 共 95 项通过。
- 运行时装配回归：`.scratch/workbench-main-switch/test_main_backend.py`、`test_local_reply_backend.py`、`.scratch/local-excel-mock-data/test_excel_connection.py` 共 169 项通过。

## 未验证

- 真实 Doris 导出、真实模型推荐、真群外发均未执行；待热修快照部署后在 111 测试群按授权实测。
