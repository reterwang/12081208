"""Read-only approved trade knowledge exposed to the purchase agent."""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

KNOWLEDGE_VERSION = "V2.3"

_RECORDS = [
    {"source": "AI求购推荐决策策略", "kind": "rule", "key": "相似推荐", "aliases": "同型号相似货源、价格不符、颜色不符、成色不符、无完全匹配", "negative": "明确不接受替代、禁止推荐", "answer": "型号正确且没有明确禁推时，优先推荐同型号最接近的在架货，并在回复中说明未完全符合的条件；品牌、品类、型号和明确禁项不能放宽。"},
    {"source": "AI求购推荐决策策略", "kind": "rule", "key": "电100", "aliases": "电100、电池100", "negative": "", "answer": "健康度必须为100%，同时按商品事实判断是否原电；普通换电、弹电不满足，移植电芯按正式策略单独判断。"},
    {"source": "AI求购推荐决策策略", "kind": "rule", "key": "高保", "aliases": "高保、保修100天、100天以上", "negative": "", "answer": "高保要求剩余保修不少于100天；未披露天数不能说已满足，可作为相似货源说明。"},
    {"source": "AI求购推荐决策策略", "kind": "rule", "key": "电池与维修事实", "aliases": "正品电、官方电池、换电池、换电芯、移植电芯、弹电", "negative": "", "answer": "健康度、电池更换史和电芯事实分别判断，不能用健康度代替原装性；商品描述证据优先于推断。"},
    {"source": "AI求购推荐决策策略", "kind": "rule", "key": "纯原全原", "aliases": "纯原、全原、无拆修、整机无修", "negative": "", "answer": "纯原、全原、无拆修要求整机没有维修事实；官方换电、压盖和后盖更换也属于维修。"},
    {"source": "AI求购推荐决策策略", "kind": "rule", "key": "左右报价", "aliases": "左右、上下、预算、收价", "negative": "", "answer": "报价要按商户原话绑定到对应型号、容量、颜色和版本，不能把不同档位的价格合并或跨机型套用。"},
    {"source": "AI求购推荐决策策略", "kind": "grading", "key": "数字成色", "aliases": "95新、8新、98新、97新、99新", "negative": "", "answer": "95新映射小花靓，8新映射南宁花；98/97映射靓机，99映射充新。最终仍结合商品机况事实判断。"},
    {"source": "AI求购推荐决策策略", "kind": "grading", "key": "机况优先级", "aliases": "换屏、压盖、换后壳、进水、漏液、无面容、主板故障", "negative": "未换屏、无漏液、主板无修", "answer": "成色和机况分开判断；维修与故障事实按严重程度影响排序或禁推，不能只看标题成色，也不能把否定词当成故障。"},
    {"source": "瑕疵字典", "kind": "term", "key": "后壳更换", "aliases": "仿后玻璃屏幕、后玻璃更换、换后壳、换后盖、换壳、换外壳、更换外壳、换过后盖", "negative": "未换后壳、无后壳更换、没换后盖", "answer": "后壳维修/更换；风险中，不能当作全原无拆修。"},
    {"source": "瑕疵字典", "kind": "term", "key": "更换屏幕", "aliases": "正品屏、换外屏、换过外屏、换屏、换屏幕、更换盖板、压盖板、FOG屏、FOG、雾屏、高刷屏、更换OLED、非原装屏、组装屏、换过总成、国产屏、压屏、换触摸、换玻璃", "negative": "未换屏、无换屏、未换盖板、无后压屏", "answer": "屏幕维修事实；不能仅凭商品写着靓机就视为原装无拆修。"},
    {"source": "瑕疵字典", "kind": "term", "key": "屏幕漏液/外爆", "aliases": "漏液、外爆、屏幕碎裂、屏碎、屏裂、小漏液、屏漏液、屏幕小漏液、漏夜、小漏夜", "negative": "无漏液、不漏液、未漏液、无外爆、无碎裂", "answer": "结合否定、维修与复检描述判断当前是否有严重屏幕故障，以及买家是否接受。"},
    {"source": "瑕疵字典", "kind": "term", "key": "后摄像头斑点", "aliases": "后斑、后摄斑、后置斑、后相斑、后摄像头有斑、后置有斑", "negative": "后摄无斑、后置无斑、后相无斑、无后斑", "answer": "后摄彩点/斑点风险。"},
    {"source": "瑕疵字典", "kind": "term", "key": "前摄彩点", "aliases": "前彩、前小彩、前摄像头彩点、前置彩点、前相彩点、大前彩、大彩、小彩、前后彩、黑斑、黑点", "negative": "无彩点、没有彩点、不含彩点、不存在彩点、无蓝光", "answer": "前摄彩点风险；位置不明时需要人工核实。"},
    {"source": "瑕疵字典", "kind": "term", "key": "电池弹窗/非原装", "aliases": "弹电、非正品电、换过电池、更换电池、换新电池、电池弹窗、弹窗、鼓包、非原装电池、超容、高容电池、第三方电池、移植电芯、搬电芯、换电芯、换了电池", "negative": "正品电、官方电池、不弹电、无弹电、未换电池、可加钱换电池、无弹窗", "answer": "更换电池或非原装电池事实；换电后机况按中档处理。"},
    {"source": "瑕疵字典", "kind": "term", "key": "外版/港版", "aliases": "外版、港版、美版、日版、韩版、欧版、加版、澳版、新加坡版、国际版", "negative": "", "answer": "版本条件，必须按商户明确要求匹配，不能因为行情按港版计算就把其他版本当港版推荐。"},
    {"source": "瑕疵字典", "kind": "term", "key": "有锁/卡贴", "aliases": "有锁、卡贴、网络锁、黑解、ID锁、激活锁", "negative": "无锁、没有锁、不锁、无网络锁、非有锁、无激活锁", "answer": "锁机/卡贴风险；无锁和有锁不能互相替代。"},
    {"source": "商品定级规则", "kind": "grading", "key": "成色档", "aliases": "靓机；新机、充新、高保、未激活；小花靓、小花、南宁花；大花；外爆、内爆", "negative": "", "answer": "依次映射为优、良、中、差、劣；具体求购条件仍以商户原话为准。"},
    {"source": "商品定级规则", "kind": "grading", "key": "机况档", "aliases": "老化、暗花、彩点、水印、明显划痕；换屏、换电、弹电、换后壳；进水、漏液、烧屏、无面容、外爆；主板故障、不开机、换主板", "negative": "", "answer": "分别对应良、中、差、劣；外观成色和机况是不同维度。"},
    {"source": "求购证据口径", "kind": "rule", "key": "整机原装及维修史", "aliases": "全原、纯原、全机原装、整机原装、全机无修、整机无修、无拆修、无拆无修、从未拆修", "negative": "", "answer": "结合原文判断整机与局部的范围，未披露不代表未发生。"},
    {"source": "取数与命中口径", "kind": "rule", "key": "否定词", "aliases": "整条拼接文本", "negative": "", "answer": "否定词作用于标题、描述、标签拼接文本；命中否定词时排除对应事实，不能把未换屏、无漏液当成故障。"},
    {"source": "取数与命中口径", "kind": "rule", "key": "结构化字段与原文冲突", "aliases": "电池、成色、拆修", "negative": "", "answer": "电池结构化字段优先；成色以成色字段为准；结构化写无拆修但原文明确披露换屏/拆修时保留原文事实并标注来源。"},
    {"source": "取数与命中口径", "kind": "rule", "key": "缺失值", "aliases": "缺失、不确定、不可核价", "negative": "", "answer": "不补零、不补默认价、不跨档借用；不能核实的条件不能推荐。"},
    {"source": "渠道口径回归案例", "kind": "case", "key": "标题解析", "aliases": "17pm、17promax、一加9rt、8+128、95新", "negative": "", "answer": "17pm可解析为iPhone 17 Pro Max；一加9rt是安卓一加；8+128保留为完整容量；95新不能直接当成靓机。"},
    {"source": "定级回归案例", "kind": "case", "key": "否定与服务词", "aliases": "未换屏、碎屏险已买、主板无修、主板保修、轻微划痕", "negative": "", "answer": "这些案例均不产生对应故障命中；不能因为出现碎屏、主板、划痕字样就直接降级。"},
    {"source": "定级回归案例", "kind": "case", "key": "真实维修命中", "aliases": "换屏、换国产屏、压盖板、换主板、漏液、浸液", "negative": "", "answer": "换屏/压盖板通常为机况中，漏液为差，换主板为劣；最终还要看商户是否明确接受。"},
]


_SPEC_TERMS = {
    "全套": ("全套", "全配", "配件齐全", "配件全"),
    "内置卡贴": ("内置卡贴",),
    "外置卡贴": ("外置卡贴",),
    "典藏": ("典藏",),
}


def spec_evidence_topics(text: str) -> set[str]:
    normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).casefold())
    return {key for key, names in _SPEC_TERMS.items() if any(
        re.search(r"(?<!非)(?<!无)(?<!不带)(?<!不是)(?<!不要)(?<!无需)(?<!不要求)" + re.escape(name) + r"(?!不限|不要|无所谓)", normalized)
        for name in names)}


def _terms(text: str) -> list[str]:
    return [term for term in re.split(r"[,、;/\s]+", unicodedata.normalize("NFKC", text).casefold()) if term]


def _names(record):
    return _terms(" ".join(record[field] for field in ("key", "aliases", "negative")))


def knowledge_topics(text: str, glossary=None) -> dict[str, str]:
    """Return matching glossary topics, not conclusions about the device."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return {record["key"]: record["answer"] for record in (_RECORDS if glossary is None else glossary)
            if record["kind"] == "term" and any(name in text for name in _names(record))}


def listing_references(text: str, glossary) -> list[dict[str, str]]:
    """Retrieve vocabulary for a whole page, without classifying any listing."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    references = []
    for record in glossary or ():
        if record["kind"] not in {"term", "grading"}:
            continue
        matches = [term for term in _terms(record["aliases"]) if len(term) >= 2 and term in normalized]
        if not matches:
            continue
        hint = {"词": "、".join(matches), "参考": record["answer"]}
        if record["negative"] and record["negative"] != "（无）":
            hint["排除语境"] = record["negative"]
        references.append(hint)
    return references


def _relevance(term: str, record: dict[str, Any]) -> int:
    names = _names(record)
    if term in names:
        return 4
    if any(len(name) >= 2 and name in term for name in names):
        return 3
    if any(term in name for name in names):
        return 2
    return int(term in record["answer"].casefold())


def _snapshot_records(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for record in snapshot.get("active_strategies", []):
        key = record.get("策略名称") or record.get("策略ID") or "求购策略"
        names = re.split(r"[｜|/、→]", key)
        for field in ("策略ID", "用户诉求档", "目标成色档", "瑕疵语义词", "来源条件", "触发说明"):
            value = record.get(field) or ""
            names.extend(value if isinstance(value, list) else re.split(r"[；，。/：]", value))
        aliases = " ".join(names)
        summary = {field: record[field] for field in ("策略ID", "版本号", "策略优先级", "来源条件", "触发说明", "决策动作",
                                                        "准入商品成色档", "商品机况等级", "备注") if record.get(field)}
        rows.append({"source": "AI求购推荐决策策略", "kind": "rule", "key": key,
                     "aliases": aliases, "negative": "", "answer": json.dumps(summary, ensure_ascii=False, separators=(",", ":"))})
    reference = snapshot.get("reference")
    if isinstance(reference, dict):
        rows.extend(record for record in reference.get("records", [])
                    if isinstance(record, dict) and all(isinstance(record.get(field), str)
                                                        for field in ("source", "kind", "key", "aliases", "negative", "answer")))
    return rows


def _snapshot_score(text, record):
    if record["source"] == "AI求购推荐决策策略":
        subjects = re.split(r"[｜|/、]", record["key"])
        if any(subject in text for subject in subjects if len(subject) >= 2):
            return 22
        if any(len(part) >= 2 and part in text for part in re.findall(r"[\u4e00-\u9fff]{2,}|\d+天", record["aliases"])):
            return 17
    names = _names(record)
    matching = [name for name in names if len(name) >= 2 and name in text]
    if matching:
        return 10 + max(map(len, matching)) + (3 if record["source"] == "AI求购推荐决策策略" else 0)
    if len(text) >= 2 and any(text in name for name in names):
        return 5
    return 0


def search_trade_knowledge(arguments: dict[str, Any], snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    query = arguments.get("query")
    kind = arguments.get("kind", "")
    limit = arguments.get("limit", 6)
    if not isinstance(query, str) or not query.strip() or len(query) > 160:
        raise ValueError("query must be non-empty text up to 160 characters")
    if kind not in {"", "term", "grading", "rule", "case"}:
        raise ValueError("invalid knowledge kind")
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("knowledge limit must be 1-10")
    terms = set(_terms(query))
    ranked = []
    for key in sorted(spec_evidence_topics(query)):
        ranked.append((4, {"source": "求购证据口径", "kind": "rule", "key": key,
                           "aliases": "、".join(_SPEC_TERMS[key]), "negative": "",
                           "answer": "需要与要求范围一致的明确原文证据；局部不能证明整机，未提及不能当作满足。"}))
    records = _RECORDS
    if isinstance(snapshot, dict) and snapshot.get("schema_version") == 1:
        dynamic = _snapshot_records(snapshot)
        if dynamic:
            records = dynamic
    text = unicodedata.normalize("NFKC", query).casefold()
    for record in records:
        score = (sum(_relevance(term, record) for term in terms) if records is _RECORDS
                 else _snapshot_score(text, record))
        if score:
            ranked.append((score, record))
    ranked.sort(key=lambda item: (-item[0], item[1]["kind"] != kind, item[1]["source"], item[1]["key"]))
    version = (snapshot.get("content_digest") or "snapshot") if records is not _RECORDS else KNOWLEDGE_VERSION
    return {"knowledge_version": version, "query": query, "total": len(ranked),
            "results": [{**record, "score": score} for score, record in ranked[:limit]],
            "notice": "行情等价不能替代求购条件。请分别核对外观、功能、原装性和维修史；不同维度互不证明。未披露不代表未发生。"}
