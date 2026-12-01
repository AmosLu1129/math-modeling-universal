#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S4a 模型设计方案发散门禁校验与交互式 HTML 总览生成器（纯 Python 标准库，离线可用）。

职责：
1. 校验 work/model_routes.json 的结构、正交发散度（防伪选项）、6 维合理性评估、
   可观测代理/证伪路径/退化兜底（Fallback）、往届获奖论文溯源标记以及 S3 文献 cite_key 真实性；
2. 生成零外部依赖、双击即可在浏览器审阅的交互式单文件 work/model_overview.html，
   供用户在 S4a 硬停顿（WAITING_HUMAN）期间审核、比选或按小问混搭路线，并一键复制决策回复给 Agent。

用法：
    python build_model_overview.py --input work/model_routes.json --out work/model_overview.html
    python build_model_overview.py --input work/model_routes.json --out work/model_overview.html --refs work/references.csv
    python build_model_overview.py --self-test
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

RATIONALITY_DIMS: tuple[tuple[str, str, str], ...] = (
    ("deliverable_fit", "题面与答案形态匹配", "是否完整对齐 brief 动词清单与交付载体"),
    ("data_identifiability", "数据可得性与参数可辨识", "数据来源可靠且关键参数可标定识别"),
    ("first_principles", "第一性原理与数理自洽", "量纲齐次、守恒律、因果方向与无循环论证"),
    ("solver_stability", "求解稳定性与时间预算", "收敛可靠、耗时可控且具备退化保底路径"),
    ("falsifiability", "可证伪性与 S6 验证路径", "可设计基线对照/残差/样本外/退化证伪"),
    ("differentiation", "评委区分度与防撞车", "对照往届获奖论文与评委点评的创新记忆点"),
)

VALID_TIERS = ("conservative", "balanced", "innovative", "hybrid")
TIER_META: dict[str, dict[str, str]] = {
    "conservative": {"label": "稳健保底型", "en": "Conservative", "color": "#4E6E81", "bg": "#EDF3F6"},
    "balanced": {"label": "平衡冲奖型", "en": "Balanced", "color": "#2E6F5E", "bg": "#EAF4F0"},
    "innovative": {"label": "创新破局型", "en": "Innovative", "color": "#B4691E", "bg": "#FCF3E8"},
    "hybrid": {"label": "混搭前沿型", "en": "Hybrid", "color": "#6B4E8E", "bg": "#F2EEF8"},
}

STATUS_META: dict[str, dict[str, str]] = {
    "PASS": {"label": "合理 PASS", "color": "#236B52", "bg": "#E6F4EE", "border": "#9CD3BE"},
    "WARN": {"label": "关注 WARN", "color": "#9A5B13", "bg": "#FEF4E6", "border": "#EAC48E"},
    "RISK": {"label": "风险 RISK", "color": "#A62E3C", "bg": "#FCECEF", "border": "#E6A5AE"},
}

COLLISION_LABEL = {"low": "低撞车（高区分）", "medium": "中撞车", "high": "高撞车（常规套路）"}
EVIDENCE_META = {
    "verified_paper": {"label": "已核验论文/评委原文", "color": "#236B52", "bg": "#E6F4EE"},
    "paradigm_synthesis": {"label": "同类题范式归纳（非单篇原文）", "color": "#6B5630", "bg": "#F7F1E3"},
}

PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER)\b|待补充|待填|待定|占位符", re.I)


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _nonempty(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _has_placeholder(val: Any) -> bool:
    return isinstance(val, str) and bool(PLACEHOLDER_RE.search(val))


def load_reference_keys(refs_path: Path | None) -> set[str] | None:
    if refs_path is None or not refs_path.is_file():
        return None
    keys: set[str] = set()
    with refs_path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        if not reader.fieldnames or "cite_key" not in reader.fieldnames:
            return None
        for row in reader:
            k = (row.get("cite_key") or "").strip()
            if k:
                keys.add(k)
    return keys


def _jaccard(a: list[str], b: list[str]) -> float:
    sa = {x.strip().lower() for x in a if isinstance(x, str) and x.strip()}
    sb = {x.strip().lower() for x in b if isinstance(x, str) and x.strip()}
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def validate_routes(
    data: dict[str, Any],
    ref_keys: set[str] | None = None,
    min_routes_override: int | None = None,
) -> tuple[list[str], list[str]]:
    """返回 (fails, warns)。fails 非空时禁止生成交付物。"""
    fails: list[str] = []
    warns: list[str] = []

    if not isinstance(data, dict):
        return ["根节点必须是 JSON 对象"], []

    meta = data.get("meta")
    if not isinstance(meta, dict):
        fails.append("缺少 meta 对象")
        meta = {}

    for field, label in (
        ("problem_title", "赛题名称"),
        ("competition", "目标竞赛"),
        ("core_contradiction", "一句话核心矛盾"),
        ("data_summary", "数据现状摘要"),
    ):
        v = meta.get(field)
        if not _nonempty(v):
            fails.append(f"meta.{field}（{label}）缺失或为空")
        elif _has_placeholder(v):
            fails.append(f"meta.{field} 含未完成占位符：{v}")

    openness = str(meta.get("problem_openness") or "open").strip().lower()
    if openness not in ("open", "semi_open", "closed"):
        warns.append(f"meta.problem_openness='{openness}' 非标准值（open|semi_open|closed），按 open 处理")
        openness = "open"

    sub_qs = meta.get("sub_questions")
    sq_ids: list[str] = []
    if not isinstance(sub_qs, list) or not sub_qs:
        fails.append("meta.sub_questions 必须为非空列表（列出所有小问 id/title/expected_deliverable）")
    else:
        for idx, sq in enumerate(sub_qs, 1):
            if not isinstance(sq, dict) or not _nonempty(sq.get("id")) or not _nonempty(sq.get("title")):
                fails.append(f"meta.sub_questions[{idx}] 缺少 id 或 title")
            else:
                sq_ids.append(str(sq["id"]).strip())

    # 1. 往届获奖论文 / 评委点评核验
    benchmarks = data.get("award_benchmarks")
    if not isinstance(benchmarks, list) or not benchmarks:
        if openness in ("open", "semi_open"):
            fails.append("开放/半开放题必须提供至少 1 条 award_benchmarks（往届相似题获奖论文或评委点评经验）")
        else:
            warns.append("未提供 award_benchmarks（建议补充往届同类题参考与防撞车要点）")
    else:
        for idx, b in enumerate(benchmarks, 1):
            if not isinstance(b, dict):
                fails.append(f"award_benchmarks[{idx}] 必须为对象")
                continue
            ev = str(b.get("evidence_type") or "").strip()
            if ev not in EVIDENCE_META:
                fails.append(
                    f"award_benchmarks[{idx}] 的 evidence_type='{ev}' 非法"
                    "（仅允许 verified_paper 或 paradigm_synthesis，防编造获奖论文）"
                )
            elif ev == "verified_paper" and not _nonempty(b.get("source_url")):
                fails.append(f"award_benchmarks[{idx}] 声明为 verified_paper 但缺少 source_url/核验出处")
            for k in ("year_problem", "winning_hook", "transfer_to_current"):
                if not _nonempty(b.get(k)):
                    fails.append(f"award_benchmarks[{idx}] 缺少必填字段 {k}")
                elif _has_placeholder(b.get(k)):
                    fails.append(f"award_benchmarks[{idx}].{k} 含占位符")

    # 2. 文献映射检查
    lit_syn = data.get("literature_synthesis") or []
    if isinstance(lit_syn, list):
        for idx, item in enumerate(lit_syn, 1):
            if not isinstance(item, dict):
                continue
            ck = str(item.get("cite_key") or "").strip()
            if ref_keys is not None and ck and ck not in ref_keys:
                fails.append(f"literature_synthesis[{idx}] 引用了 references.csv 中不存在的 cite_key='{ck}'")

    # 3. 候选路线检查
    routes = data.get("routes")
    min_routes = min_routes_override if min_routes_override is not None else (2 if openness == "closed" else 3)
    if not isinstance(routes, list) or len(routes) < min_routes:
        fails.append(f"候选路线数量不足：当前 {len(routes) if isinstance(routes, list) else 0} 条，要求至少 {min_routes} 条（openness={openness}）")
        return fails, warns

    seen_ids: set[str] = set()
    innov_scores: list[float] = []
    stab_scores: list[float] = []
    non_hybrid_tags: list[tuple[str, list[str]]] = []

    for idx, r in enumerate(routes, 1):
        if not isinstance(r, dict):
            fails.append(f"routes[{idx}] 必须为对象")
            continue
        rid = str(r.get("id") or f"R{idx}").strip()
        if rid in seen_ids:
            fails.append(f"路线 id 重复：{rid}")
        seen_ids.add(rid)

        tier = str(r.get("tier") or "").strip().lower()
        if tier not in VALID_TIERS:
            fails.append(f"路线 {rid} 的 tier='{tier}' 非法（允许：{', '.join(VALID_TIERS)}）")

        for k, label in (
            ("name", "路线名称"),
            ("tagline", "一句话定位"),
            ("o_award_hook", "区分度/记忆点"),
            ("data_dependency", "数据依赖"),
            ("falsification_test", "可证伪与 S6 验证路径"),
            ("fallback_plan", "退化兜底 Fallback"),
        ):
            v = r.get(k)
            if not _nonempty(v):
                fails.append(f"路线 {rid} 缺少必填项 {k}（{label}）")
            elif _has_placeholder(v):
                fails.append(f"路线 {rid}.{k} 含占位符：{v}")

        # 创新性 & 稳定性坐标
        for sc_key in ("innovation_score", "stability_score"):
            sv = r.get(sc_key)
            if not isinstance(sv, (int, float)) or not (1.0 <= float(sv) <= 5.0):
                fails.append(f"路线 {rid}.{sc_key} 必须是 [1.0, 5.0] 数值，当前：{sv}")
            else:
                (innov_scores if sc_key == "innovation_score" else stab_scores).append(float(sv))

        # 范式标签
        ptags = r.get("paradigm_tags")
        if not isinstance(ptags, list) or len([t for t in ptags if _nonempty(t)]) < 2:
            fails.append(f"路线 {rid}.paradigm_tags 至少需要 2 个核心范式标签（用于正交发散校验）")
        elif tier != "hybrid":
            non_hybrid_tags.append((rid, [str(t) for t in ptags]))

        # 6 维合理性审计
        audit = r.get("rationality_audit")
        has_risk = False
        if not isinstance(audit, dict):
            fails.append(f"路线 {rid} 缺少 rationality_audit（6 维合理性评估）")
        else:
            for dkey, dlabel, _ in RATIONALITY_DIMS:
                cell = audit.get(dkey)
                if not isinstance(cell, dict):
                    fails.append(f"路线 {rid}.rationality_audit 缺少维度 {dkey}（{dlabel}）")
                    continue
                sc = cell.get("score")
                st = str(cell.get("status") or "").strip().upper()
                rat = cell.get("rationale")
                if not isinstance(sc, (int, float)) or not (1 <= float(sc) <= 5):
                    fails.append(f"路线 {rid}.{dkey}.score 须在 1–5 之间")
                if st not in STATUS_META:
                    fails.append(f"路线 {rid}.{dkey}.status='{st}' 非法（仅允许 PASS/WARN/RISK）")
                elif st == "RISK":
                    has_risk = True
                if not _nonempty(rat) or _has_placeholder(rat):
                    fails.append(f"路线 {rid}.{dkey}.rationale 缺失或含占位符")

        # 高创新或有 RISK 维度：强制 Observable Proxy + >=2 条评委挑刺与防御
        innov_val = float(r.get("innovation_score") or 0)
        critiques = r.get("judge_critiques")
        if innov_val >= 4.0 or has_risk:
            if not _nonempty(r.get("observable_proxy")):
                fails.append(f"路线 {rid} 属高创新(>=4.0)或含 RISK 项，必须填写 observable_proxy（可观测代理）")
            if not isinstance(critiques, list) or len(critiques) < 2:
                fails.append(f"路线 {rid} 属高创新(>=4.0)或含 RISK 项，至少给出 2 条 judge_critiques（评委弱点与防御）")
        elif not isinstance(critiques, list) or len(critiques) < 1:
            warns.append(f"路线 {rid} 建议至少填写 1 条 judge_critiques（潜在弱点与防御）")

        # 小问覆盖校验
        sq_plan = r.get("sub_question_plan")
        if not isinstance(sq_plan, list) or not sq_plan:
            fails.append(f"路线 {rid} 缺少 sub_question_plan（逐小问建模安排）")
        else:
            covered_qids = set()
            for item in sq_plan:
                if not isinstance(item, dict):
                    continue
                qid = str(item.get("qid") or "").strip()
                covered_qids.add(qid)
                if not _nonempty(item.get("main_model")):
                    fails.append(f"路线 {rid} 小问 {qid or '?'} 缺少 main_model")
            missing_q = [q for q in sq_ids if q not in covered_qids]
            if missing_q:
                fails.append(f"路线 {rid} 的 sub_question_plan 未覆盖小问：{missing_q}")

        # 文献引用核验
        lrefs = r.get("literature_refs") or []
        if ref_keys is not None and isinstance(lrefs, list):
            for ck in lrefs:
                cks = str(ck).strip()
                if cks and cks not in ref_keys:
                    fails.append(f"路线 {rid} 引用了 references.csv 中不存在的 cite_key='{cks}'")

    # 4. 正交发散跨度门禁（防伪发散）
    if len(routes) >= 3 and len(innov_scores) >= 3 and len(stab_scores) >= 3:
        innov_span = max(innov_scores) - min(innov_scores)
        stab_span = max(stab_scores) - min(stab_scores)
        if innov_span < 1.5:
            fails.append(
                f"发散度不足（创新性跨度 {innov_span:.2f} < 1.50）：候选路线扎堆，必须拉开稳健型与创新破局型梯度"
            )
        if stab_span < 1.0:
            fails.append(
                f"稳定性梯度不足（稳定性跨度 {stab_span:.2f} < 1.00）：候选路线未能呈现真实的风险—收益权衡"
            )

    for i in range(len(non_hybrid_tags)):
        for j in range(i + 1, len(non_hybrid_tags)):
            r1, t1 = non_hybrid_tags[i]
            r2, t2 = non_hybrid_tags[j]
            jac = _jaccard(t1, t2)
            if jac >= 0.8:
                fails.append(
                    f"路线 {r1} 与 {r2} 范式高度雷同（paradigm_tags Jaccard={jac:.2f} >= 0.80），属伪发散选项"
                )

    # 5. Agent 推荐区检查
    rec = data.get("agent_recommendation")
    if not isinstance(rec, dict) or not _nonempty(rec.get("summary")):
        warns.append("建议补充 agent_recommendation.summary 与 open_questions 方便用户快速拍板")
    else:
        def_id = str(rec.get("default_route_id") or "").strip()
        if def_id and def_id not in seen_ids:
            fails.append(f"agent_recommendation.default_route_id='{def_id}' 不在 routes id 列表 {sorted(seen_ids)} 中")

    return fails, warns


def _render_quadrant_svg(routes: list[dict[str, Any]]) -> str:
    """绘制 创新性(X:1-5) × 稳定性(Y:1-5) 2D 象限 SVG 图。"""
    w, h = 540, 340
    pl, pr, pt, pb = 58, 28, 26, 48
    pw, ph = w - pl - pr, h - pt - pb

    def sx(v: float) -> float:
        return pl + (max(1.0, min(5.0, v)) - 1.0) / 4.0 * pw

    def sy(v: float) -> float:
        return pt + ph - (max(1.0, min(5.0, v)) - 1.0) / 4.0 * ph

    mx, my = sx(3.0), sy(3.0)
    parts: list[str] = [
        f'<svg viewBox="0 0 {w} {h}" class="quad-svg" role="img" aria-label="Innovation vs Stability Quadrant">',
        f'<rect x="{pl}" y="{pt}" width="{pw}" height="{ph}" fill="#FCFBF9" stroke="#D8D3C8" stroke-width="1"/>',
        # 四个语义象限底色
        f'<rect x="{pl}" y="{pt}" width="{mx - pl:.1f}" height="{my - pt:.1f}" fill="#EDF3F6" opacity="0.55"/>',
        f'<rect x="{mx:.1f}" y="{pt}" width="{pl + pw - mx:.1f}" height="{my - pt:.1f}" fill="#E6F4EE" opacity="0.65"/>',
        f'<rect x="{pl}" y="{my:.1f}" width="{mx - pl:.1f}" height="{pt + ph - my:.1f}" fill="#F3EFEA" opacity="0.6"/>',
        f'<rect x="{mx:.1f}" y="{my:.1f}" width="{pl + pw - mx:.1f}" height="{pt + ph - my:.1f}" fill="#FCF3E8" opacity="0.6"/>',
        # 象限标签
        f'<text x="{pl + 10}" y="{pt + 18}" font-size="11" fill="#4E6E81" font-weight="600">稳健保底区（高稳定 · 易撞车）</text>',
        f'<text x="{pl + pw - 10}" y="{pt + 18}" text-anchor="end" font-size="11" fill="#236B52" font-weight="700">冲 O 甜蜜区（高创新 · 可落地）</text>',
        f'<text x="{pl + 10}" y="{pt + ph - 10}" font-size="10.5" fill="#8A8175">低效区（避免）</text>',
        f'<text x="{pl + pw - 10}" y="{pt + ph - 10}" text-anchor="end" font-size="11" fill="#9A5B13" font-weight="600">高风险探索区（强依赖 Fallback）</text>',
    ]
    # 网格线与刻度
    for tick in (1, 2, 3, 4, 5):
        tx, ty = sx(tick), sy(tick)
        dash = ' stroke-dasharray="4 3"' if tick == 3 else ""
        col = "#B7B0A3" if tick == 3 else "#E7E2D8"
        parts.append(f'<line x1="{tx:.1f}" y1="{pt}" x2="{tx:.1f}" y2="{pt + ph}" stroke="{col}" stroke-width="1"{dash}/>')
        parts.append(f'<line x1="{pl}" y1="{ty:.1f}" x2="{pl + pw}" y2="{ty:.1f}" stroke="{col}" stroke-width="1"{dash}/>')
        parts.append(f'<text x="{tx:.1f}" y="{pt + ph + 16}" text-anchor="middle" font-size="11" fill="#666">{tick}</text>')
        parts.append(f'<text x="{pl - 10}" y="{ty + 4:.1f}" text-anchor="end" font-size="11" fill="#666">{tick}</text>')

    parts.append(f'<text x="{pl + pw / 2:.1f}" y="{h - 8}" text-anchor="middle" font-size="12" font-weight="600" fill="#2B3440">创新性与区分度（Innovation Score →）</text>')
    parts.append(f'<text x="16" y="{pt + ph / 2:.1f}" text-anchor="middle" font-size="12" font-weight="600" fill="#2B3440" transform="rotate(-90 16 {pt + ph / 2:.1f})">稳定性与落地度（Stability →）</text>')

    # 路线气泡
    placed: list[tuple[float, float]] = []
    for r in routes:
        rid = str(r.get("id") or "")
        tier = str(r.get("tier") or "balanced").lower()
        tinfo = TIER_META.get(tier, TIER_META["balanced"])
        cx = sx(float(r.get("innovation_score", 3.0)))
        cy = sy(float(r.get("stability_score", 3.0)))
        # 轻微防重叠偏移标签
        label_dy = -16
        for px, py in placed:
            if abs(cx - px) < 55 and abs(cy - py) < 28:
                label_dy = 22
        placed.append((cx, cy))
        is_rec = bool(r.get("recommended"))
        rad = 14 if is_rec else 11
        ring = f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad + 4}" fill="none" stroke="{tinfo["color"]}" stroke-width="1.8" stroke-dasharray="3 2"/>' if is_rec else ""
        parts.append(
            f'<g class="quad-point" data-route="{_esc(rid)}" onclick="selectRouteTab(\'{_esc(rid)}\')" style="cursor:pointer">'
            f'{ring}'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad}" fill="{tinfo["color"]}" stroke="#FFFFFF" stroke-width="2"/>'
            f'<text x="{cx:.1f}" y="{cy + 4:.1f}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#FFFFFF">{_esc(rid)}</text>'
            f'<text x="{cx:.1f}" y="{cy + label_dy:.1f}" text-anchor="middle" font-size="10.5" font-weight="600" fill="#1F2933">{_esc(r.get("name", "")[:14])}</text>'
            f'</g>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


def _render_coupling_svg(route: dict[str, Any], sub_questions: list[dict[str, Any]]) -> str:
    """为单条路线绘制跨小问耦合架构 SVG 流程图。"""
    plans = {str(p.get("qid")): p for p in (route.get("sub_question_plan") or []) if isinstance(p, dict)}
    qids = [str(sq.get("id")) for sq in sub_questions if isinstance(sq, dict)]
    if not qids:
        qids = list(plans.keys())
    n = max(1, len(qids))
    box_w, box_h, gap = 165, 68, 44
    pad_x, pad_y = 18, 22
    total_w = pad_x * 2 + n * box_w + (n - 1) * gap
    total_h = 132

    tier = str(route.get("tier") or "balanced").lower()
    tinfo = TIER_META.get(tier, TIER_META["balanced"])
    pos: dict[str, tuple[float, float]] = {}

    parts = [
        f'<svg viewBox="0 0 {total_w} {total_h}" class="flow-svg" role="img" aria-label="Cross-question coupling diagram">',
        "<defs><marker id='arr-" + _esc(route.get("id")) + "' viewBox='0 0 10 10' refX='8' refY='5' markerWidth='6' markerHeight='6' orient='auto-start-reverse'>"
        f"<path d='M 0 1 L 10 5 L 0 9 z' fill='{tinfo['color']}'/></marker></defs>",
    ]
    for i, qid in enumerate(qids):
        x = pad_x + i * (box_w + gap)
        y = pad_y
        pos[qid] = (x, y)
        plan = plans.get(qid, {})
        model_txt = str(plan.get("main_model") or "")
        if len(model_txt) > 22:
            model_txt = model_txt[:21] + "…"
        upg = str(plan.get("signature_upgrade") or "")
        if len(upg) > 22:
            upg = upg[:21] + "…"
        parts.append(
            f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="8" fill="{tinfo["bg"]}" stroke="{tinfo["color"]}" stroke-width="1.5"/>'
            f'<text x="{x + 10}" y="{y + 19}" font-size="11.5" font-weight="700" fill="{tinfo["color"]}">{_esc(qid)}</text>'
            f'<text x="{x + 10}" y="{y + 38}" font-size="11" font-weight="600" fill="#1F2933">{_esc(model_txt)}</text>'
            f'<text x="{x + 10}" y="{y + 56}" font-size="10" fill="#52606D">{_esc(upg or "基线直推")}</text>'
        )

    edges = route.get("coupling_edges")
    if not isinstance(edges, list) or not edges:
        edges = [{"from": qids[i], "to": qids[i + 1], "label": "输出传递"} for i in range(len(qids) - 1)]

    marker_id = f"arr-{_esc(route.get('id'))}"
    for idx, e in enumerate(edges):
        if not isinstance(e, dict):
            continue
        u, v = str(e.get("from") or ""), str(e.get("to") or "")
        if u not in pos or v not in pos or u == v:
            continue
        ux, uy = pos[u]
        vx, vy = pos[v]
        lbl = str(e.get("label") or "")[:16]
        ui, vi = qids.index(u), qids.index(v)
        if vi == ui + 1:
            x1, y1 = ux + box_w, uy + box_h / 2
            x2, y2 = vx - 2, vy + box_h / 2
            parts.append(
                f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                f'stroke="{tinfo["color"]}" stroke-width="1.6" marker-end="url(#{marker_id})"/>'
            )
            if lbl:
                parts.append(
                    f'<text x="{(x1 + x2) / 2:.1f}" y="{y1 - 8:.1f}" text-anchor="middle" font-size="9.5" fill="#4A5568">{_esc(lbl)}</text>'
                )
        else:
            # 跨跳或反馈弧线走下方
            x1, y1 = ux + box_w / 2, uy + box_h
            x2, y2 = vx + box_w / 2, vy + box_h + 2
            arc_y = pad_y + box_h + 24 + (idx % 2) * 14
            dash = ' stroke-dasharray="4 3"' if vi < ui else ""
            parts.append(
                f'<path d="M {x1:.1f} {y1:.1f} Q {(x1 + x2) / 2:.1f} {arc_y:.1f} {x2:.1f} {y2:.1f}" '
                f'fill="none" stroke="{tinfo["color"]}" stroke-width="1.4"{dash} marker-end="url(#{marker_id})"/>'
            )
            if lbl:
                parts.append(
                    f'<text x="{(x1 + x2) / 2:.1f}" y="{arc_y - 2:.1f}" text-anchor="middle" font-size="9.5" fill="#4A5568">{_esc(lbl)}</text>'
                )

    parts.append("</svg>")
    return "\n".join(parts)


def render_html(data: dict[str, Any], warns: list[str]) -> str:
    meta = data.get("meta", {})
    routes = data.get("routes", [])
    sub_qs = meta.get("sub_questions", [])
    benchmarks = data.get("award_benchmarks", [])
    lit_syn = data.get("literature_synthesis", [])
    rec = data.get("agent_recommendation", {}) or {}

    quad_svg = _render_quadrant_svg(routes)
    default_rid = str(rec.get("default_route_id") or (routes[0]["id"] if routes else ""))

    # 子问题列表 HTML
    sq_chips = "".join(
        f'<div class="sq-chip"><span class="sq-id">{_esc(sq.get("id"))}</span>'
        f'<strong>{_esc(sq.get("title"))}</strong>'
        f'<span class="sq-deliv">交付形态：{_esc(sq.get("expected_deliverable", "-"))}</span></div>'
        for sq in sub_qs
    )

    # 往届获奖论文卡片
    bench_html = ""
    for b in benchmarks:
        ev = str(b.get("evidence_type") or "paradigm_synthesis")
        em = EVIDENCE_META.get(ev, EVIDENCE_META["paradigm_synthesis"])
        src_link = ""
        if _nonempty(b.get("source_url")):
            u = _esc(b["source_url"])
            src_link = f'<a class="src-link" href="{u}" target="_blank" rel="noopener">核验来源 ↗</a>'
        award_badge = f'<span class="pill award-pill">{_esc(b.get("award_level"))}</span>' if b.get("award_level") else ""
        bench_html += (
            '<div class="bench-card">'
            f'<div class="bench-head"><strong>{_esc(b.get("year_problem"))}</strong>'
            f'<span class="pill" style="background:{em["bg"]};color:{em["color"]}">{_esc(em["label"])}</span>'
            f'{award_badge}'
            f'{src_link}</div>'
            f'<p><b>获奖亮点：</b>{_esc(b.get("winning_hook"))}</p>'
            f'<p><b>评委雷区/避坑：</b>{_esc(b.get("judge_pitfalls") or b.get("cliche_to_avoid") or "无特别标注")}</p>'
            f'<p><b>本题可迁移与差异：</b>{_esc(b.get("transfer_to_current"))}</p>'
            '</div>'
        )
    if not bench_html:
        bench_html = '<p class="muted">本封闭题未单独收录往届开放题获奖论文，可结合右侧文献映射审阅。</p>'

    # 文献映射表
    lit_rows = ""
    for item in lit_syn:
        if not isinstance(item, dict):
            continue
        used = " ".join(f'<span class="mini-tag">{_esc(r)}</span>' for r in (item.get("used_in_routes") or []))
        lit_rows += (
            "<tr>"
            f"<td><code>{_esc(item.get('cite_key'))}</code></td>"
            f"<td>{_esc(item.get('core_method'))}</td>"
            f"<td>{used or '<span class=\"muted\">未使用</span>'}</td>"
            f"<td>{_esc(item.get('adaptation') or item.get('rejected_reason') or '-')}</td>"
            "</tr>"
        )
    lit_html = (
        '<table class="compact-table"><thead><tr><th>cite_key</th><th>原方法</th><th>采纳路线</th><th>本题改造 / 弃用原因</th></tr></thead>'
        f'<tbody>{lit_rows}</tbody></table>'
        if lit_rows
        else '<p class="muted">未关联 S3 文献条目（若 S3 为 N/A 或 WAIVED 可忽略）。</p>'
    )

    # 横向对比矩阵
    matrix_rows = ""
    for r in routes:
        rid = str(r.get("id"))
        tier = str(r.get("tier") or "balanced").lower()
        tinfo = TIER_META.get(tier, TIER_META["balanced"])
        audit = r.get("rationality_audit") or {}
        dim_cells = ""
        for dkey, _, _ in RATIONALITY_DIMS:
            c = audit.get(dkey) or {}
            st = str(c.get("status") or "WARN").upper()
            sm = STATUS_META.get(st, STATUS_META["WARN"])
            sc = c.get("score", "-")
            tip = _esc(c.get("rationale", ""))
            dim_cells += (
                f'<td title="{tip}"><span class="status-pill" '
                f'style="background:{sm["bg"]};color:{sm["color"]};border-color:{sm["border"]}">'
                f'{_esc(st)} · {sc}/5</span></td>'
            )
        col_risk = COLLISION_LABEL.get(str(r.get("collision_risk") or "medium").lower(), str(r.get("collision_risk") or "-"))
        rec_badge = '<span class="rec-badge">★ Agent 推荐</span>' if r.get("recommended") or rid == default_rid else ""
        matrix_rows += (
            f'<tr class="route-row" onclick="selectRouteTab(\'{_esc(rid)}\')" style="cursor:pointer">'
            f'<td><div class="rt-title"><span class="rt-id" style="background:{tinfo["color"]}">{_esc(rid)}</span>'
            f'<strong>{_esc(r.get("name"))}</strong>{rec_badge}</div>'
            f'<div class="rt-sub">{_esc(tinfo["label"])} · 创新 {r.get("innovation_score")}/5 · 稳定 {r.get("stability_score")}/5</div></td>'
            f'{dim_cells}'
            f'<td>{_esc(r.get("estimated_hours", "-"))} h</td>'
            f'<td>{_esc(col_risk)}</td>'
            f'<td class="small-cell">{_esc(r.get("fallback_plan"))}</td>'
            "</tr>"
        )

    # 详情 Tabs 与面板
    tab_btns = ""
    route_panels = ""
    for i, r in enumerate(routes):
        rid = str(r.get("id"))
        tier = str(r.get("tier") or "balanced").lower()
        tinfo = TIER_META.get(tier, TIER_META["balanced"])
        active = " active" if (rid == default_rid or (not default_rid and i == 0)) else ""
        tab_btns += (
            f'<button class="tab-btn{active}" data-tab="{_esc(rid)}" onclick="selectRouteTab(\'{_esc(rid)}\')">'
            f'<span class="dot" style="background:{tinfo["color"]}"></span>{_esc(rid)} · {_esc(r.get("name"))}</button>'
        )

        # 6 维详情条
        audit = r.get("rationality_audit") or {}
        audit_cards = ""
        for dkey, dlabel, _ in RATIONALITY_DIMS:
            c = audit.get(dkey) or {}
            st = str(c.get("status") or "WARN").upper()
            sm = STATUS_META.get(st, STATUS_META["WARN"])
            sc = float(c.get("score") or 0)
            pct = max(0, min(100, int(sc / 5.0 * 100)))
            audit_cards += (
                '<div class="audit-item">'
                f'<div class="audit-top"><span>{_esc(dlabel)}</span>'
                f'<span class="status-pill" style="background:{sm["bg"]};color:{sm["color"]};border-color:{sm["border"]}">'
                f'{_esc(st)} {sc:g}/5</span></div>'
                f'<div class="bar-track"><div class="bar-fill" style="width:{pct}%;background:{sm["color"]}"></div></div>'
                f'<p class="audit-why">{_esc(c.get("rationale"))}</p>'
                '</div>'
            )

        # 逐小问建模明细表
        sq_rows = ""
        for sp in (r.get("sub_question_plan") or []):
            eq_txt = sp.get("key_equations_html") or ""
            eq_block = f'<div class="eq-box">{_esc(eq_txt)}</div>' if eq_txt else ""
            sq_rows += (
                "<tr>"
                f"<td><strong>{_esc(sp.get('qid'))}</strong></td>"
                f"<td>{_esc(sp.get('baseline', '-'))}</td>"
                f"<td><strong>{_esc(sp.get('main_model', '-'))}</strong>{eq_block}</td>"
                f"<td>{_esc(sp.get('signature_upgrade', '-'))}</td>"
                f"<td>{_esc(sp.get('outputs', '-'))}</td>"
                "</tr>"
            )

        # 评委挑刺与防御
        crit_html = ""
        for cr in (r.get("judge_critiques") or []):
            if not isinstance(cr, dict):
                continue
            crit_html += (
                '<div class="crit-item">'
                f'<div class="crit-q">⚠ 潜在挑刺：{_esc(cr.get("weakness"))}</div>'
                f'<div class="crit-a">🛡 防御策略：{_esc(cr.get("defense"))}</div>'
                '</div>'
            )

        ptags_html = "".join(f'<span class="mini-tag">{_esc(t)}</span>' for t in (r.get("paradigm_tags") or []))
        lrefs_html = "".join(f'<code class="cite-chip">{_esc(c)}</code>' for c in (r.get("literature_refs") or []))
        flow_svg = _render_coupling_svg(r, sub_qs)

        route_panels += f"""
        <div class="route-panel{active}" id="panel-{_esc(rid)}" data-route-panel="{_esc(rid)}">
          <div class="panel-header" style="border-left:5px solid {tinfo['color']}">
            <div>
              <div class="panel-badges">
                <span class="pill" style="background:{tinfo['bg']};color:{tinfo['color']}">{_esc(tinfo['label'])}</span>
                <span class="pill">创新 {r.get('innovation_score')}/5</span>
                <span class="pill">稳定 {r.get('stability_score')}/5</span>
                <span class="pill">预计耗时 {_esc(r.get('estimated_hours', '-'))} h</span>
              </div>
              <h3>{_esc(rid)}：{_esc(r.get('name'))}</h3>
              <p class="tagline">{_esc(r.get('tagline'))}</p>
              <div class="tag-row">核心范式：{ptags_html}</div>
            </div>
            <div class="hook-box">
              <div class="hook-label">O 奖记忆点 / 区分度</div>
              <div>{_esc(r.get('o_award_hook'))}</div>
            </div>
          </div>

          <div class="sub-block">
            <h4>跨小问耦合架构</h4>
            <div class="flow-wrap">{flow_svg}</div>
          </div>

          <div class="sub-block">
            <h4>逐小问建模设计（基线 → 主模型 → 特色升阶）</h4>
            <table class="compact-table">
              <thead><tr><th>小问</th><th>可解释基线</th><th>主模型与核心式</th><th>递进特色亮点</th><th>核心产出/图表</th></tr></thead>
              <tbody>{sq_rows}</tbody>
            </table>
          </div>

          <div class="sub-block">
            <h4>6 维合理性审计明细</h4>
            <div class="audit-grid">{audit_cards}</div>
          </div>

          <div class="two-col">
            <div class="info-card">
              <h4>实证边界、证伪与退化兜底</h4>
              <p><b>数据依赖：</b>{_esc(r.get('data_dependency'))}</p>
              <p><b>可观测代理 (Observable Proxy)：</b>{_esc(r.get('observable_proxy') or '直接观测量（无需代理）')}</p>
              <p><b>S6 可证伪检验路径：</b>{_esc(r.get('falsification_test'))}</p>
              <p><b>失败退化 Fallback：</b>{_esc(r.get('fallback_plan'))}</p>
              <p><b>S3 文献溯源：</b>{lrefs_html or '<span class="muted">无</span>'}</p>
            </div>
            <div class="info-card">
              <h4>评委最可能挑刺的弱点 & 防御</h4>
              {crit_html or '<p class="muted">未列出额外弱点。</p>'}
            </div>
          </div>
        </div>
        """

    # 开放待人脑裁决的问题
    oq_items = "".join(f"<li>{_esc(q)}</li>" for q in (rec.get("open_questions") or []))
    warn_banner = ""
    if warns:
        warn_li = "".join(f"<li>{_esc(w)}</li>" for w in warns)
        warn_banner = f'<div class="warn-box"><strong>门禁提示（WARN，非阻塞）：</strong><ul>{warn_li}</ul></div>'

    # 供前端 JS 混搭器使用的轻量元数据
    client_payload = json.dumps(
        {
            "problem_title": meta.get("problem_title", ""),
            "default_route_id": default_rid,
            "routes": [
                {
                    "id": str(r.get("id")),
                    "name": str(r.get("name")),
                    "tier": TIER_META.get(str(r.get("tier", "balanced")).lower(), TIER_META["balanced"])["label"],
                    "sub_models": {
                        str(sp.get("qid")): str(sp.get("main_model"))
                        for sp in (r.get("sub_question_plan") or [])
                        if isinstance(sp, dict)
                    },
                }
                for r in routes
            ],
            "sub_questions": [{"id": str(sq.get("id")), "title": str(sq.get("title"))} for sq in sub_qs],
        },
        ensure_ascii=False,
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>模型设计方案总览 · {_esc(meta.get('problem_title', 'Math Modeling'))}</title>
<style>
  :root {{
    --bg: #F6F4EF;
    --surface: #FFFFFF;
    --surface-soft: #FAF8F4;
    --ink: #1F2933;
    --muted: #5C6773;
    --border: #E2DDD2;
    --navy: #1E3A5F;
    --sage: #2E6F5E;
    --ochre: #B4691E;
    --crimson: #A62E3C;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.58;
  }}
  .wrap {{ max-width: 1260px; margin: 0 auto; padding: 24px 20px 64px; }}
  .stop-banner {{
    background: #1E3A5F;
    color: #FFFFFF;
    border-radius: 10px;
    padding: 12px 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 18px;
  }}
  .stop-tag {{
    background: #E09F3E;
    color: #1A1A1A;
    font-weight: 700;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 999px;
    letter-spacing: 0.4px;
  }}
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px 22px;
    margin-bottom: 18px;
    box-shadow: 0 2px 8px rgba(31,41,51,0.04);
  }}
  h1 {{ margin: 0 0 8px; font-size: 24px; color: var(--navy); }}
  h2 {{ margin: 0 0 14px; font-size: 18px; color: var(--navy); display: flex; align-items: center; gap: 8px; }}
  h3 {{ margin: 6px 0; font-size: 18px; }}
  h4 {{ margin: 0 0 10px; font-size: 14.5px; color: var(--navy); }}
  .meta-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }}
  .pill {{
    display: inline-block;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 999px;
    background: #EFECE5;
    color: #3B4652;
    font-weight: 600;
  }}
  .award-pill {{ background: #FFF2CC; color: #7F5A00; }}
  .core-box {{
    background: #F0F5FA;
    border-left: 4px solid var(--navy);
    padding: 12px 16px;
    border-radius: 6px;
    margin: 12px 0;
  }}
  .sq-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; margin-top: 12px; }}
  .sq-chip {{
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 3px;
    font-size: 13px;
  }}
  .sq-id {{ font-size: 11px; font-weight: 700; color: var(--navy); text-transform: uppercase; }}
  .sq-deliv {{ font-size: 12px; color: var(--muted); }}
  .hero-grid {{ display: grid; grid-template-columns: 1.25fr 1fr; gap: 18px; align-items: start; }}
  @media (max-width: 920px) {{ .hero-grid, .two-col {{ grid-template-columns: 1fr !important; }} }}
  .quad-svg {{ width: 100%; height: auto; display: block; }}
  .rec-card {{
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 16px;
  }}
  .rec-card ul {{ margin: 8px 0 0 18px; padding: 0; font-size: 13.5px; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  .bench-card {{
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px 14px;
    margin-bottom: 10px;
    font-size: 13.5px;
  }}
  .bench-card p {{ margin: 5px 0; }}
  .bench-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 6px; }}
  .src-link {{ margin-left: auto; font-size: 12px; color: var(--navy); text-decoration: none; font-weight: 600; }}
  .table-scroll {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border-bottom: 1px solid var(--border); padding: 10px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #F4F1EA; color: var(--navy); font-weight: 700; white-space: nowrap; }}
  .route-row:hover {{ background: #FAF8F2; }}
  .rt-title {{ display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }}
  .rt-id {{ color: #FFF; font-weight: 700; font-size: 11.5px; padding: 2px 7px; border-radius: 5px; }}
  .rt-sub {{ font-size: 11.5px; color: var(--muted); margin-top: 3px; }}
  .rec-badge {{ font-size: 11px; background: #FFF2CC; color: #8A5A00; padding: 1px 7px; border-radius: 999px; font-weight: 700; }}
  .status-pill {{
    display: inline-block;
    font-size: 11.5px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid;
    white-space: nowrap;
  }}
  .small-cell {{ font-size: 12px; max-width: 210px; }}
  .tabs-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; align-items: center; }}
  .tab-btn {{
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--ink);
    padding: 8px 14px;
    border-radius: 8px;
    font-size: 13.5px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 7px;
  }}
  .tab-btn.active {{ background: var(--navy); color: #FFF; border-color: var(--navy); }}
  .tab-btn .dot {{ width: 9px; height: 9px; border-radius: 50%; display: inline-block; }}
  .toggle-all-btn {{
    margin-left: auto;
    border: 1px dashed var(--navy);
    background: transparent;
    color: var(--navy);
    padding: 6px 12px;
    border-radius: 8px;
    font-size: 12.5px;
    cursor: pointer;
  }}
  .route-panel {{ display: none; }}
  .route-panel.active, .show-all .route-panel {{ display: block; margin-bottom: 24px; padding-bottom: 18px; border-bottom: 2px dashed var(--border); }}
  .panel-header {{
    background: var(--surface-soft);
    border-radius: 8px;
    padding: 14px 16px;
    display: flex;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
    margin-bottom: 14px;
  }}
  .panel-badges {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }}
  .tagline {{ margin: 4px 0 8px; color: var(--muted); font-size: 13.5px; }}
  .tag-row {{ font-size: 12.5px; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
  .mini-tag {{ background: #EAE6DC; color: #334155; font-size: 11.5px; padding: 2px 7px; border-radius: 4px; }}
  .cite-chip {{ background: #EDF2F7; color: #1E3A5F; padding: 2px 6px; border-radius: 4px; margin-right: 5px; font-size: 12px; }}
  .hook-box {{
    background: #FFF9ED;
    border: 1px solid #EBD3A7;
    border-radius: 8px;
    padding: 10px 14px;
    max-width: 340px;
    font-size: 13px;
  }}
  .hook-label {{ font-size: 11px; font-weight: 700; color: #8A5A00; margin-bottom: 4px; text-transform: uppercase; }}
  .sub-block {{ margin-bottom: 16px; }}
  .flow-wrap {{ overflow-x: auto; background: #FCFBF9; border: 1px solid var(--border); border-radius: 8px; padding: 8px; }}
  .flow-svg {{ min-width: 520px; width: 100%; max-height: 150px; display: block; }}
  .eq-box {{
    margin-top: 5px;
    padding: 4px 8px;
    background: #F5F7FA;
    border-left: 3px solid #94A3B8;
    font-family: "Cambria Math", "STIX Two Math", Georgia, serif;
    font-size: 12.5px;
    color: #1E293B;
  }}
  .audit-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 10px; }}
  .audit-item {{ background: var(--surface-soft); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }}
  .audit-top {{ display: flex; justify-content: space-between; align-items: center; font-size: 13px; font-weight: 600; margin-bottom: 6px; }}
  .bar-track {{ height: 6px; background: #E5E0D5; border-radius: 999px; overflow: hidden; margin-bottom: 6px; }}
  .bar-fill {{ height: 100%; border-radius: 999px; }}
  .audit-why {{ margin: 0; font-size: 12.5px; color: #4A5568; }}
  .info-card {{ background: var(--surface-soft); border: 1px solid var(--border); border-radius: 8px; padding: 14px; font-size: 13px; }}
  .info-card p {{ margin: 6px 0; }}
  .crit-item {{ background: #FFF; border: 1px solid var(--border); border-radius: 6px; padding: 9px 11px; margin-bottom: 8px; }}
  .crit-q {{ font-weight: 600; color: var(--crimson); margin-bottom: 4px; }}
  .crit-a {{ color: #2D4A3E; }}
  .warn-box {{ background: #FEF6E7; border: 1px solid #EAC48E; color: #7A470E; border-radius: 8px; padding: 10px 14px; margin-bottom: 16px; font-size: 13px; }}
  .muted {{ color: var(--muted); font-size: 13px; }}
  details summary {{ cursor: pointer; font-weight: 700; color: var(--navy); font-size: 16px; }}
  /* 决策工作台 */
  .decision-card {{ border: 2px solid var(--navy); }}
  .mode-switch {{ display: flex; gap: 14px; flex-wrap: wrap; margin-bottom: 12px; font-size: 14px; font-weight: 600; }}
  .remix-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; margin: 10px 0 14px; }}
  .remix-item {{ background: var(--surface-soft); border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-size: 13px; }}
  select, textarea {{
    width: 100%;
    padding: 8px 10px;
    border: 1px solid #C9C3B6;
    border-radius: 6px;
    font-family: inherit;
    font-size: 13px;
    margin-top: 5px;
    background: #FFF;
  }}
  .btn-row {{ display: flex; gap: 10px; flex-wrap: wrap; margin-top: 12px; }}
  .btn-primary {{
    background: var(--navy);
    color: #FFF;
    border: none;
    padding: 10px 18px;
    border-radius: 8px;
    font-size: 14px;
    font-weight: 700;
    cursor: pointer;
  }}
  .btn-secondary {{
    background: #EFECE5;
    color: var(--ink);
    border: 1px solid var(--border);
    padding: 10px 16px;
    border-radius: 8px;
    font-size: 13.5px;
    font-weight: 600;
    cursor: pointer;
  }}
  pre.out-preview {{
    background: #1B2430;
    color: #E6EDF3;
    padding: 12px 14px;
    border-radius: 8px;
    font-size: 12.5px;
    overflow-x: auto;
    margin-top: 12px;
    white-space: pre-wrap;
  }}
  .toast {{ font-size: 13px; color: var(--sage); font-weight: 700; margin-left: 6px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="stop-banner">
    <div>
      <span class="stop-tag">S4a · WAITING_HUMAN 审核停顿</span>
      <span style="margin-left:10px;font-weight:600">请先审阅候选建模路线，选定（或混搭）方案后将底部决策指令发回 Agent，再进入 S4b 形式化与写代码。</span>
    </div>
    <div style="font-size:12.5px;opacity:.9">离线单文件总览 · 零外部依赖</div>
  </div>

  {warn_banner}

  <section class="card">
    <div class="meta-row">
      <span class="pill">竞赛：{_esc(meta.get('competition', '-'))}</span>
      <span class="pill">档位：{_esc(meta.get('mode', 'competition'))}</span>
      <span class="pill">开放度：{_esc(meta.get('problem_openness', 'open'))}</span>
      <span class="pill">时间预算：{_esc(meta.get('time_budget_hours', '-'))} h</span>
      <span class="pill">候选路线：{len(routes)} 条</span>
    </div>
    <h1>{_esc(meta.get('problem_title', '数学建模方案设计总览'))}</h1>
    <div class="core-box">
      <strong>一句话核心矛盾（主线灵魂）：</strong>{_esc(meta.get('core_contradiction'))}
    </div>
    <p class="muted"><b>数据与边界现状：</b>{_esc(meta.get('data_summary'))}</p>
    <div class="sq-grid">{sq_chips}</div>
  </section>

  <section class="card">
    <h2>一、创新性 × 稳定性 2D 象限定位 &amp; 初步建议</h2>
    <div class="hero-grid">
      <div>{quad_svg}</div>
      <div class="rec-card">
        <h4>Agent 综合研判与推荐</h4>
        <p style="font-size:13.5px;margin:6px 0">{_esc(rec.get('summary') or '请结合时间预算与冲奖目标，在左侧象限中权衡稳定性与创新区分度。')}</p>
        {f'<div><strong style="font-size:13px">需要你重点拍板的问题：</strong><ul>{oq_items}</ul></div>' if oq_items else ''}
        <p class="muted" style="margin-top:10px">提示：点击左侧图中的任意路线气泡，或下方矩阵的任意一行，可直接跳转到该路线的完整拆解。</p>
      </div>
    </div>
  </section>

  <section class="card">
    <details open>
      <summary>二、往届类似题获奖论文经验 &amp; S3 文献迁移映射（防撞车与证据锚定）</summary>
      <div class="two-col" style="margin-top:14px">
        <div>
          <h4>往届相似赛题 O/F 奖拆解 &amp; 评委雷区</h4>
          {bench_html}
        </div>
        <div>
          <h4>S3 文献调研方法迁移 / 弃用清单</h4>
          {lit_html}
        </div>
      </div>
    </details>
  </section>

  <section class="card">
    <h2>三、候选路线 6 维合理性全景对比矩阵</h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>建模路线</th>
            <th>答案形态</th>
            <th>数据可辨识</th>
            <th>第一性原理</th>
            <th>求解稳定</th>
            <th>可证伪性</th>
            <th>区分度</th>
            <th>耗时</th>
            <th>撞车风险</th>
            <th>失败兜底 Fallback</th>
          </tr>
        </thead>
        <tbody>{matrix_rows}</tbody>
      </table>
    </div>
  </section>

  <section class="card" id="detail-section">
    <h2>四、路线架构与逐小问深度拆解</h2>
    <div class="tabs-bar">
      {tab_btns}
      <button class="toggle-all-btn" id="toggleAllBtn" onclick="toggleShowAll()">展开全部路线对照</button>
    </div>
    <div id="panels-container">{route_panels}</div>
  </section>

  <section class="card decision-card" id="decision-section">
    <h2>五、人工审定与混搭决策回传台</h2>
    <div class="mode-switch">
      <label><input type="radio" name="pickMode" value="whole" checked onchange="renderDecision()"/> 整套采纳一条路线</label>
      <label><input type="radio" name="pickMode" value="hybrid" onchange="renderDecision()"/> 按小问混搭自定义路线</label>
      <label><input type="radio" name="pickMode" value="revise" onchange="renderDecision()"/> 都不满意，要求补充/重做发散</label>
    </div>

    <div id="whole-box">
      <label style="font-size:13.5px;font-weight:600">选择主路线：</label>
      <select id="wholeRouteSelect" onchange="renderDecision()"></select>
    </div>

    <div id="hybrid-box" style="display:none">
      <div class="muted">为每个小问挑选采用哪条路线的建模思路：</div>
      <div class="remix-grid" id="remixGrid"></div>
    </div>

    <div style="margin-top:12px">
      <label style="font-size:13.5px;font-weight:600">S4b 形式化后（P1）的衔接方式：</label>
      <select id="p1Policy" onchange="renderDecision()">
        <option value="review_p1">保留 S4b 轻量 P1 公式/约束人工复核后再写代码（推荐）</option>
        <option value="auto_after_p1_gate">S4b 通过 check_formulation.py --phase p1 机械门禁后直接进入 S5 求解（赶时间模式）</option>
      </select>
    </div>

    <div style="margin-top:12px">
      <label style="font-size:13.5px;font-weight:600">补充修改意见 / 约束边界 / 假设调整（可选）：</label>
      <textarea id="reviewerNotes" rows="3" placeholder="例如：Q2 保留路线 C 的相变阈值，但删掉不必要的子模块；假设 A3 需在 S6 做 ±20% 压力测试……" oninput="renderDecision()"></textarea>
    </div>

    <div class="btn-row">
      <button class="btn-primary" onclick="copyDecision()">📋 一键复制审核决策给 Agent</button>
      <button class="btn-secondary" onclick="downloadDecisionJson()">⬇ 导出 route_decision.json</button>
      <span class="toast" id="toastMsg"></span>
    </div>
    <pre class="out-preview" id="decisionPreview"></pre>
  </section>
</div>

<script>
const DATA = {client_payload};

function selectRouteTab(rid) {{
  const container = document.getElementById('panels-container');
  container.classList.remove('show-all');
  document.getElementById('toggleAllBtn').textContent = '展开全部路线对照';
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === rid));
  document.querySelectorAll('.route-panel').forEach(p => p.classList.toggle('active', p.dataset.routePanel === rid));
  document.getElementById('detail-section').scrollIntoView({{ behavior: 'smooth', block: 'start' }});
}}

function toggleShowAll() {{
  const container = document.getElementById('panels-container');
  const isAll = container.classList.toggle('show-all');
  document.getElementById('toggleAllBtn').textContent = isAll ? '切回单路线标签页' : '展开全部路线对照';
}}

function initWorkbench() {{
  const sel = document.getElementById('wholeRouteSelect');
  DATA.routes.forEach(r => {{
    const opt = document.createElement('option');
    opt.value = r.id;
    opt.textContent = `${{r.id}} · ${{r.name}}（${{r.tier}}）`;
    if (r.id === DATA.default_route_id) opt.selected = true;
    sel.appendChild(opt);
  }});
  const grid = document.getElementById('remixGrid');
  DATA.sub_questions.forEach(sq => {{
    const div = document.createElement('div');
    div.className = 'remix-item';
    let opts = DATA.routes.map(r => {{
      const m = r.sub_models[sq.id] || r.name;
      const selAttr = r.id === DATA.default_route_id ? 'selected' : '';
      return `<option value="${{r.id}}" ${{selAttr}}>${{r.id}}: ${{m}}</option>`;
    }}).join('');
    div.innerHTML = `<strong>${{sq.id}} · ${{sq.title}}</strong><select class="sq-pick" data-qid="${{sq.id}}" onchange="renderDecision()">${{opts}}</select>`;
    grid.appendChild(div);
  }});
  renderDecision();
}}

function buildDecisionObject() {{
  const mode = document.querySelector('input[name="pickMode"]:checked').value;
  const p1Policy = document.getElementById('p1Policy').value;
  const notes = document.getElementById('reviewerNotes').value.trim();
  const obj = {{
    gate: "S4a_route_selection",
    status: mode === "revise" ? "revise_requested" : "confirmed",
    selection_mode: mode,
    p1_policy: p1Policy,
    notes: notes
  }};
  if (mode === "whole") {{
    const rid = document.getElementById('wholeRouteSelect').value;
    const r = DATA.routes.find(x => x.id === rid);
    obj.selected_route = rid;
    obj.selected_route_name = r ? r.name : rid;
  }} else if (mode === "hybrid") {{
    const mapping = {{}};
    document.querySelectorAll('.sq-pick').forEach(s => {{ mapping[s.dataset.qid] = s.value; }});
    obj.selected_route = "HYBRID(" + Object.entries(mapping).map(([k, v]) => `${{k}}=${{v}}`).join(",") + ")";
    obj.sub_question_routes = mapping;
  }} else {{
    obj.selected_route = null;
  }}
  return obj;
}}

function renderDecision() {{
  const mode = document.querySelector('input[name="pickMode"]:checked').value;
  document.getElementById('whole-box').style.display = mode === 'whole' ? 'block' : 'none';
  document.getElementById('hybrid-box').style.display = mode === 'hybrid' ? 'block' : 'none';
  const d = buildDecisionObject();
  let lines = ["[S4a_ROUTE_DECISION]"];
  if (d.status === "revise_requested") {{
    lines.push("决定：要求补充/重新发散 S4a 候选路线");
  }} else if (d.selection_mode === "whole") {{
    lines.push(`决定：确认采纳整套路线 ${{d.selected_route}}（${{d.selected_route_name}}）`);
  }} else {{
    lines.push(`决定：确认采纳混搭路线 ${{d.selected_route}}`);
  }}
  lines.push(`S4b 衔接策略：${{d.p1_policy === "auto_after_p1_gate" ? "S4b 通过 p1 机械门禁后直接进入 S5 求解" : "保留 S4b 轻量 P1 公式复核后再进入 S5"}}`);
  if (d.notes) lines.push(`审阅意见：${{d.notes}}`);
  lines.push("请据此更新 work/run_manifest.yaml（S4a_route_selection）并进入 S4b 形式化。");
  document.getElementById('decisionPreview').textContent = lines.join("\\n");
}}

function copyDecision() {{
  const txt = document.getElementById('decisionPreview').textContent;
  const toast = document.getElementById('toastMsg');
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(txt).then(() => {{
      toast.textContent = "已复制到剪贴板，直接粘贴回复 Agent 即可！";
      setTimeout(() => toast.textContent = "", 3500);
    }}).catch(() => fallbackCopy(txt));
  }} else {{
    fallbackCopy(txt);
  }}
}}

function fallbackCopy(txt) {{
  const ta = document.createElement('textarea');
  ta.value = txt;
  document.body.appendChild(ta);
  ta.select();
  document.execCommand('copy');
  document.body.removeChild(ta);
  const toast = document.getElementById('toastMsg');
  toast.textContent = "已复制到剪贴板！";
  setTimeout(() => toast.textContent = "", 3500);
}}

function downloadDecisionJson() {{
  const blob = new Blob([JSON.stringify(buildDecisionObject(), null, 2)], {{ type: "application/json" }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = "route_decision.json";
  a.click();
  URL.revokeObjectURL(url);
}}

initWorkbench();
</script>
</body>
</html>
"""


def _sample_valid_routes() -> dict[str, Any]:
    return {
        "meta": {
            "problem_title": "MCM Problem E (Sample): Urban Light Pollution Intervention Strategy",
            "competition": "MCM/ICM",
            "mode": "o_award",
            "problem_openness": "open",
            "time_budget_hours": 72,
            "core_contradiction": "夜间照明同时提供治安/商业收益与生态光污染代价，最优干预并非一刀切降亮度，而是按空间—光谱—时段错配精准削减无效溢光。",
            "data_summary": "无官方附件；已接入 VIIRS 夜间灯光遥感公开均值 + 城市土地利用分区代理参数 + 生态节律敏感光谱文献阈值。",
            "sub_questions": [
                {"id": "Q1", "title": "光污染风险测度指标", "expected_deliverable": "可跨四类区域比较的连续风险指数 + 空间热力示意", "problem_tag": "评价分类"},
                {"id": "Q2", "title": "三项干预政策设计", "expected_deliverable": "具体可落地的政策组合与量化减排/成本权衡", "problem_tag": "优化-多目标"},
                {"id": "Q3", "title": "多场景落地与政策备忘录", "expected_deliverable": "面向市政规划署的非技术执行流程图与阈值速查表", "problem_tag": "机理/决策"},
            ],
        },
        "award_benchmarks": [
            {
                "year_problem": "2023 ICM Problem E (Light Pollution)",
                "award_level": "O-Award / COMAP Commentary",
                "evidence_type": "paradigm_synthesis",
                "source_url": "",
                "winning_hook": "跳出纯 AHP/熵权静态打分，把天空辉光传播（Rayleigh/Mie 衰减）与生态节律光谱加权耦合进可证伪的物理—社会指标。",
                "judge_pitfalls": "评委明确指出大量 M/H 论文只做 10+ 指标 AHP 堆砌、政策停留在口号层且缺乏成本—治安副作用权衡。",
                "transfer_to_current": "借鉴“物理传播内核 + 多目标成本约束 + 分区差异化触发阈值”，避免纯主观打分模板。",
            }
        ],
        "literature_synthesis": [
            {
                "cite_key": "falchi2016",
                "core_method": "人工夜空亮度全球遥感辐射传输图谱",
                "used_in_routes": ["R2", "R3", "R4"],
                "adaptation": "提取距光源距离衰减幂律与光谱权重作为空间风险核",
                "rejected_reason": "",
            },
            {
                "cite_key": "kyba2017",
                "core_method": "VIIRS 夜间灯光长期增长趋势统计",
                "used_in_routes": ["R1", "R2", "R3"],
                "adaptation": "提供四类典型城市/郊区/保护区基准亮度量级锚点",
                "rejected_reason": "",
            },
        ],
        "routes": [
            {
                "id": "R1",
                "name": "熵权—TOPSIS + 线性规划保底路线",
                "tier": "conservative",
                "tagline": "经典可解释统计评价搭配预算约束线性规划，零收敛风险。",
                "recommended": False,
                "paradigm_tags": ["entropy-TOPSIS", "linear-programming", "static-scoring"],
                "innovation_score": 2.0,
                "stability_score": 4.8,
                "estimated_hours": "6-8",
                "o_award_hook": "逻辑极其清晰、易复核，但与常规参赛队高度重合。",
                "collision_risk": "high",
                "data_dependency": "仅需四类区域宏观统计表（公开数据齐备）",
                "observable_proxy": "VIIRS 辐射亮度 + 人口密度 + 路灯能耗",
                "falsification_test": "与单指标亮度排序做 Spearman 秩相关对比，并用 ±20% 权重扰动检验排序稳定性。",
                "fallback_plan": "本身即为最简保底路线，若某指标缺失可直接退化为加权 z-score 排序。",
                "rationality_audit": {
                    "deliverable_fit": {"score": 4, "status": "PASS", "rationale": "完整覆盖三问指标与预算分配表，但空间异质性呈现较弱。"},
                    "data_identifiability": {"score": 5, "status": "PASS", "rationale": "全部输入可直接从公开年鉴与 VIIRS 均值获取。"},
                    "first_principles": {"score": 3, "status": "WARN", "rationale": "统计加权未显式体现光传播平方反比与光谱非线性效应。"},
                    "solver_stability": {"score": 5, "status": "PASS", "rationale": "LP 凸问题毫秒级求得全局精确解。"},
                    "falsifiability": {"score": 4, "status": "PASS", "rationale": "可做权重灵敏度与留一区域排序检验。"},
                    "differentiation": {"score": 2, "status": "RISK", "rationale": "美赛 E 题最高频撞车套路，较难突破 F/O 门槛。"},
                },
                "sub_question_plan": [
                    {"qid": "Q1", "baseline": "单变量辐射亮度排序", "main_model": "熵权—TOPSIS 综合光污染指数", "signature_upgrade": "无（保持极简）", "key_equations_html": "LPI_i = D_i^- / (D_i^+ + D_i^-)", "outputs": "四类区域得分表与雷达图"},
                    {"qid": "Q2", "baseline": "等比例削减亮度", "main_model": "预算约束线性规划（LP）", "signature_upgrade": "灵敏度影子价格排序", "key_equations_html": "min Σ c_k x_k  s.t. Σ ΔL_k x_k ≥ L_target", "outputs": "最优政策配比表"},
                    {"qid": "Q3", "baseline": "定性建议列表", "main_model": "分级阈值政策矩阵", "signature_upgrade": "市政预算分层清单", "key_equations_html": "", "outputs": "1 页政策备忘录"},
                ],
                "coupling_edges": [
                    {"from": "Q1", "to": "Q2", "label": "风险权重输入"},
                    {"from": "Q2", "to": "Q3", "label": "预算配额映射"},
                ],
                "literature_refs": ["kyba2017"],
                "judge_critiques": [
                    {"weakness": "评委易批评缺乏物理传播机理、纯统计套壳。", "defense": "在敏感性分析中明确披露线性假设局限，作为对照基线使用。"},
                    {"weakness": "未量化削减照明对夜间治安/商业的负外部性。", "defense": "在 LP 约束中加入最低安全照度下界 C_safe。"},
                ],
            },
            {
                "id": "R2",
                "name": "辐射衰减物理核 + ε-约束多目标平衡路线",
                "tier": "balanced",
                "tagline": "以物理散射衰减和光谱加权替代纯统计打分，用 ε-约束产出成本—生态—治安 Pareto 前沿。",
                "recommended": True,
                "paradigm_tags": ["radiative-decay-kernel", "epsilon-constraint-MO", "pareto-knee"],
                "innovation_score": 3.8,
                "stability_score": 4.3,
                "estimated_hours": "10-14",
                "o_award_hook": "机理直观、因果闭环强：Q1 物理风险核直接驱动 Q2 干预仿真，产出可核验的 Pareto 膝点与市政阈值速查表。",
                "collision_risk": "low",
                "data_dependency": "VIIRS 亮度均值 + 经典大气散射衰减系数 + 路灯改造成本区间（文献可查）",
                "observable_proxy": "VIIRS 空间梯度 + 蓝光比例（CCT 色温代理）",
                "falsification_test": "将物理核退化为无距离衰减/无光谱加权基线，对比跨四类典型区域（保护区→市中心）区分度与实测夜空星等一致率。",
                "fallback_plan": "若 2D 网格积分耗时过高，降阶为 4 典型环带解析积分，保持 ε-约束凸结构不变。",
                "rationality_audit": {
                    "deliverable_fit": {"score": 5, "status": "PASS", "rationale": "天然输出空间风险图、Pareto 政策前沿与可操作市政阈值表。"},
                    "data_identifiability": {"score": 4, "status": "PASS", "rationale": "衰减指数与色温权重有明确文献区间，且可做 ±20% 扫参。"},
                    "first_principles": {"score": 5, "status": "PASS", "rationale": "满足辐射能量守恒与空间衰减单调性，无代数抵消。"},
                    "solver_stability": {"score": 4, "status": "PASS", "rationale": "ε-约束将多目标拆成确定性子问题，求解可复现。"},
                    "falsifiability": {"score": 5, "status": "PASS", "rationale": "可对标 Falchi 全球夜空星等分层做外部一致性检验。"},
                    "differentiation": {"score": 4, "status": "PASS", "rationale": "兼具物理穿透力与政策实操感，贴近往届 O 奖审美。"},
                },
                "sub_question_plan": [
                    {"qid": "Q1", "baseline": "区域均值亮度", "main_model": "空间辐射衰减 × 生态光谱加权风险场", "signature_upgrade": "溢出跨界污染矩阵（城→郊）", "key_equations_html": "R(x) = Σ_j w(λ_j) I_j (1 + d_j/d_0)^{-α}", "outputs": "四类区域风险场剖面图 + 贡献分解"},
                    {"qid": "Q2", "baseline": "单目标最小成本改造", "main_model": "ε-约束三目标政策优化（生态/成本/治安）", "signature_upgrade": "归一化 Pareto 膝点 + 政策协同效应", "key_equations_html": "min Z_cost  s.t. Z_eco ≤ ε_1, Z_safety ≥ ε_2", "outputs": "3D/2D Pareto 前沿与推荐方案表"},
                    {"qid": "Q3", "baseline": "统一政策模板", "main_model": "按亮度—生态敏感度分区的触发阈值决策树", "signature_upgrade": "独立无公式市政操作速查表", "key_equations_html": "", "outputs": "市政规划署决策流程图"},
                ],
                "coupling_edges": [
                    {"from": "Q1", "to": "Q2", "label": "物理风险核直连目标函数"},
                    {"from": "Q2", "to": "Q3", "label": "Pareto 膝点提炼分区阈值"},
                    {"from": "Q3", "to": "Q1", "label": "干预后风险场闭环复算"},
                ],
                "literature_refs": ["falchi2016", "kyba2017"],
                "judge_critiques": [
                    {"weakness": "大气衰减指数 α 随湿度/气溶胶变化，单点取值易遭质疑。", "defense": "在 S6 对 α ∈ [1.8, 2.8] 做全范围 Tornado 与相变边界扫描。"},
                    {"weakness": "治安效用函数缺乏直接犯罪率微观数据。", "defense": "采用文献标定的边际照度饱和曲线（超过阈值收益递减），并在假设表标为工程估计接受压力测试。"},
                ],
            },
            {
                "id": "R3",
                "name": "演化博弈—ABM 时空动态干预路线（创新破局）",
                "tier": "innovative",
                "tagline": "把居民/商户/政府三方合规行为与夜间生态节律阈值相变耦合，揭示政策反弹与临界采纳率。",
                "recommended": False,
                "paradigm_tags": ["evolutionary-game", "agent-based-simulation", "threshold-phase-transition"],
                "innovation_score": 4.8,
                "stability_score": 2.9,
                "estimated_hours": "18-24",
                "o_award_hook": "极强原创故事张力：发现“低补贴政策触发商户不合规反弹，唯有跨过临界采纳阈值 p* 才产生自维持减光”。",
                "collision_risk": "low",
                "data_dependency": "需合理设定三方博弈支付矩阵与合规成本代理（易受主观先验质疑）",
                "observable_proxy": "商用电价补贴比 + 市政执法抽查率 + 社区投诉率代理行为倾向",
                "falsification_test": "对比静态满合规假设与 ABM 动态合规轨迹，用 CRN 蒙特卡洛 20 种子分离噪声地板，检验临界补贴阈值 p* 的单调稳健性。",
                "fallback_plan": "若 ABM 标定耗时超 8 小时或相图发散，立即降阶为连续复制子动力学 ODE（保留临界阈值 p* 核心洞见）。",
                "rationality_audit": {
                    "deliverable_fit": {"score": 4, "status": "PASS", "rationale": "能回答长期政策演化与反弹风险，但需额外收束静态指标部分。"},
                    "data_identifiability": {"score": 2, "status": "RISK", "rationale": "博弈支付参数无法直接由题面观测，强依赖代理标定与全量压力测试。"},
                    "first_principles": {"score": 4, "status": "PASS", "rationale": "演化稳定策略（ESS）与相变阈值数理严谨。"},
                    "solver_stability": {"score": 3, "status": "WARN", "rationale": "ABM 随机仿真耗时较高，需固定种子与 CRN 控制方差。"},
                    "falsifiability": {"score": 4, "status": "PASS", "rationale": "可通过复制子 ODE 解析平衡点交叉验证 ABM 仿真相图。"},
                    "differentiation": {"score": 5, "status": "PASS", "rationale": "极低撞车率，属于典型 O 奖高辨识度机制建模。"},
                },
                "sub_question_plan": [
                    {"qid": "Q1", "baseline": "静态亮度指数", "main_model": "辐射衰减 + 生态临界阈值非线性风险指数", "signature_upgrade": "生物节律 S 型相变响应曲线", "key_equations_html": "Φ(I) = 1 / (1 + exp(-k(I - I_c)))", "outputs": "非线性阈值相变曲线与风险图"},
                    {"qid": "Q2", "baseline": "假设 100% 强制合规优化", "main_model": "政府—商户—居民三方演化博弈 + ABM 仿真", "signature_upgrade": "自维持减光临界补贴阈值 p*", "key_equations_html": "dp/dt = p(1 - p)(U_comply - U_defect)", "outputs": "演化相图 + 补贴—合规相变热图"},
                    {"qid": "Q3", "baseline": "单次静态政策颁布", "main_model": "分阶段动态激励路线图（启动补贴→退坡监管）", "signature_upgrade": "防政策反弹的触发—退出实操手册", "key_equations_html": "", "outputs": "动态治理路线图与市政速查卡"},
                ],
                "coupling_edges": [
                    {"from": "Q1", "to": "Q2", "label": "生态阈值 Ic 界定政策目标"},
                    {"from": "Q2", "to": "Q3", "label": "ESS 临界点指导分期退坡"},
                ],
                "literature_refs": ["falchi2016", "kyba2017"],
                "judge_critiques": [
                    {"weakness": "支付矩阵参数缺乏真实问卷/微观实验标定，易被质疑“编参数”。", "defense": "将支付比无量纲化为 2 个可观测经济比值（补贴覆盖率、罚金/改造成本比），并做完整 2D 相图扫参。"},
                    {"weakness": "ABM 仿真结果是否依赖网格尺寸与随机种子？", "defense": "与连续复制子 ODE 解析平衡点对账，并报告 20 种子均值±噪声地板。"},
                ],
            },
        ],
        "agent_recommendation": {
            "default_route_id": "R2",
            "summary": "推荐以 R2（物理衰减核 + ε-约束多目标）为主干保证 100% 稳健落地；若希望进一步拉高 O 奖区分度，建议在下方选择「按小问混搭」：Q1–Q2 采用 R2，Q3 叠加 R3 的「复制子动力学临界补贴退坡阈值」（降阶 ODE 版，耗时仅 +2h）。",
            "open_questions": [
                "你的目标更偏向“稳 F 冲 O（选 R2）”还是“强区分冲 O（R2+R3 混搭）”？",
                "Q2 的治安约束是作为硬下界（不低于基准照度）还是作为第三个优化目标入前沿？",
            ],
        },
    }


def self_test() -> int:
    cases: list[tuple[str, bool, str]] = []
    with tempfile.TemporaryDirectory(prefix="mm_overview_test_") as td:
        tmp = Path(td)
        refs = tmp / "references.csv"
        refs.write_text(
            "cite_key,title,authors,year,doi\n"
            "falchi2016,The new world atlas of artificial night sky brightness,Falchi et al.,2016,10.1126/sciadv.1600377\n"
            "kyba2017,Artificially lit surface of Earth at night increasing,Kyba et al.,2017,10.1126/sciadv.1701528\n",
            encoding="utf-8",
        )
        ref_keys = load_reference_keys(refs)

        # 1. 合规 3 路线美赛开放题应 PASS 并产出交互式 HTML
        ok_data = _sample_valid_routes()
        fails, warns = validate_routes(ok_data, ref_keys=ref_keys)
        html_out = render_html(ok_data, warns)
        html_path = tmp / "model_overview.html"
        html_path.write_text(html_out, encoding="utf-8")
        cases.append((
            "合规 3 路线开放题应 0 FAIL 并产出完整交互式 HTML",
            len(fails) == 0 and "S4a_ROUTE_DECISION" in html_out and "quad-svg" in html_out and html_path.stat().st_size > 12000,
            f"fails={fails}",
        ))

        # 2. 伪发散（创新性扎堆 + 范式雷同）应 FAIL
        fake = json.loads(json.dumps(ok_data))
        for r in fake["routes"]:
            r["innovation_score"] = 3.2
            r["stability_score"] = 3.8
            r["paradigm_tags"] = ["entropy-TOPSIS", "linear-programming"]
        fails2, _ = validate_routes(fake, ref_keys=ref_keys)
        cases.append((
            "伪发散（坐标扎堆 + 范式雷同）应被硬门禁拦截",
            any("发散度不足" in x for x in fails2) and any("高度雷同" in x for x in fails2),
            f"fails={fails2}",
        ))

        # 3. 高创新路线缺少 observable_proxy 与 judge_critiques 应 FAIL
        no_proxy = json.loads(json.dumps(ok_data))
        no_proxy["routes"][2]["observable_proxy"] = ""
        no_proxy["routes"][2]["judge_critiques"] = []
        fails3, _ = validate_routes(no_proxy, ref_keys=ref_keys)
        cases.append((
            "高创新路线缺 observable_proxy 与评委挑刺防御应拦截",
            any("observable_proxy" in x for x in fails3) and any("judge_critiques" in x for x in fails3),
            f"fails={fails3}",
        ))

        # 4. 幻觉 cite_key 应拦截
        bad_cite = json.loads(json.dumps(ok_data))
        bad_cite["routes"][1]["literature_refs"].append("fake_paper_2099")
        fails4, _ = validate_routes(bad_cite, ref_keys=ref_keys)
        cases.append((
            "引用 references.csv 不存在的 cite_key 应拦截",
            any("fake_paper_2099" in x for x in fails4),
            f"fails={fails4}",
        ))

        # 5. verified_paper 缺少核验来源链接应拦截
        bad_award = json.loads(json.dumps(ok_data))
        bad_award["award_benchmarks"][0]["evidence_type"] = "verified_paper"
        bad_award["award_benchmarks"][0]["source_url"] = ""
        fails5, _ = validate_routes(bad_award, ref_keys=ref_keys)
        cases.append((
            "往届获奖论文声明 verified_paper 但缺出处链接应拦截",
            any("source_url" in x for x in fails5),
            f"fails={fails5}",
        ))

        # 6. 封闭题允许 2 条聚焦路线 PASS
        closed = json.loads(json.dumps(ok_data))
        closed["meta"]["problem_openness"] = "closed"
        closed["routes"] = closed["routes"][:2]
        fails6, _ = validate_routes(closed, ref_keys=ref_keys)
        cases.append((
            "封闭题（closed）允许 2 条聚焦路线放行",
            len(fails6) == 0,
            f"fails={fails6}",
        ))

    bad = 0
    for name, ok, detail in cases:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if not ok else ""))
        if not ok:
            bad += 1
    print(f"build_model_overview self-test: {len(cases) - bad}/{len(cases)} 通过")
    return 1 if bad else 0


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()
    ap = argparse.ArgumentParser(description="S4a 模型设计方案总览校验与 HTML 生成器")
    ap.add_argument("--input", default="work/model_routes.json", help="输入方案 JSON 路径")
    ap.add_argument("--out", default="work/model_overview.html", help="输出 HTML 总览路径")
    ap.add_argument("--refs", default="", help="可选：work/references.csv 路径（用于核验 cite_key）")
    ap.add_argument("--min-routes", type=int, default=None, help="覆盖最少路线数要求")
    ap.add_argument("--emit-sample", default="", help="可选：向指定路径写入合法 JSON 样例模板后退出")
    args = ap.parse_args()

    if args.emit_sample:
        sp = Path(args.emit_sample)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(_sample_valid_routes(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已写入样例模板：{sp}")
        return 0

    inp = Path(args.input)
    if not inp.is_file():
        print(f"[FAIL] 找不到输入文件：{inp}")
        return 1
    try:
        data = json.loads(inp.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] JSON 解析失败：{exc}")
        return 1

    refs_path = Path(args.refs) if args.refs else (inp.parent / "references.csv")
    ref_keys = load_reference_keys(refs_path if refs_path.is_file() else None)
    fails, warns = validate_routes(data, ref_keys=ref_keys, min_routes_override=args.min_routes)

    for w in warns:
        print(f"[WARN] {w}")
    for f in fails:
        print(f"[FAIL] {f}")

    if fails:
        print(f"\nS4a 门禁未通过：{len(fails)} FAIL / {len(warns)} WARN（未写出 HTML）")
        return 1

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_html(data, warns), encoding="utf-8")
    print(f"[OK] S4a 门禁通过（0 FAIL / {len(warns)} WARN），已生成交互式总览：{out_path}")
    print("     下一步：进入 WAITING_HUMAN 停顿，请用户打开浏览器审阅并选定路线后再进入 S4b。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
