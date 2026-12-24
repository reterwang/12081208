"""Read-only approved trade knowledge exposed to the purchase agent."""
from __future__ import annotations

import re
from typing import Any

KNOWLEDGE_VERSION = "V2.3"

_RECORDS = [
    {"source": "瑕疵字典", "kind": "term", "key": "后壳更换", "aliases": "仿后玻璃屏幕、后玻璃更换、换后壳、换后盖、换壳、换外壳、更换外壳、换过后盖", "negative": "未换后壳、无后壳更换、没换后盖", "answer": "后壳维修/更换；风险中，不能当作全原无拆修。"},
    {"source": "瑕疵字典", "kind": "term", "key": "更换屏幕", "aliases": "正品屏、换外屏、换过外屏、换屏、换屏幕、更换盖板、压盖板、FOG屏、FOG、雾屏、高刷屏、更换OLED、非原装屏、组装屏、换过总成、国产屏、压屏、换触摸、换玻璃", "negative": "未换屏、无换屏、未换盖板、无后压屏", "answer": "屏幕维修事实；不能仅凭商品写着靓机就视为原装无拆修。"},
    {"source": "瑕疵字典", "kind": "term", "key": "屏幕漏液/外爆", "aliases": "漏液、外爆、屏幕碎裂、屏碎、屏裂、小漏液、屏漏液、屏幕小漏液、漏夜、小漏夜", "negative": "无漏液、不漏液、未漏液、无外爆、无碎裂", "answer": "严重屏幕故障；除非商户明确求购故障机，否则不能推荐。"},
    {"source": "瑕疵字典", "kind": "term", "key": "后摄像头斑点", "aliases": "后斑、后摄斑、后置斑、后相斑、后摄像头有斑、后置有斑", "negative": "后摄无斑、后置无斑、后相无斑、无后斑", "answer": "后摄彩点/斑点风险。"},
    {"source": "瑕疵字典", "kind": "term", "key": "前摄彩点", "aliases": "前彩、前小彩、前摄像头彩点、前置彩点、前相彩点、大前彩、大彩、小彩、前后彩、黑斑、黑点", "negative": "无彩点、没有彩点、不含彩点、不存在彩点、无蓝光", "answer": "前摄彩点风险；位置不明时需要人工核实。"},
    {"source": "瑕疵字典", "kind": "term", "key": "电池弹窗/非原装", "aliases": "弹电、非正品电、换过电池、更换电池、换新电池、电池弹窗、弹窗、鼓包、非原装电池、超容、高容电池、第三方电池、移植电芯、搬电芯、换电芯、换了电池", "negative": "正品电、官方电池、不弹电、无弹电、未换电池、可加钱换电池、无弹窗", "answer": "更换电池或非原装电池事实；换电后机况按中档处理。"},
    {"source": "瑕疵字典", "kind": "term", "key": "外版/港版", "aliases": "外版、港版、美版、日版、韩版、欧版、加版、澳版、新加坡版、国际版", "negative": "", "answer": "版本条件，必须按商户明确要求匹配，不能因为行情按港版计算就把其他版本当港版推荐。"},
    {"source": "瑕疵字典", "kind": "term", "key": "有锁/卡贴", "aliases": "有锁、卡贴、网络锁、黑解、ID锁、激活锁", "negative": "无锁、没有锁、不锁、无网络锁、非有锁、无激活锁", "answer": "锁机/卡贴风险；无锁和有锁不能互相替代。"},
    {"source": "商品定级规则", "kind": "grading", "key": "成色档", "aliases": "靓机；新机、充新、高保、未激活；小花靓、小花、南宁花；大花；外爆、内爆", "negative": "", "answer": "依次映射为优、良、中、差、劣；具体求购条件仍以商户原话为准。"},
    {"source": "商品定级规则", "kind": "grading", "key": "机况档", "aliases": "老化、暗花、彩点、水印、明显划痕；换屏、换电、弹电、换后壳；进水、漏液、烧屏、无面容、外爆；主板故障、不开机、换主板", "negative": "", "answer": "分别对应良、中、差、劣；外观成色和机况是不同维度。"},
    {"source": "取数与命中口径", "kind": "rule", "key": "否定词", "aliases": "整条拼接文本", "negative": "", "answer": "否定词作用于标题、描述、标签拼接文本；命中否定词时排除对应事实，不能把未换屏、无漏液当成故障。"},
    {"source": "取数与命中口径", "kind": "rule", "key": "结构化字段与原文冲突", "aliases": "电池、成色、拆修", "negative": "", "answer": "电池结构化字段优先；成色以成色字段为准；结构化写无拆修但原文明确披露换屏/拆修时保留原文事实并标注来源。"},
    {"source": "取数与命中口径", "kind": "rule", "key": "缺失值", "aliases": "缺失、不确定、不可核价", "negative": "", "answer": "不补零、不补默认价、不跨档借用；不能核实的条件不能推荐。"},
    {"source": "渠道口径回归案例", "kind": "case", "key": "标题解析", "aliases": "17pm、17promax、一加9rt、8+128、95新", "negative": "", "answer": "17pm可解析为iPhone 17 Pro Max；一加9rt是安卓一加；8+128保留为完整容量；95新不能直接当成靓机。"},
    {"source": "定级回归案例", "kind": "case", "key": "否定与服务词", "aliases": "未换屏、碎屏险已买、主板无修、主板保修、轻微划痕", "negative": "", "answer": "这些案例均不产生对应故障命中；不能因为出现碎屏、主板、划痕字样就直接降级。"},
    {"source": "定级回归案例", "kind": "case", "key": "真实维修命中", "aliases": "换屏、换国产屏、压盖板、换主板、漏液、浸液", "negative": "", "answer": "换屏/压盖板通常为机况中，漏液为差，换主板为劣；最终还要看商户是否明确接受。"},
]


def _text(record: dict[str, Any]) -> str:
    return " ".join(str(record.get(field) or "") for field in ("key", "aliases", "negative", "answer")).casefold()


def search_trade_knowledge(arguments: dict[str, Any]) -> dict[str, Any]:
    query = arguments.get("query")
    kind = arguments.get("kind", "")
    limit = arguments.get("limit", 6)
    if not isinstance(query, str) or not query.strip() or len(query) > 160:
        raise ValueError("query must be non-empty text up to 160 characters")
    if kind not in {"", "term", "grading", "rule", "case"}:
        raise ValueError("invalid knowledge kind")
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("knowledge limit must be 1-10")
    terms = [term for term in re.split(r"[，,、\s]+", query.casefold()) if term]
    ranked = []
    for record in _RECORDS:
        if kind and record["kind"] != kind:
            continue
        score = sum(2 if term in record["key"].casefold() else 1 for term in terms if term in _text(record))
        if score:
            ranked.append((score, record))
    ranked.sort(key=lambda item: (-item[0], item[1]["source"], item[1]["key"]))
    return {"knowledge_version": KNOWLEDGE_VERSION, "query": query, "total": len(ranked),
            "results": [{**record, "score": score} for score, record in ranked[:limit]],
            "notice": "仅包含已确认或已发布的业务知识；行情等价关系不能直接替代求购条件。"}
