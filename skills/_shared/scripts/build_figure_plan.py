#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S7b 图表总规划硬门禁校验与离线交互式审定页生成器（纯 Python 标准库）。

职责：
1. 校验 work/figure_plan.json 与已审核大纲（work/paper_outline.json）的槽位绑定；
2. 强制核验：
   - 至少 1–2 张概念/流程/机理/结构图（schematic），Nano Banana 路线必带零文字提示词、落盘路径、主 Agent 覆字清单与纯矢量兜底；
   - 数据图必须写清要揭示的「核心数学规律与关键变化点」+ 视觉标注方式；
   - 数据图禁用低级初级图（裸均值柱/饼图），并满足高级顶刊图型多样性（≥3–4 种）；
   - 全篇严格锁定一套「同色系低饱和度色板」（mono_slate / mono_sage / mono_indigo / mono_sand），
     程序化拦截高饱和刺眼纯色与高反差多色相混色；
3. 生成零外部依赖单文件交互式 work/figure_plan.html，含 Nano Banana 提示词一键复制、色系实时切换预览、
   逐图审核与回传 [S7b_FIGURE_PLAN_DECISION] 工作台，供用户在 S7b 硬停顿期间审定批准。

用法：
    python build_figure_plan.py --input work/figure_plan.json --out work/figure_plan.html --outline work/paper_outline.json
    python build_figure_plan.py --emit-sample work/figure_plan.json
    python build_figure_plan.py --self-test
"""

from __future__ import annotations

import argparse
import colorsys
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER)\b|待补充|待填|待定|占位符", re.I)
HEX_RE = re.compile(r"#([0-9a-fA-F]{6})\b")
ZERO_TEXT_HINT_RE = re.compile(
    r"no\s+text|zero[\s-]*text|without\s+(?:any\s+)?text|no\s+labels?|no\s+words?|no\s+letters?|无文字|不含任何文字|禁止文字|禁文字",
    re.I,
)

PRIMITIVE_CHART_TYPES = {
    "pie",
    "pie-chart",
    "donut",
    "basic-bar",
    "bare-bar",
    "simple-bar",
    "3d-pie",
    "饼图",
    "简单柱状图",
    "裸均值柱",
}

COLOR_FAMILIES: dict[str, dict[str, Any]] = {
    "mono_slate": {
        "name": "灰蓝石板同色系（默认主力 · Nature/Science 科研风）",
        "ramp": ["#1F3B5C", "#3D6285", "#678AA8", "#96B1C7", "#C4D4E2", "#E6EEF4"],
        "neutral": "#6E7781",
        "accent": "#8F6E5D",
        "hue_center": 210,
    },
    "mono_sage": {
        "name": "青黛鼠尾草同色系（生态/环境/生命科学风）",
        "ramp": ["#1E4D45", "#3C7268", "#64968C", "#92B8B0", "#C1D8D3", "#E4EFEC"],
        "neutral": "#6C7674",
        "accent": "#8D775C",
        "hue_center": 168,
    },
    "mono_indigo": {
        "name": "烟紫靛青同色系（算法/网络/复杂系统风）",
        "ramp": ["#2C3A66", "#4E5E8A", "#7785AC", "#A3AECB", "#CDD4E5", "#E9ECF4"],
        "neutral": "#727684",
        "accent": "#8A6D7E",
        "hue_center": 225,
    },
    "mono_sand": {
        "name": "暖岩陶灰同色系（人文/政策/地质材料风）",
        "ramp": ["#5A4232", "#7E624F", "#A38875", "#C4B0A2", "#DFD3CA", "#F1EBE6"],
        "neutral": "#7C7570",
        "accent": "#5B6E7A",
        "hue_center": 25,
    },
}


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _nonempty(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _has_placeholder(v: Any) -> bool:
    return isinstance(v, str) and bool(PLACEHOLDER_RE.search(v))


def _hex_to_hsv(hex_str: str) -> tuple[float, float, float]:
    h = hex_str.lstrip("#")
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    hue, sat, val = colorsys.rgb_to_hsv(r, g, b)
    return hue * 360.0, sat, val


def _hue_dist(h1: float, h2: float) -> float:
    d = abs(h1 - h2) % 360.0
    return min(d, 360.0 - d)


def check_hex_harmony(hex_colors: list[str], family_key: str) -> list[str]:
    """检查一组色值是否符合同色系低饱和度（1A 规则：允许 1 个低饱和克制点缀，严禁高饱和/高反差混色）。"""
    errs: list[str] = []
    if not hex_colors:
        return errs
    fam = COLOR_FAMILIES.get(family_key, COLOR_FAMILIES["mono_slate"])
    center_h = float(fam["hue_center"])
    off_hue_chromatic: list[tuple[str, float]] = []

    for hx in hex_colors:
        h, s, v = _hex_to_hsv(hx)
        # 1. 禁止高饱和刺眼色（S > 0.68 且 V > 0.48）
        if s > 0.68 and v > 0.48:
            errs.append(f"色值 {hx} 饱和度过高（S={s:.2f}, V={v:.2f}），违反低饱和度美学禁令")
            continue
        # 仅统计有明显彩度的色值（排除灰/黑/白中性色）
        if s >= 0.18 and 0.15 <= v <= 0.94:
            if _hue_dist(h, center_h) > 48.0:
                off_hue_chromatic.append((hx, h))

    # 1A 规则：最多允许 1 个低饱和克制强调色，超过 1 个不同色相即判高反差混色
    distinct_off_hues: list[float] = []
    for _, oh in off_hue_chromatic:
        if all(_hue_dist(oh, dh) > 30.0 for dh in distinct_off_hues):
            distinct_off_hues.append(oh)
    if len(distinct_off_hues) > 1:
        bad_list = [hx for hx, _ in off_hue_chromatic]
        errs.append(
            f"检测到多种偏离主色系（{family_key}）的高反差混色 {bad_list}，"
            "按 1A 规则最多允许 1 个克制低饱和点缀色"
        )
    return errs


def _resolve_dot_path(obj: Any, path: str) -> bool:
    cur = obj
    for part in [p.strip() for p in path.split(".") if p.strip()]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False
    return True


def _extract_outline_slots(outline_obj: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(outline_obj, dict):
        return {}
    slots: dict[str, dict[str, Any]] = {}
    for sec in outline_obj.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        sid = str(sec.get("id") or "").strip()
        for sl in sec.get("figure_slots") or []:
            if isinstance(sl, dict) and _nonempty(sl.get("slot_id")):
                c = dict(sl)
                c.setdefault("section_id", sid)
                slots[str(sl["slot_id"]).strip()] = c
    for sl in outline_obj.get("figure_slots") or []:
        if isinstance(sl, dict) and _nonempty(sl.get("slot_id")):
            slots[str(sl["slot_id"]).strip()] = dict(sl)
    return slots


def validate_figure_plan(
    data: dict[str, Any],
    outline_obj: dict[str, Any] | None = None,
    results_obj: dict[str, Any] | None = None,
) -> tuple[list[str], list[str]]:
    fails: list[str] = []
    warns: list[str] = []

    if not isinstance(data, dict):
        return ["根节点必须是 JSON 对象"], []

    meta = data.get("meta")
    if not isinstance(meta, dict):
        fails.append("缺少 meta 对象")
        meta = {}

    if not _nonempty(meta.get("problem_title")) or _has_placeholder(meta.get("problem_title")):
        fails.append("meta.problem_title 缺失或含占位符")

    fam = str(meta.get("color_family") or "").strip().lower()
    if fam not in COLOR_FAMILIES:
        fails.append(
            f"meta.color_family='{fam}' 非法：必须锁定 4 套同色系低饱和度色板之一 {list(COLOR_FAMILIES)}（禁止高反差混色）"
        )
        fam = "mono_slate"

    figs = data.get("figures")
    if not isinstance(figs, list) or len(figs) < 3:
        fails.append("figures 至少需要规划 3 张图（≥1 张示意图 + ≥2 张顶刊级数据图）")
        return fails, warns

    outline_slots = _extract_outline_slots(outline_obj)
    seen_ids: set[str] = set()
    covered_slots: set[str] = set()
    n_schematic = 0
    n_data = 0
    data_chart_types: set[str] = set()

    for idx, f in enumerate(figs, 1):
        if not isinstance(f, dict):
            fails.append(f"figures[{idx}] 必须是对象")
            continue
        fid = str(f.get("fig_id") or f"FIG-{idx:02d}").strip()
        if fid in seen_ids:
            fails.append(f"fig_id 重复：{fid}")
        seen_ids.add(fid)

        slot_id = str(f.get("slot_id") or fid).strip()
        covered_slots.add(slot_id)
        if outline_slots and slot_id not in outline_slots:
            fails.append(f"{fid} 的 slot_id='{slot_id}' 不在已审核大纲 paper_outline.json 的槽位中（禁止脱离大纲乱画图）")

        for k, label in (
            ("section_title", "所属章节"),
            ("title_caption", "一句话结论题注"),
            ("chart_type", "图型类型"),
        ):
            if not _nonempty(f.get(k)) or _has_placeholder(f.get(k)):
                fails.append(f"{fid} 缺少 {k}（{label}）或含占位符")

        kind = str(f.get("kind") or "").strip().lower()
        route = str(f.get("route") or "").strip().lower()
        ctype = str(f.get("chart_type") or "").strip().lower()

        if kind == "schematic":
            n_schematic += 1
            if route not in ("nano_banana_overlay", "pure_html_svg"):
                fails.append(f"示意图 {fid} 的 route='{route}' 非法（允许 nano_banana_overlay | pure_html_svg）")
            if route == "nano_banana_overlay":
                prompt = str(f.get("nano_banana_prompt") or "")
                if not _nonempty(prompt) or _has_placeholder(prompt):
                    fails.append(f"示意图 {fid} 采用 nano_banana_overlay 路线但缺少 nano_banana_prompt")
                elif not ZERO_TEXT_HINT_RE.search(prompt):
                    fails.append(f"示意图 {fid} 的 nano_banana_prompt 未显式禁止 AI 生成文字（须写明 no text / zero-text / 禁止任何文字）")
                if not _nonempty(f.get("base_asset_path")):
                    fails.append(f"示意图 {fid} 缺少基底图存放路径 base_asset_path（如 work/figures/assets/base_fig01.png）")
                labels = f.get("overlay_labels")
                if not isinstance(labels, list) or len([x for x in labels if _nonempty(x)]) < 2:
                    fails.append(f"示意图 {fid} 缺少主智能体后期覆盖文字清单 overlay_labels（至少 2 项）")
                if not _nonempty(f.get("fallback_route")):
                    fails.append(f"示意图 {fid} 缺少纯矢量兜底方案 fallback_route")
        elif kind == "data_chart":
            n_data += 1
            if ctype in PRIMITIVE_CHART_TYPES:
                fails.append(f"数据图 {fid} 选用了初级图型 '{ctype}'，请升级为顶刊级高级图型（如云雨/山脊/哑铃/3D投影/桑基/泰勒/边缘拟合等）")
            else:
                data_chart_types.add(ctype)
            if not _nonempty(f.get("math_insight")) or _has_placeholder(f.get("math_insight")):
                fails.append(f"数据图 {fid} 缺少 math_insight（须明确揭示的核心数学规律或关键变化点/拐点）")
            if not _nonempty(f.get("highlight_markers")) or _has_placeholder(f.get("highlight_markers")):
                fails.append(f"数据图 {fid} 缺少 highlight_markers（须说明如何在图上视觉突出拐点/阈值/显著差异）")
            if results_obj is not None:
                for dk in f.get("data_keys") or []:
                    dks = str(dk).strip()
                    if dks and not _resolve_dot_path(results_obj, dks):
                        fails.append(f"数据图 {fid} 绑定的 results.json 键不存在：'{dks}'")
        else:
            fails.append(f"{fid} 的 kind='{kind}' 非法（仅允许 schematic 或 data_chart）")

        # 配色和谐性校验（检查 color_roles 中的全部十六进制色）
        cr_blob = json.dumps(f.get("color_roles") or {}, ensure_ascii=False)
        hex_hits = [f"#{m}" for m in HEX_RE.findall(cr_blob)]
        for err in check_hex_harmony(hex_hits, fam):
            fails.append(f"{fid} 配色违规：{err}")

    if n_schematic < 1:
        fails.append("全篇至少须规划 1–2 张流程/机理/结构图（kind='schematic'）")
    min_distinct = 4 if n_data >= 4 else max(2, n_data)
    if len(data_chart_types) < min_distinct:
        fails.append(
            f"数据图高级图型多样性不足：当前仅 {len(data_chart_types)} 种（{sorted(data_chart_types)}），"
            f"要求至少 {min_distinct} 种不同顶刊高级图型"
        )

    if outline_slots:
        missing_sch = [
            sid for sid, sl in outline_slots.items()
            if str(sl.get("kind", "")).lower() == "schematic" and sid not in covered_slots
        ]
        if missing_sch:
            fails.append(f"大纲中预埋的示意图槽位尚未规划：{missing_sch}")

    return fails, warns


def render_html(data: dict[str, Any], warns: list[str]) -> str:
    meta = data.get("meta", {})
    figs = data.get("figures", [])
    fam_key = str(meta.get("color_family") or "mono_slate").lower()
    fam = COLOR_FAMILIES.get(fam_key, COLOR_FAMILIES["mono_slate"])

    schematics = [f for f in figs if str(f.get("kind")).lower() == "schematic"]
    data_charts = [f for f in figs if str(f.get("kind")).lower() == "data_chart"]
    distinct_types = sorted({str(f.get("chart_type") or "") for f in data_charts})

    # 色系预览条
    swatches_html = "".join(
        f'<div class="swatch" style="background:{c}"><span style="color:{"#FFF" if i < 3 else "#1F2933"}">{c}</span></div>'
        for i, c in enumerate(fam["ramp"])
    )
    swatches_html += (
        f'<div class="swatch" style="background:{fam["neutral"]}"><span style="color:#FFF">中性 {fam["neutral"]}</span></div>'
        f'<div class="swatch" style="background:{fam["accent"]}"><span style="color:#FFF">克制点缀 {fam["accent"]}</span></div>'
    )

    # 总览映射表
    overview_rows = ""
    for f in figs:
        fid = str(f.get("fig_id"))
        is_sch = str(f.get("kind")).lower() == "schematic"
        badge = '<span class="pill pill-sch">示意/机理/流程</span>' if is_sch else '<span class="pill pill-data">顶刊数据图</span>'
        focus_txt = (
            f"Nano Banana 基底 + 主 Agent 覆字（{len(f.get('overlay_labels') or [])} 组标注）"
            if f.get("route") == "nano_banana_overlay"
            else (f.get("math_insight") or "纯 HTML/SVG 矢量机理图")
        )
        overview_rows += (
            "<tr>"
            f"<td><strong>{_esc(fid)}</strong><div class='sub-id'>槽位 {_esc(f.get('slot_id', fid))}</div></td>"
            f"<td>{_esc(f.get('section_title'))}</td>"
            f"<td>{badge}</td>"
            f"<td><code>{_esc(f.get('chart_type'))}</code></td>"
            f"<td>{_esc(f.get('title_caption'))}</td>"
            f"<td class='small-cell'>{_esc(focus_txt)}</td>"
            "</tr>"
        )

    # 轨道 1：示意图卡片（含 Nano Banana Prompt 一键复制）
    sch_cards = ""
    for idx, f in enumerate(schematics):
        fid = str(f.get("fig_id"))
        prompt_id = f"nb-prompt-{idx}"
        labels_li = "".join(f"<li>{_esc(x)}</li>" for x in (f.get("overlay_labels") or []))
        is_nb = str(f.get("route")).lower() == "nano_banana_overlay"
        nb_block = ""
        if is_nb:
            nb_block = f"""
            <div class="prompt-box">
              <div class="prompt-head">
                <strong>Nano Banana / 外部生图零文字提示词（纯白底 · 同色系低饱和 · 禁任何文字）</strong>
                <button class="btn-mini" onclick="copyTextById('{prompt_id}', this)">📋 一键复制提示词</button>
              </div>
              <pre class="prompt-pre" id="{prompt_id}">{_esc(f.get('nano_banana_prompt'))}</pre>
              <div class="asset-path">请将生成好的无文字基底图保存至：<code>{_esc(f.get('base_asset_path'))}</code>，主 Agent 将据此去背/清杂并覆盖出版级文字与公式。</div>
            </div>
            """
        sch_cards += f"""
        <div class="fig-card sch-card">
          <div class="fig-head">
            <span class="fig-id">{_esc(fid)}</span>
            <span class="pill pill-sch">{'Nano Banana 基底 + 主 Agent 覆字' if is_nb else '纯 HTML/SVG 矢量'}</span>
            <span class="pill">落位：{_esc(f.get('section_title'))}</span>
            <span class="pill">宽度：{_esc(f.get('aspect_width_mm', 160))} mm</span>
          </div>
          <h3>{_esc(f.get('title_caption'))}</h3>
          <p class="muted"><b>图型定位：</b><code>{_esc(f.get('chart_type'))}</code></p>
          {nb_block}
          <div class="two-col">
            <div class="sub-box">
              <h4>主智能体后期覆盖文字 / 数学公式清单</h4>
              <ul>{labels_li or '<li>按图型结构排布矢量标签</li>'}</ul>
            </div>
            <div class="sub-box">
              <h4>跳过外部生图时的保底方案（Fallback）</h4>
              <p>{_esc(f.get('fallback_route') or '直接使用纯 HTML/SVG 矢量卡片与贝塞尔箭头合成。')}</p>
            </div>
          </div>
        </div>
        """

    # 轨道 2：顶刊数据图卡片
    data_cards = ""
    for f in data_charts:
        fid = str(f.get("fig_id"))
        tpl = f.get("template_ref") or "定制顶刊高级脚本"
        dkeys = " ".join(f'<code class="key-chip">{_esc(k)}</code>' for k in (f.get("data_keys") or []))
        cr_items = ""
        cr = f.get("color_roles") or {}
        if isinstance(cr, dict):
            for rk, rv in cr.items():
                m = HEX_RE.search(str(rv))
                dot = f'<span class="cdot" style="background:#{m.group(1)}"></span>' if m else ""
                cr_items += f"<li>{dot}<b>{_esc(rk)}</b>：{_esc(rv)}</li>"
        data_cards += f"""
        <div class="fig-card data-card">
          <div class="fig-head">
            <span class="fig-id data-id">{_esc(fid)}</span>
            <span class="pill pill-data">{_esc(f.get('chart_type'))}</span>
            <span class="pill">模板：{_esc(tpl)}</span>
            <span class="pill">落位：{_esc(f.get('section_title'))}</span>
          </div>
          <h3>{_esc(f.get('title_caption'))}</h3>
          <div class="insight-box">
            <strong>核心数学规律与关键变化点：</strong>{_esc(f.get('math_insight'))}
          </div>
          <p><b>图面规律高亮与视觉标注设计：</b>{_esc(f.get('highlight_markers'))}</p>
          <div class="two-col">
            <div class="sub-box">
              <h4>同色系低饱和配色映射（明度 + 线型通道冗余）</h4>
              <ul class="color-list">{cr_items or '<li>按全篇锁定同色系明度阶梯自动分配</li>'}</ul>
            </div>
            <div class="sub-box">
              <h4>数据源单源绑定（results.json）</h4>
              <p>{dkeys or '<span class="muted">来自 data_clean / validated results</span>'}</p>
              <p class="muted">预期幅宽：{_esc(f.get('aspect_width_mm', 160))} mm · 必过 <code>validate_figure_src</code> + <code>layout_qa</code> + <code>figure_qa harmony/access</code></p>
            </div>
          </div>
        </div>
        """

    warn_html = ""
    if warns:
        warn_html = '<div class="warn-box"><strong>门禁提示（WARN）：</strong><ul>' + "".join(f"<li>{_esc(w)}</li>" for w in warns) + "</ul></div>"

    client_payload = json.dumps(
        {
            "default_family": fam_key,
            "families": {k: {"name": v["name"], "ramp": v["ramp"], "neutral": v["neutral"], "accent": v["accent"]} for k, v in COLOR_FAMILIES.items()},
            "figures": [
                {
                    "fig_id": str(f.get("fig_id")),
                    "kind": str(f.get("kind")),
                    "route": str(f.get("route")),
                    "chart_type": str(f.get("chart_type")),
                    "title": str(f.get("title_caption")),
                }
                for f in figs
            ],
        },
        ensure_ascii=False,
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>S7b 论文图表总规划审定页 · {_esc(meta.get('problem_title', 'Math Modeling'))}</title>
<style>
  :root {{
    --bg: #F5F6F8;
    --surface: #FFFFFF;
    --soft: #F8FAFC;
    --ink: #1E293B;
    --muted: #5A6778;
    --border: #DCE2EA;
    --primary: {fam['ramp'][0]};
    --mid: {fam['ramp'][2]};
    --pale: {fam['ramp'][5]};
    --accent: {fam['accent']};
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.58;
  }}
  .wrap {{ max-width: 1240px; margin: 0 auto; padding: 22px 20px 64px; }}
  .stop-banner {{
    background: var(--primary);
    color: #FFF;
    border-radius: 10px;
    padding: 13px 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 18px;
  }}
  .stop-tag {{
    background: #E9ECEF;
    color: var(--primary);
    font-weight: 800;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 999px;
  }}
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px 22px;
    margin-bottom: 18px;
    box-shadow: 0 2px 8px rgba(30,41,59,0.04);
  }}
  h1 {{ margin: 0 0 8px; font-size: 23px; color: var(--primary); }}
  h2 {{ margin: 0 0 14px; font-size: 18px; color: var(--primary); }}
  h3 {{ margin: 6px 0 8px; font-size: 16.5px; color: var(--ink); }}
  h4 {{ margin: 0 0 8px; font-size: 13.5px; color: var(--primary); }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; margin: 12px 0 14px; }}
  .kpi {{ background: var(--soft); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px; }}
  .kpi-num {{ font-size: 22px; font-weight: 800; color: var(--primary); }}
  .kpi-lbl {{ font-size: 12px; color: var(--muted); }}
  .swatch-bar {{ display: grid; grid-template-columns: repeat(8, 1fr); gap: 6px; margin-top: 8px; }}
  @media (max-width: 780px) {{ .swatch-bar {{ grid-template-columns: repeat(4, 1fr); }} .two-col {{ grid-template-columns: 1fr !important; }} }}
  .swatch {{ height: 42px; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 11px; font-weight: 700; border: 1px solid rgba(0,0,0,0.06); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border-bottom: 1px solid var(--border); padding: 9px 8px; text-align: left; vertical-align: top; }}
  th {{ background: var(--soft); color: var(--primary); font-weight: 700; }}
  .sub-id {{ font-size: 11px; color: var(--muted); }}
  .small-cell {{ font-size: 12.5px; max-width: 300px; }}
  .pill {{ display: inline-block; font-size: 11.5px; font-weight: 700; padding: 2px 9px; border-radius: 999px; background: #EDF1F5; color: #334155; }}
  .pill-sch {{ background: #EAE6F3; color: #433666; }}
  .pill-data {{ background: var(--pale); color: var(--primary); }}
  .fig-card {{
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 16px 18px;
    margin-bottom: 14px;
    background: var(--soft);
  }}
  .sch-card {{ border-left: 5px solid #4E5E8A; }}
  .data-card {{ border-left: 5px solid var(--primary); }}
  .fig-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 7px; margin-bottom: 6px; }}
  .fig-id {{ background: #4E5E8A; color: #FFF; font-weight: 800; font-size: 12px; padding: 2px 8px; border-radius: 5px; }}
  .data-id {{ background: var(--primary); }}
  .prompt-box {{
    background: #FFFFFF;
    border: 1px dashed var(--mid);
    border-radius: 8px;
    padding: 12px 14px;
    margin: 10px 0 12px;
  }}
  .prompt-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; font-size: 13px; color: var(--primary); }}
  .prompt-pre {{
    background: #1C2530;
    color: #E8EEF4;
    padding: 10px 12px;
    border-radius: 6px;
    font-size: 12.5px;
    white-space: pre-wrap;
    margin: 0;
  }}
  .asset-path {{ margin-top: 8px; font-size: 12.5px; color: var(--muted); }}
  .insight-box {{
    background: var(--pale);
    border-left: 3.5px solid var(--primary);
    padding: 9px 12px;
    border-radius: 6px;
    font-size: 13.5px;
    margin: 8px 0;
  }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 10px; }}
  .sub-box {{ background: #FFF; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; font-size: 13px; }}
  .sub-box ul {{ margin: 4px 0 0 18px; padding: 0; }}
  .color-list {{ list-style: none; margin-left: 0 !important; }}
  .cdot {{ display: inline-block; width: 11px; height: 11px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; border: 1px solid rgba(0,0,0,0.15); }}
  .key-chip {{ background: #EDF2F7; color: var(--primary); padding: 2px 6px; border-radius: 4px; margin-right: 4px; font-size: 12px; }}
  .muted {{ color: var(--muted); font-size: 13px; }}
  .warn-box {{ background: #FEF6E7; border: 1px solid #E5C185; color: #7A470E; border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; font-size: 13px; }}
  .decision-card {{ border: 2px solid var(--primary); }}
  .pick-row {{ display: grid; grid-template-columns: 90px 1fr 220px; gap: 10px; align-items: center; padding: 7px 0; border-bottom: 1px solid var(--border); font-size: 13px; }}
  select, textarea {{ width: 100%; padding: 7px 9px; border: 1px solid #C5CED8; border-radius: 6px; font-family: inherit; font-size: 13px; background: #FFF; }}
  .btn-primary {{ background: var(--primary); color: #FFF; border: none; padding: 10px 18px; border-radius: 8px; font-size: 14px; font-weight: 700; cursor: pointer; }}
  .btn-secondary {{ background: #EDF1F5; color: var(--ink); border: 1px solid var(--border); padding: 10px 16px; border-radius: 8px; font-size: 13.5px; font-weight: 600; cursor: pointer; }}
  .btn-mini {{ background: var(--primary); color: #FFF; border: none; padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .btn-row {{ display: flex; gap: 10px; flex-wrap: wrap; margin-top: 12px; align-items: center; }}
  pre.out-preview {{ background: #1B2430; color: #E6EDF3; padding: 12px 14px; border-radius: 8px; font-size: 12.5px; white-space: pre-wrap; margin-top: 12px; }}
  .toast {{ font-size: 13px; color: #236B52; font-weight: 700; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="stop-banner">
    <div>
      <span class="stop-tag">S7b · WAITING_HUMAN 图表规划审核停顿</span>
      <span style="margin-left:10px;font-weight:600">基于已通过双检的论文大纲生成全篇配图蓝图。请先审核图型、色系与 Nano Banana 提示词，批准后再开始制图。</span>
    </div>
    <div style="font-size:12px;opacity:.9">同色系低饱和度顶刊体系 · 离线单文件</div>
  </div>

  {warn_html}

  <section class="card">
    <h1>{_esc(meta.get('problem_title', '论文图表总规划'))}</h1>
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-num">{len(figs)}</div><div class="kpi-lbl">全篇规划总图数</div></div>
      <div class="kpi"><div class="kpi-num">{len(schematics)}</div><div class="kpi-lbl">概念/流程/机理/结构图</div></div>
      <div class="kpi"><div class="kpi-num">{len(data_charts)}</div><div class="kpi-lbl">顶刊级数据图表</div></div>
      <div class="kpi"><div class="kpi-num">{len(distinct_types)}</div><div class="kpi-lbl">高级数据图型种类</div></div>
    </div>
    <h4>全篇锁定色系：{_esc(fam['name'])}（1A 规则：严禁高反差混色）</h4>
    <div class="swatch-bar" id="liveSwatchBar">{swatches_html}</div>
  </section>

  <section class="card">
    <h2>一、论文大纲 → 图表落位全景映射</h2>
    <div style="overflow-x:auto">
      <table>
        <thead><tr><th>图号 / 槽位</th><th>论文大纲章节</th><th>轨道</th><th>高级图型</th><th>一句话结论题注</th><th>核心规律 / 制作链路</th></tr></thead>
        <tbody>{overview_rows}</tbody>
      </table>
    </div>
  </section>

  <section class="card">
    <h2>二、轨道 1：概念 / 流程 / 机理 / 结构图（Nano Banana 零文字基底 + 主 Agent 覆字）</h2>
    <p class="muted">先复制下方零文字提示词交给绘图模型生成干净基底图并存至目标路径，主智能体将自动去背/清杂并覆盖出版级文字、箭头与数学公式。</p>
    {sch_cards}
  </section>

  <section class="card">
    <h2>三、轨道 2：顶刊级数据图表规划（数学规律显性化 + 同色系低饱和美学）</h2>
    {data_cards}
  </section>

  <section class="card decision-card">
    <h2>四、人工批准与微调回传工作台</h2>
    <div style="margin-bottom:12px">
      <label style="font-size:13.5px;font-weight:700">确认或切换全篇同色系低饱和色板：</label>
      <select id="familySelect" onchange="onFamilyChange()" style="margin-top:5px"></select>
    </div>
    <div style="margin-bottom:12px">
      <label style="font-size:13.5px;font-weight:700">逐图审核状态：</label>
      <div id="perFigList" style="margin-top:6px"></div>
    </div>
    <div style="margin-bottom:12px">
      <label style="font-size:13.5px;font-weight:700">补充修改意见（例如某张图换图型、增删某张图、或你已完成哪些 Nano Banana 基底图）：</label>
      <textarea id="planNotes" rows="3" placeholder="例如：同意整体规划；FIG-01 和 FIG-02 我先用 Nano Banana 画完放到 work/figures/assets/ 再通知你覆字，数据图先按 mono_slate 跑起来……" oninput="renderDecision()"></textarea>
    </div>
    <div class="btn-row">
      <button class="btn-primary" onclick="copyDecision()">📋 一键复制审核批准给 Agent</button>
      <button class="btn-secondary" onclick="downloadJson()">⬇ 导出 figure_plan_decision.json</button>
      <span class="toast" id="toastMsg"></span>
    </div>
    <pre class="out-preview" id="decisionPreview"></pre>
  </section>
</div>

<script>
const CFG = {client_payload};

function init() {{
  const fsel = document.getElementById('familySelect');
  Object.entries(CFG.families).forEach(([k, v]) => {{
    const opt = document.createElement('option');
    opt.value = k;
    opt.textContent = `${{k}} — ${{v.name}}`;
    if (k === CFG.default_family) opt.selected = true;
    fsel.appendChild(opt);
  }});
  const list = document.getElementById('perFigList');
  CFG.figures.forEach(f => {{
    const row = document.createElement('div');
    row.className = 'pick-row';
    const extraOpt = f.kind === 'schematic'
      ? '<option value="fallback_svg">改走纯 HTML/SVG 矢量（跳过 Nano Banana）</option>'
      : '<option value="change_type">保留槽位，要求更换高级图型</option>';
    row.innerHTML = `
      <strong>${{f.fig_id}}</strong>
      <div><div>${{f.title}}</div><div class="muted">${{f.chart_type}}</div></div>
      <select class="fig-act" data-fid="${{f.fig_id}}" onchange="renderDecision()">
        <option value="approve" selected>✅ 批准按规划制作</option>
        ${{extraOpt}}
        <option value="revise">✏ 需按备注修改</option>
        <option value="drop">✖ 删除此图</option>
      </select>`;
    list.appendChild(row);
  }});
  renderDecision();
}}

function onFamilyChange() {{
  const k = document.getElementById('familySelect').value;
  const f = CFG.families[k];
  if (f) {{
    let html = f.ramp.map((c, i) => `<div class="swatch" style="background:${{c}}"><span style="color:${{i < 3 ? '#FFF' : '#1F2933'}}">${{c}}</span></div>`).join('');
    html += `<div class="swatch" style="background:${{f.neutral}}"><span style="color:#FFF">中性 ${{f.neutral}}</span></div>`;
    html += `<div class="swatch" style="background:${{f.accent}}"><span style="color:#FFF">克制点缀 ${{f.accent}}</span></div>`;
    document.getElementById('liveSwatchBar').innerHTML = html;
  }}
  renderDecision();
}}

function buildDecision() {{
  const family = document.getElementById('familySelect').value;
  const notes = document.getElementById('planNotes').value.trim();
  const actions = {{}};
  document.querySelectorAll('.fig-act').forEach(s => {{ actions[s.dataset.fid] = s.value; }});
  const anyRevise = Object.values(actions).some(v => v === 'revise' || v === 'change_type');
  return {{
    gate: "S7b_figure_plan_approval",
    status: anyRevise ? "confirmed_with_edits" : "confirmed",
    color_family: family,
    figure_actions: actions,
    notes: notes
  }};
}}

function renderDecision() {{
  const d = buildDecision();
  const lines = [
    "[S7b_FIGURE_PLAN_DECISION]",
    `决定：${{d.status === "confirmed" ? "批准图表总规划，允许进入 S7c 制图" : "有条件批准，请按逐图意见微调后进入 S7c"}}`,
    `锁定全篇同色系低饱和色板：${{d.color_family}}`
  ];
  const nonDefault = Object.entries(d.figure_actions).filter(([, v]) => v !== 'approve');
  if (nonDefault.length) {{
    lines.push("逐图调整：" + nonDefault.map(([k, v]) => `${{k}}=${{v}}`).join("；"));
  }} else {{
    lines.push("逐图状态：全部批准按规划制作");
  }}
  if (d.notes) lines.push("审阅备注：" + d.notes);
  lines.push("请据此更新 work/run_manifest.yaml（S7b_figure_plan_approval）并进入 S7c 双轨制图。");
  document.getElementById('decisionPreview').textContent = lines.join("\\n");
}}

function copyTextById(id, btn) {{
  const txt = document.getElementById(id).textContent;
  const done = () => {{ const old = btn.textContent; btn.textContent = "已复制 ✓"; setTimeout(() => btn.textContent = old, 2200); }};
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(txt).then(done).catch(() => {{ fallbackCopy(txt); done(); }});
  }} else {{ fallbackCopy(txt); done(); }}
}}

function copyDecision() {{
  const txt = document.getElementById('decisionPreview').textContent;
  const toast = document.getElementById('toastMsg');
  const ok = () => {{ toast.textContent = "已复制决策指令，粘贴回复 Agent 即可！"; setTimeout(() => toast.textContent = "", 3200); }};
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(txt).then(ok).catch(() => {{ fallbackCopy(txt); ok(); }});
  }} else {{ fallbackCopy(txt); ok(); }}
}}

function fallbackCopy(txt) {{
  const ta = document.createElement('textarea');
  ta.value = txt;
  document.body.appendChild(ta);
  ta.select();
  document.execCommand('copy');
  document.body.removeChild(ta);
}}

function downloadJson() {{
  const blob = new Blob([JSON.stringify(buildDecision(), null, 2)], {{ type: "application/json" }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = "figure_plan_decision.json";
  a.click();
  URL.revokeObjectURL(url);
}}

init();
</script>
</body>
</html>
"""


def _sample_figure_plan() -> dict[str, Any]:
    return {
        "meta": {
            "problem_title": "Balancing Nighttime Utility and Ecological Integrity (Sample S7b Figure Plan)",
            "competition": "MCM/ICM",
            "mode": "o_award",
            "color_family": "mono_slate",
            "accent_policy": "restrained_single_accent",
            "outline_ref": "work/paper_outline.json",
        },
        "figures": [
            {
                "fig_id": "FIG-01",
                "slot_id": "FIG-01",
                "section_id": "SEC-1",
                "section_title": "1. Introduction & Problem Analysis",
                "kind": "schematic",
                "route": "nano_banana_overlay",
                "chart_type": "methodology-architecture-flowchart",
                "title_caption": "End-to-end closed-loop workflow coupling radiative-decay risk modeling, multi-objective optimization, and municipal deployment",
                "nano_banana_prompt": (
                    "Minimalist scientific journal architectural illustration on a pure solid white background (#FFFFFF), "
                    "four clean isometric frosted glass modular stages connected horizontally from left to right: "
                    "(1) satellite night-light city grid block, (2) optical light-cone scattering prism, "
                    "(3) smooth 3D trade-off frontier surface pedestal, (4) municipal streetlight control hub. "
                    "Monochromatic muted slate-blue palette (#1F3B5C, #678AA8, #C4D4E2) with soft studio ambient occlusion, "
                    "generous clean white margin above and below each stage for vector callouts. "
                    "STRICT NEGATIVE: zero text, no letters, no numbers, no labels, no legends, no watermarks, no neon colors."
                ),
                "base_asset_path": "work/figures/assets/base_fig01.png",
                "overlay_labels": [
                    "Stage I: VIIRS & Land-Use Proxy Input (I_j, λ_j)",
                    "Stage II: Radiative-Decay Spectral Risk Field R(x)",
                    "Stage III: ε-Constraint Pareto Frontier (Z_eco, Z_cost, Z_safe)",
                    "Stage IV: Zero-Formula Municipal Action Lookup Table",
                ],
                "fallback_route": "若跳过 Nano Banana，直接用 render_html_figure.py 纯 HTML/SVG 四阶卡片 + 贝塞尔矢量箭头与公式渲染。",
                "color_roles": {"primary": "#1F3B5C", "mid": "#678AA8", "light": "#C4D4E2"},
                "aspect_width_mm": 165,
            },
            {
                "fig_id": "FIG-02",
                "slot_id": "FIG-02",
                "section_id": "SEC-2",
                "section_title": "2. Model I: Radiative-Decay Spectral Risk Field",
                "kind": "schematic",
                "route": "nano_banana_overlay",
                "chart_type": "physical-mechanism-diagram",
                "title_caption": "Cross-boundary urban skyglow scattering and blue-spectrum circadian suppression mechanism",
                "nano_banana_prompt": (
                    "Clean Nature-style scientific cross-section schematic on pure white background (#FFFFFF), "
                    "showing left urban skyline streetlights emitting upward light dome scattering across atmosphere "
                    "toward a right protected forest reserve with migratory birds and nocturnal wildlife silhouettes. "
                    "Cohesive low-saturation slate-blue tonal gradient (#1F3B5C to #C4D4E2) with subtle neutral warm-grey terrain (#6E7781), "
                    "flat-vector meets soft shaded academic diagram style, generous empty sky bands for equations and arrows. "
                    "STRICT NEGATIVE: no text, no words, no numbers, no symbols, no arrows, no captions, no high-contrast rainbow colors."
                ),
                "base_asset_path": "work/figures/assets/base_fig02.png",
                "overlay_labels": [
                    "Urban Core Emission I_j (High CCT Blue Fraction)",
                    "Atmospheric Scattering Decay (1 + d/d_0)^{-α}",
                    "Protected Reserve Spillover Boundary d_crit",
                    "Circadian Spectral Weighting w(λ)",
                ],
                "fallback_route": "若跳过 Nano Banana，使用 matplotlib + SVG 分层剖面矢量机理图并通过 svg_audit.py。",
                "color_roles": {"primary": "#1F3B5C", "mid": "#678AA8", "neutral": "#6E7781"},
                "aspect_width_mm": 160,
            },
            {
                "fig_id": "FIG-03",
                "slot_id": "FIG-03",
                "section_id": "SEC-2",
                "section_title": "2. Model I: Radiative-Decay Spectral Risk Field",
                "kind": "data_chart",
                "route": "template_reuse",
                "chart_type": "morandi-ridgeline",
                "template_ref": "morandi-ridgeline",
                "title_caption": "Posterior light-pollution risk density shifts sharply across the urban-suburban transition boundary",
                "math_insight": "揭示四类区域风险分布并非单峰对称，而是在郊区—城市过渡带出现明显双峰跃变与长右尾。",
                "highlight_markers": "每层山脊叠加中位数垂直细线、生态警戒阈值虚线（R_crit=0.55）及跃变幅度直接注释。",
                "data_keys": ["Q1.risk_index_urban", "Q1.risk_index_protected"],
                "color_roles": {
                    "Urban Core": "#1F3B5C (深石板蓝 · 高风险)",
                    "Suburban": "#3D6285 (中深灰蓝)",
                    "Rural": "#678AA8 (柔灰蓝)",
                    "Protected": "#96B1C7 (浅雾蓝)",
                    "Threshold Line": "#8F6E5D (克制暖灰虚线)",
                },
                "aspect_width_mm": 160,
            },
            {
                "fig_id": "FIG-04",
                "slot_id": "FIG-04",
                "section_id": "SEC-3",
                "section_title": "3. Model II: Multi-Objective Intervention",
                "kind": "data_chart",
                "route": "template_reuse",
                "chart_type": "morandi-3d-surface-proj",
                "template_ref": "morandi-3d-surface-proj",
                "title_caption": "Joint cost-spectrum response surface reveals a distinct Pareto knee beyond which marginal ecological gains flatten",
                "math_insight": "呈现改造预算与色温下调比例对生态风险的非线性边际递减曲面，精确定位收益斜率骤降的膝点坐标。",
                "highlight_markers": "底面投影等高线 + 膝点处白色光晕标记与垂直投影引线 + 边际弹性转折区间标注。",
                "data_keys": ["Q2.pareto_knee_cost", "Q2.eco_reduction_pct"],
                "color_roles": {
                    "Surface Ramp": "#E6EEF4 -> #678AA8 -> #1F3B5C (单色系连续色带)",
                    "Knee Highlight": "#8F6E5D (唯一克制点缀锚点)",
                },
                "aspect_width_mm": 160,
            },
            {
                "fig_id": "FIG-05",
                "slot_id": "FIG-05",
                "section_id": "SEC-3",
                "section_title": "3. Model II: Multi-Objective Intervention",
                "kind": "data_chart",
                "route": "template_reuse",
                "chart_type": "morandi-sankey-flow",
                "template_ref": "morandi-sankey-flow",
                "title_caption": "Spectral shielding captures over half of total ecological risk reduction while consuming less than a third of municipal budget",
                "math_insight": "量化三项政策资金投入到四类区域生态减排量的结构性杠杆差异（屏蔽灯具 + 低色温改造贡献最高单位投入收益）。",
                "highlight_markers": "按杠杆效率深浅编码流带透明度，高亮占比最大主干流并标注百分比。",
                "data_keys": ["Q2.eco_reduction_pct"],
                "color_roles": {
                    "Shielding": "#1F3B5C",
                    "Warm Spectrum": "#3D6285",
                    "Curfew Dimming": "#678AA8",
                    "Flow Ribbons": "#96B1C7 (半透明同色带)",
                },
                "aspect_width_mm": 160,
            },
            {
                "fig_id": "FIG-06",
                "slot_id": "FIG-06",
                "section_id": "SEC-4",
                "section_title": "4. Validation & Policy Deployment",
                "kind": "data_chart",
                "route": "template_reuse",
                "chart_type": "morandi-dumbbell",
                "template_ref": "morandi-dumbbell",
                "title_caption": "Targeted spectral-spatial intervention outperforms uniform dimming across all four land-use zones",
                "math_insight": "用配对哑铃对比一刀切基线与推荐膝点方案的风险降幅，直观证明结构性增益在生态敏感郊区最大。",
                "highlight_markers": "空心灰蓝基线点 → 实心深石板蓝推荐点 + 连接矢量线段与右侧增益百分比徽章。",
                "data_keys": ["validation.baseline_gain_pct"],
                "color_roles": {
                    "Uniform Baseline": "#96B1C7 (浅灰蓝空心点)",
                    "Proposed Knee": "#1F3B5C (深石板蓝实心点)",
                    "Connector": "#678AA8",
                },
                "aspect_width_mm": 150,
            },
            {
                "fig_id": "FIG-07",
                "slot_id": "FIG-07",
                "section_id": "SEC-4",
                "section_title": "4. Validation & Policy Deployment",
                "kind": "data_chart",
                "route": "template_reuse",
                "chart_type": "paired-raincloud",
                "template_ref": "paired-raincloud",
                "title_caption": "Policy ranking remains invariant across ±20% attenuation perturbations well outside the Monte Carlo noise floor",
                "math_insight": "联合展示半小提琴分布、原始抽样抖动点与均值轨迹，清晰分离真实参数敏感效应与蒙特卡洛抽样噪声地板。",
                "highlight_markers": "阴影带标示蒙特卡洛噪声地板（±1.4%），配对均值折线加白色外光晕与虚线区分场景。",
                "data_keys": ["validation.noise_floor_pct"],
                "color_roles": {
                    "Nominal": "#1F3B5C",
                    "Perturbed Low": "#678AA8",
                    "Perturbed High": "#96B1C7",
                    "Noise Floor": "#6E7781 (中性浅灰阴影)",
                },
                "aspect_width_mm": 160,
            },
        ],
    }


def verify_planned_outputs(
    data: dict[str, Any],
    figures_dir: Path,
    manifest_text: str = "",
    dropped_ids: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """S7c 验收门禁：核对 S7b 审批未处于 pending，且每张已批准规划图均已在 work/figures/ 真实产出。"""
    fails: list[str] = []
    warns: list[str] = []
    drop = {d.strip().upper() for d in (dropped_ids or set()) if d.strip()}

    if manifest_text and re.search(r"id:\s*S7b_figure_plan_approval\b[\s\S]{0,220}?status:\s*pending\b", manifest_text):
        fails.append("run_manifest.yaml 中 S7b_figure_plan_approval 仍为 pending（WAITING_HUMAN），禁止未经用户批准直接交付成品图")

    if not figures_dir.is_dir():
        fails.append(f"成品图目录不存在：{figures_dir}")
        return fails, warns

    files = [
        p.name.lower()
        for p in figures_dir.iterdir()
        if p.is_file() and not p.name.startswith("_") and p.suffix.lower() in (".png", ".pdf", ".svg")
    ]
    for f in data.get("figures") or []:
        if not isinstance(f, dict):
            continue
        fid = str(f.get("fig_id") or "").strip()
        if not fid or fid.upper() in drop:
            continue
        explicit = str(f.get("output_file") or "").strip().lower()
        # 匹配 FIG-01 -> fig-01 / fig_01 / fig01 / fig1 / explicit basename
        num_m = re.search(r"(\d+)", fid)
        patterns = [fid.lower(), fid.lower().replace("-", "_"), fid.lower().replace("-", "")]
        if num_m:
            n = int(num_m.group(1))
            patterns.extend([f"fig_{n:02d}", f"fig{n:02d}", f"fig-{n:02d}", f"fig_{n}", f"fig{n}", f"fig-{n}"])
        if explicit:
            patterns.append(Path(explicit).stem.lower())
        matched = any(any(tok in fn for tok in patterns) for fn in files)
        if not matched:
            fails.append(f"已批准规划图 {fid}（{f.get('chart_type', '')}）在 {figures_dir} 中未找到对应成品图文件")
    return fails, warns


def self_test() -> int:
    cases: list[tuple[str, bool, str]] = []
    # 引入 check_outline 样例作联合测试
    from check_outline import _sample_outline

    outline = _sample_outline()
    results = {
        "Q1": {"risk_index_urban": 0.84, "risk_index_protected": 0.19},
        "Q2": {"pareto_knee_cost": 1.42, "eco_reduction_pct": 41.5},
        "validation": {"baseline_gain_pct": 18.2, "noise_floor_pct": 1.4},
    }
    ok_plan = _sample_figure_plan()

    # 1. 合规规划 + 大纲槽位全对齐 + 同色系低饱和 -> 0 FAIL + 产出交互式 HTML
    f1, w1 = validate_figure_plan(ok_plan, outline_obj=outline, results_obj=results)
    html_out = render_html(ok_plan, w1)
    cases.append((
        "合规 S7b 图表规划（2 示意图 + 5 高级数据图 + mono_slate）应 0 FAIL 并产出交互式 HTML",
        len(f1) == 0 and "S7b_FIGURE_PLAN_DECISION" in html_out and "一键复制提示词" in html_out,
        f"f={f1}",
    ))

    # 2. 使用高反差混色 / 非同色系色板应拦截
    bad_pal = json.loads(json.dumps(ok_plan))
    bad_pal["meta"]["color_family"] = "competition"
    bad_pal["figures"][2]["color_roles"] = {"A": "#FF0000", "B": "#00FF00", "C": "#9900FF"}
    f2, _ = validate_figure_plan(bad_pal, outline_obj=outline, results_obj=results)
    cases.append((
        "高反差混色与高饱和纯色应被硬门禁拦截",
        any("color_family" in x for x in f2) and any("饱和度过高" in x for x in f2),
        f"f={f2}",
    ))

    # 3. Nano Banana 提示词未显式禁止文字应拦截
    bad_nb = json.loads(json.dumps(ok_plan))
    bad_nb["figures"][0]["nano_banana_prompt"] = "Draw a nice flowchart with clear titles and labels."
    f3, _ = validate_figure_plan(bad_nb, outline_obj=outline, results_obj=results)
    cases.append((
        "Nano Banana 提示词未写明禁止生成文字应拦截",
        any("未显式禁止 AI 生成文字" in x for x in f3),
        f"f={f3}",
    ))

    # 4. 选用初级图（饼图/裸柱图）或高级图型种类单一应拦截
    bad_ct = json.loads(json.dumps(ok_plan))
    bad_ct["figures"][2]["chart_type"] = "pie"
    for idx in range(3, 7):
        bad_ct["figures"][idx]["chart_type"] = "morandi-dumbbell"
    f4, _ = validate_figure_plan(bad_ct, outline_obj=outline, results_obj=results)
    cases.append((
        "选用饼图或高级图型种类不足应拦截",
        any("初级图型" in x for x in f4) and any("多样性不足" in x for x in f4),
        f"f={f4}",
    ))

    # 5. 脱离大纲的孤儿槽位应拦截
    bad_slot = json.loads(json.dumps(ok_plan))
    bad_slot["figures"][2]["slot_id"] = "FIG-99"
    f5, _ = validate_figure_plan(bad_slot, outline_obj=outline, results_obj=results)
    cases.append((
        "脱离已审核大纲槽位的图表应拦截",
        any("FIG-99" in x for x in f5),
        f"f={f5}",
    ))

    # 6. 数据图缺少数学规律说明应拦截
    no_ins = json.loads(json.dumps(ok_plan))
    no_ins["figures"][3]["math_insight"] = ""
    f6, _ = validate_figure_plan(no_ins, outline_obj=outline, results_obj=results)
    cases.append((
        "数据图缺少核心数学规律与变化点说明应拦截",
        any("math_insight" in x for x in f6),
        f"f={f6}",
    ))

    # 7. --verify-outputs 验收：缺图与 pending 审批拦截，补齐全部成品图放行
    import tempfile
    with tempfile.TemporaryDirectory(prefix="figplan_verify_") as td:
        fdir = Path(td) / "figures"
        fdir.mkdir()
        (fdir / "fig_01_arch.png").write_bytes(b"PNG")
        vf1, _ = verify_planned_outputs(
            ok_plan, fdir, manifest_text="approvals:\n  - id: S7b_figure_plan_approval\n    status: pending\n"
        )
        for k in range(2, 8):
            (fdir / f"fig_{k:02d}_chart.png").write_bytes(b"PNG")
        vf2, _ = verify_planned_outputs(
            ok_plan, fdir, manifest_text="approvals:\n  - id: S7b_figure_plan_approval\n    status: confirmed\n"
        )
        cases.append((
            "S7c --verify-outputs 拦截未批准/漏图并在补齐成品后放行",
            any("S7b_figure_plan_approval" in x for x in vf1) and any("FIG-02" in x for x in vf1) and len(vf2) == 0,
            f"vf1={vf1[:2]}, vf2={vf2}",
        ))

    bad = 0
    for name, ok, detail in cases:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if not ok else ""))
        if not ok:
            bad += 1
    print(f"build_figure_plan self-test: {len(cases) - bad}/{len(cases)} 通过")
    return 1 if bad else 0


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()
    ap = argparse.ArgumentParser(description="S7b 图表规划硬门禁校验与交互式 HTML 生成器")
    ap.add_argument("--input", default="work/figure_plan.json", help="图表规划 JSON 路径")
    ap.add_argument("--out", default="work/figure_plan.html", help="输出审核 HTML 路径")
    ap.add_argument("--outline", default="", help="可选：work/paper_outline.json 路径（核对槽位绑定）")
    ap.add_argument("--results", default="", help="可选：work/results.json 路径（核对数据键）")
    ap.add_argument("--verify-outputs", default="", help="S7c 验收模式：指定 work/figures/ 目录核对全部批准规划图已产出")
    ap.add_argument("--dropped-ids", default="", help="可选：逗号分隔的已被用户删除的 fig_id（配合 --verify-outputs 使用）")
    ap.add_argument("--emit-sample", default="", help="可选：写出合法样例 JSON 模板后退出")
    args = ap.parse_args()

    if args.emit_sample:
        sp = Path(args.emit_sample)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(_sample_figure_plan(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已写入图表规划样例：{sp}")
        return 0

    inp = Path(args.input)
    if not inp.is_file():
        print(f"[FAIL] 找不到图表规划文件：{inp}")
        return 1
    try:
        data = json.loads(inp.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] JSON 解析失败：{exc}")
        return 1

    work_dir = inp.parent
    out_p = Path(args.outline) if args.outline else (work_dir / "paper_outline.json")
    res_p = Path(args.results) if args.results else (work_dir / "results.json")
    outline_obj = json.loads(out_p.read_text(encoding="utf-8")) if out_p.is_file() else None
    results_obj = json.loads(res_p.read_text(encoding="utf-8")) if res_p.is_file() else None

    if args.verify_outputs:
        mf_p = work_dir / "run_manifest.yaml"
        mf_txt = mf_p.read_text(encoding="utf-8", errors="ignore") if mf_p.is_file() else ""
        dropped = {x.strip() for x in args.dropped_ids.split(",") if x.strip()}
        vfails, vwarns = verify_planned_outputs(data, Path(args.verify_outputs), manifest_text=mf_txt, dropped_ids=dropped)
        for w in vwarns:
            print(f"[WARN] {w}")
        for f in vfails:
            print(f"[FAIL] {f}")
        if vfails:
            print(f"\nS7c 成品图对账未通过：{len(vfails)} FAIL")
            return 1
        print(f"[OK] S7c 成品图对账通过：全部已批准规划图已在 {args.verify_outputs} 落盘")
        return 0

    fails, warns = validate_figure_plan(data, outline_obj=outline_obj, results_obj=results_obj)
    for w in warns:
        print(f"[WARN] {w}")
    for f in fails:
        print(f"[FAIL] {f}")
    if fails:
        print(f"\nS7b 图表规划门禁未通过：{len(fails)} FAIL / {len(warns)} WARN（未写出 HTML）")
        return 1

    html_path = Path(args.out)
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(render_html(data, warns), encoding="utf-8")

    # v4.6.0 UX 优化：若规划含 nano_banana_overlay 示意图，自动预建基底图存放目录（如 work/figures/assets/）方便用户直接存图
    created_dirs: list[Path] = []
    project_root = work_dir.parent if work_dir.name == "work" else Path.cwd()
    for f in data.get("figures") or []:
        if isinstance(f, dict) and str(f.get("route") or "").strip().lower() == "nano_banana_overlay":
            bap = str(f.get("base_asset_path") or "").strip()
            if bap:
                bp = Path(bap)
                target_dir = (bp if bp.is_absolute() else (project_root / bp)).parent
                target_dir.mkdir(parents=True, exist_ok=True)
                if target_dir not in created_dirs:
                    created_dirs.append(target_dir)

    print(f"[OK] S7b 图表规划门禁通过（0 FAIL / {len(warns)} WARN），已生成审定页：{html_path}")
    for d in created_dirs:
        print(f"[OK] 已自动预建基底图存放目录：{d}")
    print("     下一步：进入 WAITING_HUMAN 停顿，请用户审阅批准规划与色系后再进入 S7c 制图。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
