# 工作台单点选群和分场景授权

Status: ready-for-human

新群默认仅收件。成交播报、求购自动回复和其他外发不能互相授权。原生目录临时异常拒绝收发但不撤销已有授权，真实撤群或换绑要求重新确认。

## Comments

- 本地实现：沿用 SCRM 认证预检，不增加第二份名单。工作台保存和成交策略共用版本；临时目录故障与可证明的绑定变化分别处理。界面区分授权、关闭收件和近期交接证据。
- 离线验证：`tests/test_workbench_wecom_group_whitelist.py`、`tests/test_wecom_whitelist_enforcement.py`、`tests/test_workbench_group_whitelist_ui.py`、`tests/test_wecom_workbench_ingress.py` 和 `.scratch/workbench-main-switch/test_main_backend.py` 覆盖增群、目录异常、撤群、重开、旧动作、合成回调入批及权限隔离。
- 待获准联调时核对实际双端原生模式、接收账号和待确认路由；本次未改实例，未补投历史交接。
- 接入修正：兼容 `11038` 的 `has_more` 分页，私有 `native_scrm` 一次性指定独立运营绑定。原样本授权不迁移；同一运营路由的有效静态授权首次补齐原生证明，已撤销、未选中和真实换绑仍不自动启用。合成回归覆盖本机双实例、错误绑定、只读预检、分群入站及原样本身份隔离。
