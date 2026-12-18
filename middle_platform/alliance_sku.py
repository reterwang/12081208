"""Optional, read-only SKU hints for current alliance listings."""

BATCH_SIZE = 500
HERO_INFO_TABLE = "dw_hero_info_base_full_rt"
DAILY_SPECS_TABLE = "ads_hero_alliance_fixed_price_info_create_detail_full_1d"


def _value(row, *keys):
    if not isinstance(row, dict):
        return ""
    for key in keys:
        value = row.get(key)
        if value is not None and not isinstance(value, (dict, list, tuple, set)):
            text = str(value).strip()
            if text and text.casefold() not in {"null", "none"}:
                return text
    return ""


def _consistent(rows, key):
    values = {_value(row, key) for row in rows}
    values.discard("")
    return next(iter(values)) if len(values) == 1 else ""


def load_listing_specs(client, rows):
    """Return conservative metadata hints keyed by commodity ID; never determines availability."""
    listings = {}
    for row in rows:
        identifier = _value(row, "id", "commodity_id")
        seller = _value(row, "seller_uid")
        title = _value(row, "title", "commodity_title")
        if not identifier or not seller or not title:
            continue
        previous = listings.setdefault(identifier, (seller, title))
        if previous != (seller, title):
            listings[identifier] = None
    eligible = {identifier: value for identifier, value in listings.items() if value is not None}
    if not eligible:
        return {}

    live_rows = {identifier: [] for identifier in eligible}
    identifiers = list(eligible)
    try:
        for offset in range(0, len(identifiers), BATCH_SIZE):
            chunk = identifiers[offset:offset + BATCH_SIZE]
            result = client.query(
                f"SELECT info_id, uid, title, content, cate_grand_id FROM {HERO_INFO_TABLE} "
                f"WHERE info_id IN ({','.join('%s' for _ in chunk)})", tuple(chunk))
            for record in result:
                identifier = _value(record, "info_id")
                seller, title = eligible.get(identifier, (None, None))
                if seller and _value(record, "uid") == seller and _value(record, "title") == title:
                    live_rows[identifier].append(record)
    except Exception:
        return {}

    verified = {identifier: records for identifier, records in live_rows.items() if records}
    if not verified:
        return {}
    daily_rows = {identifier: [] for identifier in verified}
    identifiers = list(verified)
    try:
        for offset in range(0, len(identifiers), BATCH_SIZE):
            chunk = identifiers[offset:offset + BATCH_SIZE]
            result = client.query(
                f"SELECT d.commodity_id, d.seller_uid, d.brand_name, d.model_name, d.spec_capacity_name, "
                f"d.spec_net_name, d.spec_color_name FROM {DAILY_SPECS_TABLE} d "
                f"WHERE d.dt=DATE_SUB(CURDATE(), INTERVAL 1 DAY) AND d.commodity_id IN "
                f"({','.join('%s' for _ in chunk)})", tuple(chunk))
            for record in result:
                identifier = _value(record, "commodity_id")
                seller, _title = eligible.get(identifier, (None, None))
                if seller and _value(record, "seller_uid") == seller:
                    daily_rows[identifier].append(record)
    except Exception:
        daily_rows = {identifier: [] for identifier in verified}

    output = {}
    for identifier, records in verified.items():
        item = {}
        categories = {_value(record, "cate_grand_id") for record in live_rows[identifier]}
        categories.discard("")
        if len(categories) == 1:
            item["category"] = {"119": "tablet", "101": "phone"}.get(next(iter(categories)), "other")
        specs = daily_rows[identifier]
        for field, key in (("brand", "brand_name"), ("model", "model_name"),
                           ("capacity", "spec_capacity_name"), ("color", "spec_color_name"),
                           ("network", "spec_net_name")):
            value = _consistent(specs, key)
            if value:
                item[field] = value
        if item:
            output[identifier] = item
    return output
