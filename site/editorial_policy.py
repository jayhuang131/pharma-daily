# -*- coding: utf-8 -*-
"""晨报编辑分级 v1：把离线试跑规则用于发布前的展示分流。

原始 pharma_final.json 不改；返回主晨报 view、次级简报列表和统计。
"""
from __future__ import annotations
import copy, json, re
from pathlib import Path

INDEPENDENT = {"endpoints news", "stat news", "fierce biotech", "fierce pharma", "biopharma dive", "pharmaceutical executive", "bioscience", "biospace", "firstword pharma", "pharmaphorum", "gen", "drug discovery news", "cancer network", "urotoday", "oncology nursing news"}
INDUSTRY_PORTAL = {"bydrug", "摩熵医药", "geneonline", "中国医药创新促进会"}
FINANCIAL = {"证券之星", "yahoo finance", "simply wall st", "东方财富", "新浪财经_金融信息服务商", "财富号", "雪球", "investor's business daily", "biggo finance", "财联社", "中财网", "proactive financial news", "finviz"}
GENERAL_MEDIA = {"euronews.com", "science daily", "scientific american", "搜狐网", "新浪网", "新华网", "中国经济网", "江苏省委新闻网", "上海浦东", "澎湃新闻", "环球网", "人民日报", "央视网"}
COMPANY_DISCLOSURE = {"business wire", "prnewswire biotech", "sec edgar", "recursion ir"}
REGISTRY = {"clinicaltrials.gov"}
LITERATURE = {"europe pmc", "nat rev drug discovery", "nature medicine", "lancet"}
OFFICIAL_HINTS = ("人民政府", "国家药监局", "药品监督管理局", "卫生健康委员会", "医疗保障局", "科学技术部", "工业和信息化厅", "国资委", "市场监督管理局", "投资促进服务中心", "金融委员会", "经济开发区", "经济技术开发区", "经开区", "亦庄", "园区管理委员会", "药品审评中心", "疾病预防控制局")
FEATURE_EVENTS = {"marketing_approval", "clinical_result", "clinical_clearance", "marketing_application", "trial_safety_action", "ip_litigation", "mna", "bd_license"}

def _norm(s): return re.sub(r"\s+", " ", str(s or "")).strip().lower()

def source_type(name):
    n = _norm(name); raw = str(name or "")
    if n in REGISTRY: return "trial_registry"
    if n in LITERATURE: return "literature_index"
    if n in COMPANY_DISCLOSURE: return "company_disclosure"
    if n in INDEPENDENT: return "independent_specialist"
    if n in INDUSTRY_PORTAL: return "industry_portal"
    if n in FINANCIAL: return "financial_media"
    if n in GENERAL_MEDIA: return "general_media"
    if any(h.lower() in n or h.lower() in raw for h in OFFICIAL_HINTS): return "official_primary"
    return "other"

def classify_event(item):
    t = _norm(str(item.get("title", "")) + " " + str(item.get("summary", "")))
    market_noise = r"基金份额|重仓股|基金提醒|股价|市值管理|股东回报|stock (?:falls|still|vaults)|stock.*pricey|fell while sales rose|holders got wrong|券商聚焦|维持.*评级|record low.*valuation|市值差距"
    if re.search(market_noise, t, re.I):
        if re.search(r"meets? .*endpoint|top-?line|data are (?:uneven|positive)|clinical (?:data|results?)|trial results?", t, re.I): return "clinical_result"
        return "market_commentary"
    rules = [
      ("non_sector", r"智能戒指|oura|智能可穿戴"),
      ("promotional_ranking", r"品牌竞争力|荣登.*榜|topgbr|获奖|榜单"),
      ("political_gossip", r"calls .*administration.*joke|former hhs spokesperson"),
      ("profile", r"金融人竟是|帮上千家.*贷款|拿到.*亿元贷款"),
      ("clinical_clearance", r"获批临床|获.*临床.*(?:许可|批准|入场券)|临床试验(?:申请|许可).*(?:批准|获得)|fda (?:clears|grants).*trial"),
      ("marketing_application", r"申报上市|上市申请.*受理|上市许可申请.*受理|new drug application.*accept|nda (?:accepted|acceptance)|bla.*accept"),
      ("marketing_approval", r"获批上市|批准.*上市|approved by fda|fda (?:approves|approval)|secures approvals|获fda批准|正式获批|获批！"),
      ("trial_safety_action", r"pauses enrollment|halts enrollment|holds? .*trial|暂停.*试验|临床试验暂停|clinical hold"),
      ("clinical_result", r"top-line|topline|top line|meets? .*endpoint|data are|early clinical trial.*results?|phase\s*(?:1|2|3|i{1,3}|ii|iii).*results?|trial results?|mixed reception|cancer drug.*breakthrough"),
      ("trial_setup", r"伦理批件|伦理委员会|扩大.*临床试验|expand.*trial|enrollment.*(?:begins|starts)"),
      ("ip_litigation", r"wins appeal|patent (?:case|litigation)|专利.*(?:胜诉|诉讼)|antitrust rules?"),
      ("mna", r"收购|acquire|acquisition|merger|并购"),
      ("bd_license", r"许可(?:、|与|协议)|licens|collaboration|合作与许可|商业化进程|敲定.*bd|对外授权"),
      ("policy_change", r"首发价格|医保准入|优先审评|单独序列|审评审批|定价.*挂网|药品首发|医保政策|trial modernization|genetic privacy"),
      ("earnings_business", r"前三季度.*赚|盈利|营收|sales rose|earnings|annual report|业绩"),
      ("industry_analysis", r"preview|outlook|盘点|in review|developments.*should know|breaks out|strategy|投资策略|interview|q&a|ai drug discovery|ai.*platform|launch|supply chain"),
      ("routine_government", r"名单的公示|审核结果|兑现.*公示|资助.*公示|拨付.*资金|入库名单"),
      ("local_promotion", r"到访|调研|座谈|对接会|交流合作|搭建对接平台|产业联盟|大会.*举行|赛事|获批成立|人才市场"),
      ("trial_registration", r"^a study|study to|clinical trial of|randomized clinical trial|comparison of|assessment following"),
    ]
    st = source_type(item.get("source"))
    if st == "trial_registry": return "trial_registration"
    for label, pattern in rules:
        if re.search(pattern, t, re.I): return label
    if st == "literature_index": return "literature_record"
    if t.startswith("opinion:") or "读者观点" in t or "hottest takes" in t: return "opinion"
    return "industry_misc"

def auto_triage(item):
    event = classify_event(item); st = source_type(item.get("source")); text = _norm(str(item.get("title", "")) + " " + str(item.get("summary", "")))
    if event in {"market_commentary", "non_sector", "promotional_ranking", "political_gossip", "profile"}: return "drop", event, st
    if st == "trial_registry": return "downrank", event, st
    if st == "literature_index": return "downrank", event, st
    if event in {"routine_government", "local_promotion"}: return "downrank", event, st
    if re.search(r"投资策略|券商|评级|目标价", text) or (st == "financial_media" and event not in FEATURE_EVENTS): return "downrank", event, st
    if re.search(r"opinion:|读者观点|hottest takes|q&a with", text): return "downrank", event, st
    if event in FEATURE_EVENTS and st in {"independent_specialist", "official_primary", "company_disclosure"}: return "feature_candidate", event, st
    if event == "industry_analysis" and st in {"independent_specialist", "industry_portal"}: return "keep", event, st
    return "keep", event, st

def load_manual(path=None):
    path = Path(path) if path else Path(__file__).with_name("editorial_decisions.json")
    if not path.is_file(): return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw.get("decisions", {}) if isinstance(raw.get("decisions"), dict) else {}
    except Exception: return {}

def editorial_view(data, manual=None):
    manual = manual or {}; date = data.get("reportDate"); view = {key: value for key, value in data.items() if key != "sections"}; primary_sections = []; secondary = []; stats = {"feature_candidate": 0, "keep": 0, "downrank": 0, "drop": 0}
    for si, section in enumerate(data.get("sections", [])):
        kept = []
        for ii, original in enumerate(section.get("items", [])):
            decision, event, st = auto_triage(original); note = ""
            if date == "2026-12-31" and f"{si}-{ii}" in manual:
                m = manual[f"{si}-{ii}"]; decision = m.get("decision", decision); event = m.get("event", event); note = m.get("note", "")
            stats[decision] = stats.get(decision, 0) + 1
            item = dict(original); item.update({"editorial_decision": decision, "editorial_event": event, "editorial_source_type": st, "editorial_note": note})
            if decision in ("feature_candidate", "keep"): kept.append(item)
            elif decision == "downrank":
                row = dict(item); row.update({"sectionLabel": section.get("label", ""), "sectionIndex": si, "origIndex": ii}); secondary.append(row)
        if kept: primary_sections.append({"label": section.get("label", ""), "items": kept})
    view["sections"] = primary_sections; stats["secondary"] = len(secondary); return view, secondary, stats
