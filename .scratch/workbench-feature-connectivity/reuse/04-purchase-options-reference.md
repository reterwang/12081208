# 04选择性复用资料：求购任选条件与人工纠偏

这是Sol已只读审阅的惰性源材料，不是已应用补丁、完整实现、验收产品或扩大写锁的授权。04必须从派单固定的最终集成SHA适配、测试和交付；不沿用原作者测试通过数。CI本轮经用户豁免，不计通过；25、正式模型/运输和部署未授权。

## 来源与保护

原资料开始审阅时HEAD为`0abb8671d355bef731d2a7fbc6d7c6c9beddefb5`。只读审阅过程中其它写入者将该目录推进到`095b1df9603179f192a11f5244bc62ee160deccd`，包含求购、卖货、群货源和运输混合工作；Sol没有对其执行任何写入、stage或提交。13份相关文件的字节哈希前后相同。**不整commit cherry-pick、不整文件迁移、不请求Worker访问协调机原目录。** 后续观察仍有未提交工作，保持原处不动。

| 已审阅源文件 | SHA256 |
| --- | --- |
| `middle_platform/contracts.py` | `259bc354dd7f783bf8d5b91bdedcdbebb913c9a23df53ab15fd02b3f99b6bcff` |
| `middle_platform/phone_catalog.py` | `e33a93a777ec675456de37160829b08e34f96460fa7301d210ba6603c39f4818` |
| `middle_platform/purchase.py` | `6f7185206248bcb50d6fc45d4e4f6560f1bb3e169d4bcb2f49ec0d0c26557e9b` |
| `middle_platform/recognition.py` | `700e75e2eb61913108dd183a16230a9a5415e29148c0a556f1f37d8a78d2b810` |
| `middle_platform/business.py` | `6614f563b60e8b6b29ce763dcef488db0ddf2d018604c843b64983021d89b695` |
| `middle_platform/wecom_group_rules.py` | `83e652b81616a6c874e2597a29720a633523cbc03746fbd238506b07a8a7c8de` |
| `middle_platform/scoped_inventory.py` | `b77b9a299bd4f5445fa7a3ad2c7958193eea897d01ac4af5d4579574fb6d5129` |
| `middle_platform/web/workbench/app.js` | `ceef05673c325f5c21c4fa61cef2998df1f579fde5e4477e30490a1e9f285422` |
| `.scratch/workbench-main-switch/sample_inventory.py` | `e4226342f0e453fa9e040f0f145cfd2e1627fba7daa79205e0e8c4cdd40993cf` |
| `tests/test_purchase_model_options.py` | `bb10ca755605b6bea4fbfb0c682b4ee1c1272c53861a381d667a3e1dd32cac18` |
| `tests/test_workbench_model_options_ui.py` | `6bc8d4c513e7b1ba85ea59668bfd9017f86abcf3688889b8ba627e33bb67841e` |
| `docs/purchase-model-options.md` | `650248d41fe9e400f0c69a11ee30acb86a86122fa74cfb0ff93f05ab6960b8a1` |
| `.scratch/purchase-model-options/spec.md` | `7cbb4d4a7f5bfdc1c71ab6b51dfef01eb4e4636ce89b08aff3ded276eb70b580` |

最终03比较对象为`0676fd32ffc2551e39a7f4eda9ba283fb5d1ab25`；contracts、phone_catalog、purchase、scoped_inventory在该对象与原初始HEAD相同，便于判断原条件差异。**实际04基线仍以正式派单为准，不用原混合提交开工。**

## 可复用设计及必须排除项

- contracts：过滤验证、条件分支、逐分支query及tri-state匹配；分支失败、权限不明、属性未知或覆盖不足保持unknown，不过滤成空。最终库存仍须`validate_snapshot`、稳定库存ID去重、时效/群范围/权限验证，不能按分支重复累加同一库存数量。
- purchase/catalog：显式多机型任选是接受的身份集合，不是未消歧候选；共享一个总量，各项有独立目录证据，保留原词、版本和共同容量/颜色等条件。品牌推断有界，不将任意裸数字、X100、Note或目录没有的代际默认苹果；目录属性不替用户改容量/颜色。
- recognition：仅复用purchase目录工具、有限调用预算、任选证据和失败保留；**不迁入`.seller`、`SELLER_TOOLS`、seller mode或旧`CatalogTradeRecognizer`**。后者只做purchase→seller，吞掉修改、取消、客服和澄清。标准full必须保留通用TradeRecognizer全部意图及answer，在新求购处接目录核验，不能将专用只认buy类替换唯一主干。
- business：复用单值/任选互斥替换、分支查询、证据及受限重新识别。重新识别不能覆盖已有事项、发布、排队/提交动作或人工纠正；不能只看一个字段。不迁seller路由、GroupMessageSupplies或运输。
- rules：`_conditions`接受有效model或model_options，`_match/_lookup`逐分支核查且unknown持久化；不带message_supplies、group-message伪商品或旧硬编码`_test_reply_preview`，保留03最终共享渲染和版本元数据。
- UI：复用结构条件展示、任选解析、原识别证据、纠正表单与受限重新识别。原识别与当前有效条件分开；不迁seller展示/表单、direct-supply或商品库存验证表单。
- samples：只复用结构条件证据与逐分支查询，不带旧预览覆写；保持演练声明、dataset/source、独立路由、原帖绑定和历史hold。样本测试不是标准full验收。

## 已审阅的惰性方法片段

以下来自上述精确源字节，省略周边依赖；由Worker适配最终版本，不能直接视为完整安全实现。

### 条件分支与查询（contracts原230–261）

```python
def filter_branches(filters: dict) -> list[dict]:
    filters = validate_filters(filters)
    options = filters.get("model_options")
    if options is None:
        return [filters]
    shared = {key: value for key, value in filters.items() if key != "model_options"}
    return [{**shared, **option} for option in options]


def query_goods_options(backend, viewer_id: str, filters: dict, **scope) -> dict:
    branches = filter_branches(filters)
    if len(branches) == 1:
        return backend.query_goods(viewer_id, branches[0], **scope)
    snapshots = []
    for branch in branches:
        try:
            snapshot = backend.query_goods(viewer_id, branch, **scope)
            if (not isinstance(snapshot, dict) or snapshot.get("complete") is not True
                    or snapshot.get("permission_checked") is not True or not isinstance(snapshot.get("products"), list)):
                raise IntegrationUnavailable("model inventory coverage is incomplete")
            snapshots.append(snapshot)
        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError) as error:
            raise IntegrationUnavailable(f"机型 {branch['model']} 查货未完成，请核对后重查全部可接受机型") from error
    first = snapshots[0]
    provenance = ("data_source", "dataset_id", "source", "synthetic", "catalog_version")
    if any(any(snapshot.get(key) != first.get(key) for key in provenance) for snapshot in snapshots):
        raise IntegrationUnavailable("各机型的查货来源不一致，查询未完成")
    products = [snapshot["products"][index] for index in range(max(len(snapshot["products"]) for snapshot in snapshots))
                for snapshot in snapshots if index < len(snapshot["products"])]
    return {**first, "products": products,
            "quantity_reliable": all(snapshot.get("quantity_reliable") is True for snapshot in snapshots),
            "complete": True, "model_queries": [{"filters": branch, "status": "checked"} for branch in branches]}
```

**适配注意：** 这不是最终验证过的库存union；单分支同样要核coverage。重复库存、group/route覆盖、来源一致性、结构条件unknown必须在共同消费者完成，不为让样本变绿而放宽正式失败语义。

### 身份互斥替换（business原705附近）

```python
prior_filters = dict(demand["filters"])
if "model_options" in filters:
    prior_filters.pop("brand", None)
    prior_filters.pop("model", None)
elif "model" in filters:
    prior_filters.pop("model_options", None)
merged = self._filters({**prior_filters, **filters})
```

当前正式业务还需补标准`_merge_demands`的全部source_batch_ids并集、显式合并数量/剩余量、版本与全部来源保护，原演练WorkbenchTradeService覆写不是标准full已经正确的证据。

### 任选身份结构与验证（purchase原88–103、147–170）

原设计让`model_options`含2–10个独立brand_source/model_name/catalog_model_id/model_confirmation/model_candidates/version及仅brand/model的filters；外层不得同时选scalar身份。每项递归经过同一purchase/catalog evidence校验，以目录ID或规范化原词判重。容量/颜色等属性任选与单值互斥，不限项不得又有约束；price_min不得大于price_max。未消歧项不能凭目录候选自动选一个。

原`_model_source_text`先屏蔽包含当前fragment的更长其它机型，再`_with_attached_versions`提取紧邻版本，避免多机型共享文本把另一项的Pro/Max/4G/5G误归当前项。每项递归校验需一起接入，不能只迁schema而漏证据消费者。严格保留用户明确版本，不凭型号近似推定。

### 正常页面解析（app原966–1001）

```javascript
function formConditions(data, existing = {}) {
  const filters = { ...existing };
  for (const key of ['brand', 'model', 'memory', 'capacity', 'condition', 'color', 'price_min', 'price_max', 'battery_min', 'battery_max', 'warranty_days_min', 'location', 'purchase_channel']) {
    if (data[key] === '') delete filters[key];
    else if (data[key] != null) filters[key] = key.startsWith('price_') || key.startsWith('battery_') || key === 'warranty_days_min' ? Number(data[key]) : data[key].trim();
  }
  if (data.original != null) {
    if (data.original === '') delete filters.original;
    else filters.original = data.original === 'true';
  }
  const alternatives = {...filters.options};
  for (const name of ['capacity', 'color', 'condition']) {
    if (data[`${name}_options`] == null) continue;
    const choices = [...new Set(data[`${name}_options`].split(/[／/]/).map(value => value.trim()).filter(Boolean))];
    if (choices.length > 20 || choices.some(value => value.length > 120)) throw new Error('每项最多填写二十个有效任选条件。');
    if (choices.length) { alternatives[name] = choices; delete filters[name]; }
    else delete alternatives[name];
  }
  if (Object.keys(alternatives).length) filters.options = alternatives;
  else delete filters.options;
  if (data.model_options != null) {
    delete filters.model_options;
    if (data.model_options.trim()) {
      const choices = data.model_options.trim().split(/\r?\n/).filter(line => line.trim()).map(line => {
        const fields = line.split('|').map(value => value.trim());
        if (fields.length !== 2 || fields.some(value => !value || value.length > 120)) throw new Error('每行可接受机型须填写“品牌 | 机型”。');
        return {brand: fields[0], model: fields[1]};
      });
      if (choices.length > 10) throw new Error('一次最多接受十个机型。');
      delete filters.brand;
      delete filters.model;
      if (choices.length === 1) Object.assign(filters, choices[0]);
      else filters.model_options = choices;
    }
  }
  return filters;
}
```

前后端必须一致验证，不能只靠UI限制；纠正/拆并/结束仍须原因、当前版本和最新来源。缺少目录确认的人工任选与原模型证据分别展示，不伪造为已核实模型判断。

## 测试种子与仍需完成的整票

旧options测试的95–118行两个seller用例及seller导入排除；其余purchase条件、逐分支失败、unknown、证据、互斥替换、共享总量可复用为新测试设计。87行UI假DOM测试仅是种子，不是真实浏览器。这里没有共享旧部署脚手架、模型runner、model-check结果、DB、密钥或运行目录。

必须额外验证：新购/补充/修改/取消/完成；同人同群唯一关联及多事项/跨人跨群反例；标准full客服/澄清/异常结果；合并全部来源与数量/剩余量；人工纠正后旧模型/队列/动作不覆盖；SCRM合成持久交接→标准full→connected→实际Orca浏览器；重复入站不重复事项/动作；保留01/02恢复起点及03有效文案/原key。缺口由04完成，不能把这些惰性材料当成已验收功能。
