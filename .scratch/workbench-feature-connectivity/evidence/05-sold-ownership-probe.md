# 05 前置核对：报售商品与指定事项不一致

日期：2026-12-05。主控独立准备探针，05尚未授产品写锁。当前已验收产品`509369609df9869236d862853a59df024592fc9a`，执行时HEAD为仅追加协调文档的`ee6c30a9b574132d21533b07ab0fccf1123914d0`；本探针没有修改任何产品或测试，不是05整票验收。

## 已复现的关联缺口

同一卖家、同一群、同一规格的两件商品，分别由两条合法原文短链发布并核对为两个独立publication。模型对第一条报售给出第一条的`publication_id`，却同时给出只属于第二条的`product_ids`。`_sold`核对卖家、群、当前库存和数量，却没有再次核对显式product集合属于指定publication：结果扣减第二件库存，第一条事项被标为partially_sold，且无待核。

这不是跨群或unmanaged本人私聊兼容问题；两件商品均属于同一合法卖家、群和权限，问题在模型提供的两种关联依据互相矛盾。允许模型同时提供字段不等于允许其将另一条合法商品挂到本条事项。

## 可复用的公开入口重现

使用既有`tests.test_trade_inbound_references.Harness`及合成`SandboxState`，通过公开`TradeService.ingest/run`，不直接seed publication。临时目录、合成识别结果、无真实网络：

1. 配置同卖家M03、G01内P01/S01及P02/S02，规格相同、库存各3台。
2. 原文“第一件 15 Pro 靓机2900 <P01的合成原短链>”正常publish，记录第一条publication。
3. 第二条原文独立发布P02的原短链；核实两条publication分别只关联`[P01]`与`[P02]`。
4. 原文“第一条商品售出一台”，合成识别为`{intent:sold, publication_id:第一条id, product_ids:[P02], quantity:1}`，经message/flush正常处理。
5. 实际：P01仍3，P02变2；第一条state=partially_sold；记录一次mark_sold，payload同时包含第一条publication_id和P02；issues为空。

脚本以现有隔离Python3.12.13 stdin执行，耗时2.01秒，正常exit 0；这是有效缺陷重现，不计为测试通过。已拦截socket连接及create_connection；唯一库存变化发生于本次临时SandboxState，没有真实平台写入、群发送、服务启动、受管实例或CI操作。

## 05 最小修复归属

05的本人报售关联要求已包含该问题。原已授候选`business.py`内，在排队前要求显式product集合属于指定publication的已核商品集合；矛盾来源形成可见待核，不修改任何库存或事项进度。保留同群/本人/唯一事项/明确数量及合法部分报售路径，不新建平台执行能力，不提前实现10。

在05获准的新专项或既有`test_trade_inbound_references.py`补永久公开入口红绿；再在05正常full/connected成功链路保留报售来源读回。无需为这个最小关联保护扩大整票范围或重复04/12全矩阵。
