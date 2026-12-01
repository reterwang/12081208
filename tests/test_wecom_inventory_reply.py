import pytest

from middle_platform.wecom_inventory_reply import (
    DEFAULT_REPLY_TEMPLATES, InventoryFinding, group_inventory_finding, render_wecom_inventory_reply, validate_reply_templates,
)


def test_verified_group_inventory_precedes_other_viewable_inventory():
    text = render_wecom_inventory_reply(
        data_domain="formal",
        current_group=InventoryFinding("matched", 2),
        other_viewable=InventoryFinding("matched", 3),
    )

    assert text == "本群：有符合条件的在架货源，已核实 2 台；其他可查货源：有符合条件的在架货源，已核实 3 台。"


def test_verified_empty_group_does_not_promote_other_stock_into_the_group():
    text = render_wecom_inventory_reply(
        data_domain="formal",
        current_group=InventoryFinding("empty"),
        other_viewable=InventoryFinding("matched", 3),
    )

    assert text == "本群：已核实，未找到符合条件的在架货源；其他可查货源：有符合条件的在架货源，已核实 3 台。"


@pytest.mark.parametrize("other", [None, InventoryFinding("unknown", 8)])
def test_unverified_inventory_never_claims_zero_or_reveals_a_quantity(other):
    text = render_wecom_inventory_reply(
        data_domain="formal", current_group=InventoryFinding("unknown", 5), other_viewable=other,
    )

    assert text == ("本群：暂未能核实。" if other is None else "本群：暂未能核实；其他可查货源：暂未能核实。")


def test_verified_stock_with_unknown_quantity_makes_no_numerical_claim():
    assert render_wecom_inventory_reply(
        data_domain="formal", current_group=InventoryFinding("matched"),
    ) == "本群：有符合条件的在架货源，台数未核实。"


@pytest.mark.parametrize("quantity", [0, -1, True, "3", "http://127.0.0.1/stock"])
def test_invalid_verified_quantity_cannot_imply_stock_exists(quantity):
    assert render_wecom_inventory_reply(
        data_domain="formal", current_group=InventoryFinding("matched", quantity),
    ) == "本群：暂未能核实。"


def test_unknown_group_result_does_not_erase_independently_verified_other_stock():
    assert render_wecom_inventory_reply(
        data_domain="formal",
        current_group=InventoryFinding("unknown"),
        other_viewable=InventoryFinding("matched", 3),
    ) == "本群：暂未能核实；其他可查货源：有符合条件的在架货源，已核实 3 台。"


def test_sample_domain_labels_all_findings_without_promising_a_sale_or_link():
    text = render_wecom_inventory_reply(
        data_domain="sample",
        current_group=InventoryFinding("matched", 2),
        other_viewable=InventoryFinding("empty"),
    )

    assert text == (
        "【样本库存｜仅供演练，不代表真实可售库存，不可下单】"
        "本群：有符合条件的库存样本，已核实 2 台；其他可查样本：已核实，未找到符合条件的库存样本。"
    )


@pytest.mark.parametrize("domain", ["", "mixed"])
def test_unconfirmed_or_mixed_data_domains_cannot_become_a_formal_reply(domain):
    with pytest.raises(ValueError, match="inventory data domain"):
        render_wecom_inventory_reply(data_domain=domain, current_group=InventoryFinding("matched", 2))


def test_inconsistent_empty_result_cannot_be_rendered_as_no_stock():
    with pytest.raises(ValueError, match="inventory finding"):
        render_wecom_inventory_reply(data_domain="formal", current_group=InventoryFinding("empty", 3))


@pytest.mark.parametrize("invalid", ["{group_result}", "{other_result}{group_result}",
    "{group_result}{other_result}{missing}", "{group_result}{other_result}１２台", "{group_result}{other_result}十台",
    "{group_result}{other_result}详情 example.local", "{group_result}{other_result}保证有货",
    "{group_result}{other_result}\x00", "{group_result}{other_result}" + "好" * 500])
def test_templates_cannot_override_or_inject_inventory_facts(invalid):
    with pytest.raises(ValueError):
        validate_reply_templates({**DEFAULT_REPLY_TEMPLATES, "matched": invalid})


@pytest.mark.parametrize("check", [{}, {"group_count": True, "count": 1, "quantity_reliable": False},
    {"group_count": 0, "count": 1, "quantity_reliable": True, "group_quantity": 2},
    {"group_count": 2, "count": 1, "quantity_reliable": False},
    {"group_count": 2, "count": 2, "quantity_reliable": True, "group_quantity": 1}])
def test_incomplete_or_inconsistent_group_inventory_is_not_empty(check):
    assert group_inventory_finding(check) == InventoryFinding("unknown")


def test_unknown_inventory_does_not_select_the_absence_template():
    assert render_wecom_inventory_reply(data_domain="sample", current_group=InventoryFinding("unknown"),
        templates={**DEFAULT_REPLY_TEMPLATES, "empty": "另行查询：{group_result}{other_result}。"}).endswith("本群：暂未能核实。")
