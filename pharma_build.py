#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生物医药晨报 v2 静态站点生成器。

输入仍是原流水线生成的 pharma_final.json，输出：
  index.html / latest.html / archive.html / report-YYYY-MM-DD.html
  archive_meta.json / weekly.html（兼容旧地址的跳转页）

设计约束：
  * 只用 Python 标准库，可由原 auto_build.py 直接调用。
  * 内容直接写入 HTML，不依赖浏览器执行脚本才看得见新闻。
  * 所有外部文本统一转义；外部链接仅允许 http/https。
  * 不生成同步令牌界面，不把运行指标展示给读者。
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
import tempfile
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import editorial_policy as editorial


ROOT = Path(__file__).resolve().parent
ASSET_SOURCE = ROOT / "assets"
SITE_URL = "https://pharmadaily.cloud"
EDITORIAL_VERSION = "2"
_WARNED: set[str] = set()

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
MONTHS_EN = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
SECTION_ACCENTS = ["#bf5a43", "#0d6d65", "#a66a21", "#356688", "#557d54", "#6d5a90", "#8d6039", "#377783"]

# 只影响首页“主头条／本期重点”的候选排序，不删除全文流里的任何条目。
# 首页位置很稀缺，行情播客、基金份额、品牌榜单、与医药无关的消费电子 IPO
# 不应仅因发布时间最新就占据重点位；后续仍可在全文流中查阅。
_EXCLUDE_FROM_PICKS = re.compile(
    r"\betf\b|基金份额|重仓股|基金提醒|基金持仓|股价|市值管理|股东回报|股票估值|"
    r"\bstock\b|fell while sales rose|still looks pricey|"
    r"oura|智能戒指|品牌竞争力|topgbr|荣登.*榜|榜单|获奖|银行贷款|拿到.*贷款|"
    r"former hhs spokesperson.*joke|calls .*administration.*joke",
    re.I,
)
_PROMO_TITLE = re.compile(r"攻克|直击|重磅|利好|就在刚刚|强强联合|入场券|王炸|炸裂|暴涨|暴跌|[!！]$")
_SOURCE_PENALTY = {
    "simply wall st": 30,
    "yahoo finance": 30,
    "证券之星": 35,
    "搜狐网": 18,
    "proactive financial news": 12,
    "oncology nursing news": 8,
}

EXTERNAL_ICON = (
    '<svg viewBox="0 0 16 16" fill="none" aria-hidden="true">'
    '<path d="M6 3h7v7M13 3 5 11M11 9v3a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h3" '
    'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

ARROW_ICON = (
    '<svg viewBox="0 0 16 16" fill="none" aria-hidden="true">'
    '<path d="M3 8h10M9 4l4 4-4 4" stroke="currentColor" stroke-width="1.7" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

BRAND_MARK = (
    '<svg class="brand-mark" viewBox="0 0 48 48" aria-hidden="true">'
    '<rect width="48" height="48" rx="11" fill="#084c49"/>'
    '<path d="M10 29a14 14 0 0 1 28 0" fill="#f5efe0"/>'
    '<path d="M8 29h32" fill="none" stroke="#f5efe0" stroke-width="2.5" stroke-linecap="round"/>'
    '<circle cx="34.5" cy="14" r="3" fill="#e99079"/></svg>'
)

BRAND_MARK_FOOTER = BRAND_MARK.replace('fill="#084c49"', 'fill="#0d6d65"')

FOCUS_ICON = (
    '<svg class="search-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">'
    '<circle cx="8.5" cy="8.5" r="5.5" stroke="currentColor" stroke-width="1.7"/>'
    '<path d="m13 13 4 4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>'
)

INFO_ICON = (
    '<svg viewBox="0 0 20 20" fill="none" aria-hidden="true">'
    '<circle cx="10" cy="10" r="8" stroke="currentColor" stroke-width="1.6"/>'
    '<path d="M10 9v5M10 6.2v.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>'
)

BOOKMARK_ICON = (
    '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5.5 3.5h9a1 1 0 0 1 1 1V17l-5.5-3.2L4.5 17V4.5a1 1 0 0 1 1-1Z"/></svg>'
)


class BuildError(RuntimeError):
    """输入数据或输出校验失败。"""


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def safe_url(value: Any) -> str:
    raw = str(value or "").strip()
    try:
        parsed = urlparse(raw)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return raw
    except ValueError:
        pass
    return "#"


def parse_date(date_str: str) -> datetime:
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except (TypeError, ValueError) as exc:
        raise BuildError(f"reportDate 不是有效 YYYY-MM-DD 日期: {date_str!r}") from exc


def parse_iso(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def format_beijing(value: Any) -> str:
    dt = parse_iso(value)
    if dt is None:
        return "时间未标注"
    bj = dt.astimezone(timezone(timedelta(hours=8)))
    return f"{bj.month}月{bj.day}日 {bj.hour:02d}:{bj.minute:02d}"


def format_window(window: str) -> str:
    parts = re.split(r"\s*[~～至]\s*", str(window or "").strip())
    if len(parts) == 2:
        try:
            a = datetime.strptime(parts[0], "%Y-%m-%d")
            b = datetime.strptime(parts[1], "%Y-%m-%d")
            if a.year == b.year:
                return f"{a.month} 月 {a.day} 日至 {b.month} 月 {b.day} 日"
        except ValueError:
            pass
    return str(window or "本期")


def has_han(value: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", value))


def weekday(date_str: str) -> str:
    return WEEKDAYS[parse_date(date_str).weekday()]


def validate_data(data: Any) -> None:
    if not isinstance(data, dict):
        raise BuildError("输入 JSON 顶层必须是对象")
    date_str = data.get("reportDate")
    parse_date(date_str)
    if not isinstance(data.get("window"), str) or not data["window"].strip():
        raise BuildError("缺少 window 数据窗口")
    sections = data.get("sections")
    if not isinstance(sections, list) or not sections:
        raise BuildError("sections 必须是非空数组")
    seen = set()
    total = 0
    for si, section in enumerate(sections):
        if not isinstance(section, dict) or not clean(section.get("label")):
            raise BuildError(f"sections[{si}] 缺少 label")
        items = section.get("items")
        if not isinstance(items, list):
            raise BuildError(f"sections[{si}].items 必须是数组")
        for ii, item in enumerate(items):
            where = f"sections[{si}].items[{ii}]"
            if not isinstance(item, dict):
                raise BuildError(f"{where} 必须是对象")
            for field in ("title", "source", "summary", "url", "time"):
                if not clean(item.get(field)):
                    raise BuildError(f"{where} 缺少 {field}")
            if safe_url(item.get("url")) == "#":
                raise BuildError(f"{where}.url 不是 http/https 链接: {item.get('url')!r}")
            if parse_iso(item.get("time")) is None:
                raise BuildError(f"{where}.time 不是有效 ISO 时间: {item.get('time')!r}")
            url = clean(item.get("url"))
            if url in seen:
                raise BuildError(f"{where} 与本期其他条目 URL 重复: {url[:100]}")
            seen.add(url)
            total += 1
    if total == 0:
        raise BuildError("本期没有任何条目，拒绝覆盖已有站点")


def flatten(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for si, section in enumerate(data["sections"]):
        label = clean(section["label"])
        for ii, raw in enumerate(section["items"]):
            item = dict(raw)
            item.update(
                {
                    "key": f"{si}-{ii}",
                    "sectionIndex": si,
                    "sectionLabel": label,
                    "origIndex": ii,
                }
            )
            rows.append(item)
    return rows


def _match_item(rows: list[dict[str, Any]], rule: dict[str, Any]) -> dict[str, Any] | None:
    prefix = clean(rule.get("match_title_prefix"))
    exact_url = str(rule.get("match_url") or "").strip()
    for row in rows:
        if exact_url and row["url"] == exact_url:
            return row
        if prefix and str(row["title"]).startswith(prefix):
            return row
    return rows[0] if rule.get("match_index") == 0 else None


def _warn_once(message: str) -> None:
    if message not in _WARNED:
        _WARNED.add(message)
        print("[editorial] " + message, file=sys.stderr)


def _pick_quality(row: dict[str, Any]) -> int:
    """自动编排的保守降权；只用于挑首页位置，不是对事实的判定。"""
    penalty = _SOURCE_PENALTY.get(clean(row.get("source")).lower(), 0)
    if _PROMO_TITLE.search(clean(row.get("title"))):
        penalty += 8
    return (50 if row.get("editorial_decision") == "feature_candidate" else 0) - penalty


def _pick_display(item: dict[str, Any], rule: dict[str, Any] | None = None) -> dict[str, Any]:
    rule = rule or {}
    display_title = clean(rule.get("title")) or clean(item["title"])
    lines = rule.get("title_lines")
    if lines is not None:
        if not isinstance(lines, list) or not lines or any(not clean(x) for x in lines):
            lines = None
        else:
            lines = [clean(x) for x in lines]
    return {
        "item": item,
        "title": display_title,
        "title_lines": lines,
        "accent": clean(rule.get("accent")) or None,
        "summary": clean(rule.get("summary")) or clean(item["summary"]),
        "category": clean(rule.get("category")) or clean(item["sectionLabel"]),
        "curated": bool(rule),
    }


def choose_picks(data: dict[str, Any], rows: list[dict[str, Any]], overrides: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """返回主头条与三条以内导读。

    没有人工编辑稿时，按前端生成器已有的主题顺序，每个主题取最新一条，
    只调整展示顺序，不自动改写标题、不下医学结论。
    """
    by_section: OrderedDict[int, list[dict[str, Any]]] = OrderedDict()
    for row in rows:
        by_section.setdefault(row["sectionIndex"], []).append(row)
    ordered: list[dict[str, Any]] = []
    for section_rows in by_section.values():
        eligible = [row for row in section_rows if not _EXCLUDE_FROM_PICKS.search(clean(row.get("title")) + " " + clean(row.get("summary")))]
        candidates = eligible or section_rows  # 整栏都被降权时仍要能出刊，不让首页空白
        candidates.sort(
            key=lambda row: (
                _pick_quality(row),
                parse_iso(row["time"]) or datetime.min.replace(tzinfo=timezone.utc),
            ),
            reverse=True,
        )
        ordered.append(candidates[0])
    eligible_urls = {
        row["url"] for row in rows
        if not _EXCLUDE_FROM_PICKS.search(clean(row.get("title")) + " " + clean(row.get("summary")))
    }
    ordered.extend(row for row in rows if row["url"] in eligible_urls and row not in ordered)

    date_overrides = overrides.get(data["reportDate"], {}) if isinstance(overrides, dict) else {}
    lead_rule = date_overrides.get("lead") if isinstance(date_overrides, dict) else None
    if isinstance(lead_rule, dict):
        matched = _match_item(rows, lead_rule)
        if matched is None:
            _warn_once(f"{data['reportDate']} 主头条未匹配，使用自动选择")
            lead = _pick_display(ordered[0])
        else:
            lead = _pick_display(matched, lead_rule)
    else:
        lead = _pick_display(ordered[0])

    briefs: list[dict[str, Any]] = []
    brief_rules = date_overrides.get("briefs") if isinstance(date_overrides, dict) else None
    if isinstance(brief_rules, list):
        for rule in brief_rules[:3]:
            if not isinstance(rule, dict):
                continue
            matched = _match_item(rows, rule)
            if matched is None:
                _warn_once(f"{data['reportDate']} 导读 {rule.get('match_title_prefix', '')!r} 未匹配，忽略")
                continue
            if matched["url"] == lead["item"]["url"]:
                continue
            briefs.append(_pick_display(matched, rule))
    else:
        for item in ordered:
            if item["sectionIndex"] == lead["item"]["sectionIndex"]:
                continue
            if len(briefs) >= 3:
                break
            briefs.append(_pick_display(item))
        for item in ordered:
            if len(briefs) >= 3:
                break
            if item["url"] != lead["item"]["url"] and all(x["item"]["url"] != item["url"] for x in briefs):
                briefs.append(_pick_display(item))
    return lead, briefs


def masthead_header(date_str: str, active: str) -> str:
    dt = parse_date(date_str)
    if active == "home":
        cta_href, cta_label = "latest.html", "阅读本期晨报"
    elif active == "today":
        cta_href, cta_label = "archive.html", "查看往期存档"
    else:
        cta_href, cta_label = "latest.html", "阅读本期晨报"
    links = [
        ("index.html", "首页", "home"),
        ("latest.html", "今日晨报", "today"),
        ("archive.html", "往期存档", "archive"),
        ("index.html#about", "关于晨报", "about"),
    ]
    nav = []
    for href, label, key in links:
        current = ' aria-current="page"' if key == active else ""
        nav.append(f'<a class="nav-link" href="{href}"{current}>{label}</a>')
    edition = f"{dt:%Y.%m.%d} · 每日版" if active != "archive" else "ARCHIVE · " + str(dt.year)
    return f'''<a class="skip-link" href="#main">跳到主要内容</a>
  <div class="utility-bar"><div class="container utility-inner"><span>{dt.year}年{dt.month}月{dt.day}日 · {weekday(date_str)} · 北京时间</span><span class="utility-right">创新药与生物医药产业 · 每日晨间简报</span></div></div>
  <header class="masthead"><div class="container masthead-inner">
    <a class="brand" href="index.html" aria-label="生物医药晨报首页">{BRAND_MARK}<span class="brand-copy"><span class="brand-cn">生物医药晨报</span><span class="brand-en">Biopharma Daily Brief</span></span></a>
    <div class="masthead-side"><span class="masthead-line">读懂创新药的下一步</span><a class="header-cta" href="{cta_href}">{cta_label} {ARROW_ICON}</a></div>
  </div></header>
  <nav class="primary-nav" aria-label="主导航"><div class="container nav-inner">{''.join(nav)}<span class="nav-spacer"></span><span class="nav-edition">{edition}</span></div></nav>'''


def site_footer(date_str: str, total: int, secondary: int = 0) -> str:
    count_text = f"主晨报 {total} 条" + (f" · 次级简报 {secondary} 条" if secondary else "")
    return f'''<footer class="site-footer">
    <div class="container footer-main">
      <div class="footer-brand"><a class="brand" href="index.html" aria-label="生物医药晨报首页">{BRAND_MARK_FOOTER}<span class="brand-copy"><span class="brand-cn">生物医药晨报</span><span class="brand-en">Biopharma Daily Brief</span></span></a><p class="footer-tagline">创新药与生物医药产业每日简报。以公开信息为起点，为产业观察提供清晰入口。</p></div>
      <div><p class="footer-title">快速导航</p><div class="footer-links"><a href="index.html">首页</a><a href="latest.html">今日晨报</a><a href="archive.html">往期存档</a><a href="index.html#about">关于晨报</a></div></div>
      <div class="footer-disclosure-wrap"><p class="footer-title">内容说明</p><p class="footer-disclosure">本站聚合公开来源并作中文摘要，不代替原始披露。AI 辅助摘要可能存在延迟或误差，请以来源原文为准。内容仅供产业信息参考，不构成医疗、投资或法律建议。</p></div>
    </div>
    <div class="container footer-bottom"><span>© {parse_date(date_str).year} 生物医药晨报</span><span>{date_str} 刊 · {count_text}</span></div>
  </footer>'''


def html_document(title: str, description: str, canonical: str, body: str, structured: dict[str, Any] | None = None) -> str:
    ld = ""
    if structured:
        payload = json.dumps(structured, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        ld = f'<script type="application/ld+json">{payload}</script>\n  '
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <meta name="theme-color" content="#102d38">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  <link rel="canonical" href="{esc(canonical)}">
  <meta property="og:locale" content="zh_CN"><meta property="og:type" content="website"><meta property="og:site_name" content="生物医药晨报"><meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(description)}"><meta property="og:url" content="{esc(canonical)}">
  <meta name="twitter:card" content="summary"><meta name="twitter:title" content="{esc(title)}"><meta name="twitter:description" content="{esc(description)}">
  <link rel="icon" href="assets/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="assets/styles.css">
  {ld}</head>
<body>
{body}
</body>
</html>
'''


def lead_title_html(lead: dict[str, Any], tag: str, hero_id: str = "") -> str:
    title = clean(lead["title"])
    lines = lead.get("title_lines")
    if lines:
        inner = "".join(f'<span class="title-line">{esc(line)}</span>' for line in lines)
    else:
        inner = esc(title)
    accent = f'<span class="title-accent">{esc(lead["accent"])}</span>' if lead.get("accent") else ""
    classes = ["lead-title"]
    if not lines:
        if not has_han(title) and re.search(r"[A-Za-z]{4,}", title):
            classes.append("is-latin")
        if len(title) > 34:
            classes.append("is-long-auto")
    attrs = f' class="{" ".join(classes)}"'
    if hero_id:
        attrs += f' id="{esc(hero_id)}"'
    return f'<{tag}{attrs}>{inner}{accent}</{tag}>'


def lead_article_html(lead: dict[str, Any], mode: str) -> str:
    item = lead["item"]
    item_dt = parse_iso(item["time"]).astimezone(timezone(timedelta(hours=8)))
    title = lead_title_html(lead, "h1" if mode == "home" else "h2", "lead-title" if mode == "home" else "")
    url = esc(safe_url(item["url"]))
    if mode == "home":
        actions = f'<a class="btn btn-light" href="latest.html#sec-{item["sectionIndex"]}">查看本期晨报 {ARROW_ICON}</a><a class="btn btn-outline-light" id="lead-original-link" href="{url}" target="_blank" rel="noopener noreferrer">阅读原文</a>'
    else:
        actions = f'<a class="btn btn-light" href="#article-lead">查看收录摘要 {ARROW_ICON}</a>'
    return f'''<article class="lead-feature">
          <div class="lead-top"><p class="eyebrow on-dark">本期头条 · {esc(lead["category"])}</p><span class="lead-date">{item_dt.day:02d} {MONTHS_EN[item_dt.month - 1]} {item_dt.year}</span></div>
          {title}
          <p class="lead-summary">{esc(lead["summary"])}</p>
          <div class="lead-bottom"><div class="meta-line"><span class="meta-source">{esc(item["source"])}</span><span class="meta-sep"></span><time datetime="{esc(item["time"])}">北京时间 {esc(format_beijing(item["time"]))}</time></div><div class="lead-actions">{actions}</div></div>
        </article>'''


def briefs_html(briefs: list[dict[str, Any]]) -> str:
    chunks = []
    for index, brief in enumerate(briefs, 1):
        item = brief["item"]
        chunks.append(
            f'<article class="brief-item"><span class="brief-num" aria-hidden="true">{index:02d}</span><div><span class="brief-cat">{esc(brief["category"])}</span>'
            f'<h3 class="brief-title"><a href="{esc(safe_url(item["url"]))}" target="_blank" rel="noopener noreferrer">{esc(brief["title"])}</a></h3>'
            f'<p class="brief-summary">{esc(brief["summary"])}</p><div class="meta-line"><span class="meta-source">{esc(item["source"])}</span><span class="meta-sep" aria-hidden="true"></span><time datetime="{esc(item["time"])}">{esc(format_beijing(item["time"]))}</time></div></div></article>'
        )
    return "".join(chunks)


def source_count(rows: list[dict[str, Any]]) -> int:
    return len({clean(row.get("source")) for row in rows})


def render_home(data: dict[str, Any], overrides: dict[str, Any]) -> str:
    date_str = data["reportDate"]
    view, secondary, stats = editorial.editorial_view(data, editorial.load_manual())
    rows = flatten(view)
    lead, briefs = choose_picks(data, rows, overrides)
    total, sources = len(rows), source_count(rows)
    secondary_count = len(secondary)
    topics = "".join(
        f'<a class="topic-card" href="latest.html#sec-{i}"><span class="topic-top"><span class="topic-count">{len(section["items"])}</span><span class="topic-unit">条</span></span><span class="topic-name">{esc(section["label"])}</span></a>'
        for i, section in enumerate(view["sections"])
    )
    body = f'''{masthead_header(date_str, "home")}
  <main id="main" class="home-main"><div class="container">
      <div class="edition-ribbon"><span><strong>{date_str}</strong><span class="dot">/</span>本期晨报已发布</span><span><span class="nowrap">收录时间窗 {esc(format_window(data["window"]))}</span> <span class="dot">·</span> <span class="nowrap">主晨报 {total} 条</span> <span class="dot">·</span> <span class="nowrap">次级简报 {secondary_count} 条</span></span></div>
      <section class="home-hero" aria-labelledby="lead-title">{lead_article_html(lead, "home")}<aside class="brief-panel" aria-labelledby="highlights-title"><div class="panel-heading"><h2 id="highlights-title">本期重点</h2><span>IN THIS ISSUE</span></div><div class="brief-list">{briefs_html(briefs)}</div></aside></section>
      <section class="home-index" aria-labelledby="index-title"><div class="section-heading"><div><p class="eyebrow">Issue Index</p><h2 id="index-title">按主题浏览本期</h2></div><p>从监管、临床到商业化，主晨报按 {len(view["sections"])} 个主题编排；试验登记、地方简讯与观点另入次级简报。</p></div><div class="topic-grid">{topics}</div></section>
      <section class="about-brief" id="about" aria-labelledby="about-title"><div><p class="eyebrow">About the Brief</p><h2 id="about-title">关于这份晨报</h2><p class="about-intro">为生物医药从业者整理每日公开信息，把分散的研发、临床、监管与产业动态放回同一张地图。</p></div><div class="principle-grid"><div class="principle"><span class="principle-num">01 / FOCUS</span><h3>专注创新药</h3><p>围绕研发、临床试验、审批、交易、政策与园区产业，让信息服务于产业判断。</p></div><div class="principle"><span class="principle-num">02 / SOURCE</span><h3>每条都有出处</h3><p>标明原始来源与收录时间，读者可以直接查阅原文，核对关键数据与表述。</p></div><div class="principle"><span class="principle-num">03 / CLARITY</span><h3>透明使用 AI</h3><p>中文速览由 AI 辅助生成，可能存在遗漏或误差；涉及研发与投资决策时，请以原始信源为准。</p></div></div></section>
    </div></main>
  {site_footer(date_str, total, secondary_count)}'''
    desc = f"生物医药晨报 {date_str}：主晨报 {total} 条创新药与生物医药核心动态，另有 {secondary_count} 条次级简报。"
    structured = {"@context": "https://schema.org", "@type": "WebSite", "name": "生物医药晨报", "alternateName": "Biopharma Daily Brief", "url": SITE_URL + "/", "inLanguage": "zh-CN"}
    return html_document(f"生物医药晨报｜{date_str} 创新药与生物医药产业简报", desc, SITE_URL + "/", body, structured)


def story_card_html(data: dict[str, Any], section_index: int, item_index: int, item: dict[str, Any], lead_key: str) -> str:
    key = f"{section_index}-{item_index}"
    title = clean(item["title"])
    classes = ["story-title"]
    if len(title) > 92:
        classes.append("is-long")
    elif not has_han(title) and re.search(r"[A-Za-z]{4,}", title):
        classes.append("is-latin")
    article_id = ' id="article-lead"' if key == lead_key else ""
    url = esc(safe_url(item["url"]))
    source = esc(item["source"])
    return f'''<article class="story-card"{article_id} data-key="{esc(data["reportDate"] + ":" + key)}"><div class="story-meta"><span class="story-source">{source}</span><span aria-hidden="true">·</span><time class="story-time" datetime="{esc(item["time"])}">{esc(format_beijing(item["time"]))} 北京时间</time></div><h3 class="{" ".join(classes)}">{esc(title)}</h3><p class="story-summary">{esc(clean(item["summary"]))}</p><div class="story-foot"><a class="read-link" href="{url}" target="_blank" rel="noopener noreferrer">查看原文 {EXTERNAL_ICON}</a><button class="fav-btn" type="button" aria-pressed="false" aria-label="收藏：{esc(title)}">{BOOKMARK_ICON}<span class="fav-label">收藏</span></button></div></article>'''


def secondary_html(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    cards = []
    for row in rows:
        cards.append(
            f'<article class="secondary-item"><div class="secondary-meta"><span class="secondary-section">{esc(row.get("sectionLabel", ""))}</span><span>{esc(row.get("source", ""))}</span><span aria-hidden="true">·</span><time datetime="{esc(row.get("time", ""))}">{esc(format_beijing(row.get("time")))} 北京时间</time></div>'
            f'<h3><a href="{esc(safe_url(row.get("url")))}" target="_blank" rel="noopener noreferrer">{esc(clean(row.get("title")))}</a></h3><p>{esc(clean(row.get("summary")))} </p></article>'
        )
    return f'<section class="secondary-wire" aria-labelledby="secondary-title"><div class="secondary-head"><p class="eyebrow">More Briefs</p><h2 id="secondary-title">次级简报</h2><p>试验登记、地方政务、园区简讯、专业综述与观点。低于主晨报优先级，仍标明来源便于按需查阅。</p></div><div class="secondary-grid">{"".join(cards)}</div></section>'


def render_report(data: dict[str, Any], overrides: dict[str, Any], is_latest: bool) -> str:
    date_str = data["reportDate"]
    dt = parse_date(date_str)
    view, secondary, stats = editorial.editorial_view(data, editorial.load_manual())
    rows = flatten(view)
    lead, briefs = choose_picks(data, rows, overrides)
    total, sources = len(rows), source_count(rows)
    secondary_count = len(secondary)
    lead_key = f'{lead["item"]["sectionIndex"]}-{lead["item"]["origIndex"]}'
    section_labels = "、".join(clean(section["label"]) for section in view["sections"])

    outline = "".join(f'<a class="outline-link" href="#sec-{i}"><span>{esc(section["label"])}</span><span class="n">{len(section["items"])}</span></a>' for i, section in enumerate(view["sections"]))
    stream_parts = []
    for si, section in enumerate(view["sections"]):
        ordered = sorted(enumerate(section["items"]), key=lambda pair: (parse_iso(pair[1]["time"]) or datetime.min.replace(tzinfo=timezone.utc), -pair[0]), reverse=True)
        cards = "".join(story_card_html(data, si, ii, item, lead_key) for ii, item in ordered)
        stream_parts.append(f'''<section class="stream-section" id="sec-{si}" aria-labelledby="sec-title-{si}" style="--section-accent:{SECTION_ACCENTS[si % len(SECTION_ACCENTS)]}"><div class="section-bar"><span class="section-index" aria-hidden="true">{si + 1:02d}</span><h2 id="sec-title-{si}">{esc(section["label"])}</h2><span class="section-count">{len(section["items"])} 条</span><span class="section-rule" aria-hidden="true"></span></div><div class="story-grid">{cards}</div></section>''')
    stream = "".join(stream_parts)
    canonical = SITE_URL + ("/latest.html" if is_latest else f"/report-{date_str}.html")
    desc = f"生物医药晨报 {date_str} 刊：主晨报 {total} 条核心产业动态、{sources} 个信息来源，另有 {secondary_count} 条次级简报。"

    body = f'''{masthead_header(date_str, "today")}
  <main id="main" class="issue-main"><div class="container">
      <header class="issue-head"><div><p class="eyebrow">Daily Briefing · Issue {date_str}</p><div class="issue-title-row"><h1 class="issue-title">今日晨报</h1><span class="issue-date-cn">{dt.month}月{dt.day}日 · {weekday(date_str)}</span></div><p class="issue-deck">本期从 {esc(format_window(data["window"]))}公开信息中筛选主晨报 {total} 条，按{esc(section_labels)}等主题编排；另有 {secondary_count} 条进入次级简报。</p></div><div class="issue-facts" aria-label="本期数据"><div class="fact"><strong id="fact-total">{total}</strong><span>条主晨报</span></div><div class="fact"><strong id="fact-sources">{sources}</strong><span>个信息来源</span></div><div class="fact"><strong>{secondary_count}</strong><span>条次级简报</span></div></div></header>
      <section class="daily-feature-wrap" aria-label="本期重点"><div class="home-hero">{lead_article_html(lead, "daily")}<aside class="brief-panel" aria-labelledby="daily-highlights-title"><div class="panel-heading"><h2 id="daily-highlights-title">本期重点</h2><span>IN THIS ISSUE</span></div><div class="brief-list">{briefs_html(briefs)}</div></aside></div></section>
      <div class="edition-layout"><aside class="edition-sidebar" aria-label="晨报检索与目录"><div class="sidebar-block"><p class="sidebar-label" id="search-label">检索本期</p><div class="search-wrap">{FOCUS_ICON}<label class="visually-hidden" for="search-input">搜索标题、摘要、来源或关键词</label><input class="search-input" id="search-input" type="search" autocomplete="off" placeholder="搜索公司、药品、关键词" aria-describedby="search-hint"><button class="search-clear" id="search-clear" type="button" aria-label="清空搜索" hidden>×</button></div><p class="search-hint" id="search-hint">在本期 {total} 条信息中检索</p></div><div class="sidebar-block"><p class="sidebar-label">本期目录</p><nav class="outline-list" id="outline-list" aria-label="本期栏目前往">{outline}</nav></div><div class="sidebar-block favorites-block"><p class="sidebar-label">我的收藏</p><button class="favorite-filter" id="favorite-filter" type="button" aria-pressed="false"><span>只看收藏</span><span class="count" id="favorite-count">0</span></button><p class="favorite-note">收藏仅保存在当前浏览器，可随时取消。</p></div></aside>
        <div class="stream-wrap"><div class="stream-head"><h2>主晨报</h2><div class="stream-status" id="stream-status" role="status" aria-live="polite">共 {total} 条，按主题编排</div></div><p class="ai-note">{INFO_ICON}<span>阅读提示：主晨报与次级简报由编辑分级规则 v1 分流，原始采集数据不改。中文速览由 AI 辅助生成，可能存在遗漏或误译；药物阶段、临床结果、交易金额与监管状态请以来源原文为准。</span></p><div class="empty-state" id="empty-state" role="status"><strong id="empty-title">没有找到匹配内容</strong><span id="empty-copy">试试更短的关键词，或清除搜索条件。</span></div><div id="edition-stream">{stream}</div>{secondary_html(secondary)}</div></div>
    </div></main>
  {site_footer(date_str, total, secondary_count)}
  <script src="assets/site.js" defer></script>'''
    structured = {"@context": "https://schema.org", "@type": "CollectionPage", "name": f"生物医药晨报 {date_str}", "url": canonical, "datePublished": date_str, "inLanguage": "zh-CN", "isPartOf": {"@type": "WebSite", "name": "生物医药晨报", "url": SITE_URL + "/"}}
    return html_document(f"今日晨报｜生物医药晨报 · {date_str}", desc, canonical, body, structured)


def render_archive(meta: dict[str, Any]) -> str:
    dates = sorted((d for d in meta if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)), reverse=True)
    if not dates:
        raise BuildError("archive_meta.json 中没有任何有效日期")
    latest_date = dates[0]
    groups: OrderedDict[str, list[str]] = OrderedDict()
    for date_str in dates:
        parse_date(date_str)
        groups.setdefault(date_str[:7], []).append(date_str)
    month_html = []
    for month_key, month_dates in groups.items():
        year, month = month_key.split("-")
        rows = []
        for date_str in month_dates:
            entry = meta[date_str]
            dt = parse_date(date_str)
            file_name = str(entry.get("file") or f"report-{date_str}.html")
            if not re.fullmatch(r"report-\d{4}-\d{2}-\d{2}\.html", file_name):
                raise BuildError(f"存档 {date_str} 的 file 字段不合法: {file_name!r}")
            total = int(entry.get("total", 0))
            secondary = int(entry.get("secondary", 0))
            count_line = f"主晨报 {total} 条" + (f" · 次级简报 {secondary} 条" if "secondary" in entry else "")
            day_weekday = clean(entry.get("weekday")) or weekday(date_str)
            is_current = date_str == latest_date
            rows.append(f'<a class="archive-row{" is-current" if is_current else ""}" href="{esc(file_name)}" aria-label="{esc(date_str + " " + day_weekday + "，" + count_line)}"><span class="archive-date"><span>{dt:%m.%d}</span><small>{esc(day_weekday)}</small></span><span class="archive-info"><strong>{dt.year}年{dt.month}月{dt.day}日 · 每日晨报</strong><span>{count_line}</span></span><span class="archive-action">{"阅读本期" if is_current else "查看当期"} {ARROW_ICON}</span></a>')
        month_html.append(f'<section class="archive-month" aria-labelledby="month-{month_key}"><div class="archive-month-head"><h2 id="month-{month_key}">{year}年{int(month)}月</h2><span>{len(month_dates)} 期</span></div>{"".join(rows)}</section>')
    latest_dt = parse_date(latest_date)
    body = f'''{masthead_header(latest_date, "archive")}
  <main class="archive-main"><div class="container"><header class="archive-intro"><div><p class="eyebrow">The Archive</p><h1>往期存档</h1><p>按日期回看每期晨报。用时间串联监管、临床与商业进展，追踪一条管线或一个赛道如何走到今天。</p></div><div class="archive-stamp">存档索引更新至 {latest_date}<br>共 {len(dates)} 期可回看</div></header><div class="archive-layout"><aside class="archive-side" aria-label="存档概览"><div class="archive-stat-main"><strong id="archive-total">{len(dates)}</strong><span>期已存档</span></div><p class="archive-note">当前存档覆盖 {parse_date(dates[-1]).year} 年 {parse_date(dates[-1]).month} 月至 {latest_dt.year} 年 {latest_dt.month} 月。点击任意日期，可回看当期收录内容。</p></aside><div class="archive-list" id="archive-list">{"".join(month_html)}</div></div></div></main>
  {site_footer(latest_date, int(meta[latest_date].get("total", 0)))}'''
    structured = {"@context": "https://schema.org", "@type": "CollectionPage", "name": "生物医药晨报往期存档", "url": SITE_URL + "/archive.html", "inLanguage": "zh-CN"}
    return html_document("往期存档｜生物医药晨报", f"生物医药晨报往期存档，共 {len(dates)} 期，按日期回看创新药研发、临床、监管、交易与政策动态。", SITE_URL + "/archive.html", body, structured)


def render_weekly_redirect(latest_date: str) -> str:
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="robots" content="noindex"><meta http-equiv="refresh" content="0; url=latest.html"><link rel="canonical" href="{SITE_URL}/latest.html"><title>查看最新晨报｜生物医药晨报</title></head><body><p>周度栏目正在重新规划，<a href="latest.html">请查看 {esc(latest_date)} 最新晨报</a>。</p></body></html>
'''


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def load_overrides(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[editorial] 无法读取 {path}: {exc}；使用自动编排", file=sys.stderr)
        return {}
    return data if isinstance(data, dict) else {}


def build(data: dict[str, Any], out_dir: Path, overrides: dict[str, Any] | None = None, manual: dict[str, Any] | None = None) -> dict[str, Any]:
    validate_data(data)
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    overrides = overrides or {}
    date_str = data["reportDate"]
    view, secondary, stats = editorial.editorial_view(data, editorial.load_manual() if manual is None else manual)
    rows = flatten(view)
    total = len(rows)
    secondary_count = len(secondary)

    report = render_report(data, overrides, is_latest=False)
    latest = render_report(data, overrides, is_latest=True)
    home = render_home(data, overrides)

    meta_path = out_dir / "archive_meta.json"
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta = loaded
        except Exception as exc:
            raise BuildError(f"现有 archive_meta.json 无法读取，拒绝覆盖: {exc}") from exc
    report_name = f"report-{date_str}.html"
    meta[date_str] = {"file": report_name, "total": total, "secondary": secondary_count, "filtered_out": stats.get("drop", 0), "weekday": weekday(date_str), "renderer": EDITORIAL_VERSION}
    archive = render_archive(meta)

    atomic_write(out_dir / report_name, report)
    atomic_write(out_dir / "latest.html", latest)
    atomic_write(out_dir / "index.html", home)
    atomic_write(out_dir / "archive.html", archive)
    atomic_write(out_dir / "archive_meta.json", json.dumps(meta, ensure_ascii=False, indent=1) + "\n")
    atomic_write(out_dir / "weekly.html", render_weekly_redirect(date_str))

    if not ASSET_SOURCE.is_dir():
        raise BuildError(f"找不到新版静态资源目录: {ASSET_SOURCE}")
    asset_targets = [out_dir / "assets"]
    site_dir = out_dir / "site"
    if site_dir.is_dir():
        asset_targets.append(site_dir / "assets")
    for target in asset_targets:
        if target.resolve() != ASSET_SOURCE.resolve():
            shutil.copytree(ASSET_SOURCE, target, dirs_exist_ok=True)

    # 产物自检：写完后重新读取，避免静默生成空页或旧版模板。
    for name in ("index.html", "latest.html", "archive.html", report_name):
        output = out_dir / name
        if not output.is_file() or output.stat().st_size < 1000:
            raise BuildError(f"产物校验失败: {name}")
    latest_text = (out_dir / "latest.html").read_text(encoding="utf-8")
    if date_str not in latest_text or "data-pipeline" in latest_text or "ms-badge" in latest_text:
        raise BuildError("latest.html 未通过版本或内容校验")
    return {"date": date_str, "total": total, "secondary": secondary_count, "sources": source_count(rows), "archive_count": len(meta), "out_dir": str(out_dir)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成生物医药晨报 v2 静态站点")
    parser.add_argument("input", nargs="?", default="pharma_final.json", help="输入数据，默认 pharma_final.json")
    parser.add_argument("--out-dir", default=str(ROOT), help="输出目录；默认是脚本所在目录")
    parser.add_argument("--overrides", default=str(ROOT / "editorial_overrides.json"), help="可选的人工编排 JSON")
    args = parser.parse_args(argv)
    try:
        input_path = Path(args.input)
        data = json.loads(input_path.read_text(encoding="utf-8"))
        overrides = load_overrides(Path(args.overrides) if args.overrides else None)
        result = build(data, Path(args.out_dir), overrides)
        print(f"site v2 built: index.html + latest.html + archive.html + report-{result['date']}.html | date={result['date']} total={result['total']} sources={result['sources']} | 存档 {result['archive_count']} 期")
        return 0
    except (OSError, json.JSONDecodeError, BuildError, ValueError) as exc:
        print(f"[BUILD FAILED] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
