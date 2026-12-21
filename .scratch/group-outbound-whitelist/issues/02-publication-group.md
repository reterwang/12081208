# 联盟在架货、求购推荐和合集按发布群隔离

Status: ready-for-human

将已授权企微路由精确匹配至唯一业务群。镜像按商品创建时唯一有效的成员周期推断发布群，卖家当前资格另行判断。未核实不得默认选首群。

## Comments

- 本地实现：镜像版本 4，按业务群 ID 限定候选后再排序、截取和放宽条件。工作台展示两类 ID；合集、缓存与派发前复核绑定当前群，去掉仅依赖缓存的卖家资格快路径。
- 离线验证：`tests/test_alliance_onsale.py`、`tests/test_alliance_recall_flow.py`、`tests/test_alliance_recall.py`、`tests/test_doris_supply.py`、`tests/test_alliance_scheduling.py` 和工作台接口、界面用例覆盖同一买家三群、同一卖家分时发布、重名、缺失、换绑、旧合集与并发。
- 归属为按实测口径推断，不将其标为商品直接指定字段。上线后需另行核对新镜像、映射和覆盖率。
