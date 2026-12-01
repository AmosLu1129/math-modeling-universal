#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S7a 论文大纲确定性门禁检查器（先大纲、后画图；纯 Python 标准库）。

职责：
1. 校验 work/paper_outline.json 的结构完整性、唯一核心矛盾、章节页数预算（不超竞赛上限）；
2. 对账 work/brief.md 的全部小问是否被大纲章节完整覆盖；
3. 对账 work/results.json 中的关键数值路径是否真实存在（防空心大纲与幻觉引用）；
4. 强制校验大纲已预埋至少 1–2 个概念/流程/机理/结构图（schematic）槽位与足量数据图（data_chart）槽位；
5. 当存在 work/outline_review.md 或传入 --require-redteam 时，校验独立只读红队子代理审查结论已 PASS。

用法：
    python check_outline.py --outline work/paper_outline.json --brief work/brief.md --results work/results.json
    python check_outline.py --outline work/paper_outline.json --redteam work/outline_review.md --require-redteam
    python check_outline.py --emit-sample work/paper_outline.json
    python check_outline.py --self-test
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER)\b|待补充|待填|待定|占位符", re.I)
BRIEF_Q_RE = re.compile(
    r"^#{2,4}\s+(?:(?:问题|小问)\s*([0-9一二三四五六七八九十]+)|(?:Question|Problem)\s*([0-9]+)|\bQ([1-9]))",
    re.I | re.M,
)
CN_NUM = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}


def _nonempty(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _has_placeholder(v: Any) -> bool:
    return isinstance(v, str) and bool(PLACEHOLDER_RE.search(v))


def resolve_dot_path(obj: Any, path: str) -> bool:
    """检查形如 'Q1.optimal_cost' 或 'validation.sensitivity' 的路径是否在 results.json 中存在。"""
    cur = obj
    for part in [p.strip() for p in path.split(".") if p.strip()]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False
    return True


def extract_brief_subquestions(brief_text: str) -> list[str]:
    qids: list[str] = []
    for g1, g2, g3 in BRIEF_Q_RE.findall(brief_text):
        raw = (g1 or g2 or g3 or "").strip()
        num = CN_NUM.get(raw, raw)
        if num:
            q = f"Q{num}"
            if q not in qids:
                qids.append(q)
    return qids


def validate_outline(
    data: dict[str, Any],
    brief_text: str = "",
    results_obj: dict[str, Any] | None = None,
    redteam_text: str = "",
    require_redteam: bool = False,
    empirical_obj: dict[str, Any] | None = None,
    manifest_text: str = "",
) -> tuple[list[str], list[str], dict[str, Any]]:
    fails: list[str] = []
    warns: list[str] = []

    if not isinstance(data, dict):
        return ["大纲根节点必须是 JSON 对象"], [], {}

    meta = data.get("meta")
    if not isinstance(meta, dict):
        fails.append("缺少 meta 对象")
        meta = {}

    for k, label in (
        ("paper_title", "论文拟题"),
        ("competition", "竞赛类型"),
        ("core_contradiction", "唯一核心矛盾"),
    ):
        v = meta.get(k)
        if not _nonempty(v):
            fails.append(f"meta.{k}（{label}）缺失或为空")
        elif _has_placeholder(v):
            fails.append(f"meta.{k} 含未完成占位符：{v}")

    page_limit = meta.get("page_limit")
    if not isinstance(page_limit, (int, float)) or page_limit <= 0:
        comp = str(meta.get("competition") or "").upper()
        page_limit = 25 if ("MCM" in comp or "ICM" in comp) else 20
        warns.append(f"meta.page_limit 未填写，按竞赛默认值 {page_limit} 页核验")

    mode = str(meta.get("mode") or "competition").strip().lower()
    sections = data.get("sections")
    if not isinstance(sections, list) or len(sections) < 4:
        fails.append("sections 至少应包含 4 个主体章节（如问题分析、模型建立、求解验证、优缺点与结论）")
        return fails, warns, {}

    total_pages = 0.0
    covered_qs: set[str] = set()
    seen_sec_ids: set[str] = set()
    all_fig_slots: list[dict[str, Any]] = []
    seen_slot_ids: set[str] = set()

    for idx, sec in enumerate(sections, 1):
        if not isinstance(sec, dict):
            fails.append(f"sections[{idx}] 必须是对象")
            continue
        sid = str(sec.get("id") or f"S{idx}").strip()
        if sid in seen_sec_ids:
            fails.append(f"章节 id 重复：{sid}")
        seen_sec_ids.add(sid)

        for k in ("title", "core_claim"):
            if not _nonempty(sec.get(k)) or _has_placeholder(sec.get(k)):
                fails.append(f"章节 {sid} 缺少 {k} 或含占位符")

        pb = sec.get("page_budget")
        if not isinstance(pb, (int, float)) or pb <= 0:
            fails.append(f"章节 {sid} 的 page_budget 必须为正数")
        else:
            total_pages += float(pb)

        for q in sec.get("sub_questions") or []:
            qs = str(q).strip().upper()
            if qs:
                covered_qs.add(qs)

        # 对账 results.json 键路径
        if results_obj is not None:
            for rk in sec.get("result_keys") or []:
                rks = str(rk).strip()
                if rks and not resolve_dot_path(results_obj, rks):
                    fails.append(f"章节 {sid} 引用的 results.json 键不存在：'{rks}'")

        # 收集本节预埋图槽位
        for slot in sec.get("figure_slots") or []:
            if not isinstance(slot, dict):
                continue
            slot_copy = dict(slot)
            slot_copy.setdefault("section_id", sid)
            all_fig_slots.append(slot_copy)

    # 也允许顶层 figure_slots 列表
    for slot in data.get("figure_slots") or []:
        if isinstance(slot, dict):
            all_fig_slots.append(dict(slot))

    # 页数预算检查
    if total_pages > float(page_limit) + 1e-6:
        fails.append(f"各章页数预算总和 {total_pages:.1f} 页超过竞赛上限 {page_limit} 页，须先删减冗余模块")
    elif total_pages < float(page_limit) * 0.45:
        warns.append(f"各章页数预算总和仅 {total_pages:.1f} 页（上限 {page_limit} 页），请确认论述深度是否充分")

    # 小问覆盖对账
    brief_qs = extract_brief_subquestions(brief_text) if brief_text.strip() else []
    if brief_qs:
        missing_qs = [q for q in brief_qs if q not in covered_qs]
        if missing_qs:
            fails.append(f"大纲未覆盖 brief.md 中的小问：{missing_qs}")

    # 图槽位配额与合法性核查
    n_schematic = 0
    n_data = 0
    for idx, slot in enumerate(all_fig_slots, 1):
        fl_id = str(slot.get("slot_id") or "").strip()
        if not fl_id:
            fails.append(f"第 {idx} 个图槽位缺少 slot_id（如 FIG-01）")
        elif fl_id in seen_slot_ids:
            fails.append(f"图槽位 slot_id 重复：{fl_id}")
        else:
            seen_slot_ids.add(fl_id)

        sec_ref = str(slot.get("section_id") or "").strip()
        if sec_ref and sec_ref not in seen_sec_ids:
            fails.append(f"图槽位 {fl_id or idx} 指向不存在的章节 section_id='{sec_ref}'")

        kind = str(slot.get("kind") or "").strip().lower()
        if kind == "schematic":
            n_schematic += 1
        elif kind == "data_chart":
            n_data += 1
        else:
            fails.append(f"图槽位 {fl_id or idx} 的 kind='{kind}' 非法（仅允许 schematic 或 data_chart）")

        if not _nonempty(slot.get("purpose_claim")) or _has_placeholder(slot.get("purpose_claim")):
            fails.append(f"图槽位 {fl_id or idx} 缺少一句话论证目标 purpose_claim 或含占位符")

    if n_schematic < 1:
        fails.append("大纲图槽位缺少概念/流程/机理/结构图（kind='schematic'），至少需预埋 1–2 张以呈现建模思路或题目背景")
    min_data = 3 if mode == "o_award" else 2
    if n_data < min_data:
        fails.append(f"大纲数据图槽位不足：当前 {n_data} 张，要求至少 {min_data} 张（mode={mode}）")

    # S6b 审批硬刹车：若 run_manifest.yaml 中 S6b_empirical_cases_approval 仍为 pending，禁止跳过人工筛选进大纲
    if manifest_text and re.search(r"id:\s*S6b_empirical_cases_approval\b[\s\S]{0,220}?status:\s*pending\b", manifest_text):
        fails.append("run_manifest.yaml 中 S6b_empirical_cases_approval 仍为 pending（WAITING_HUMAN），须先经用户审阅 work/empirical_cases.html 后再定稿大纲")

    # S6b 现实相似案例落位对账：仅对账已审定采纳的 empirical_benchmarks.json（若用户 WAIVE/全剔除则放行，绝不死锁）
    if isinstance(empirical_obj, dict):
        e_status = str(empirical_obj.get("status") or "").strip().lower()
        e_app = str((empirical_obj.get("meta") or {}).get("applicability") or "required").strip().lower()
        if isinstance(empirical_obj.get("approved_cases"), dict):
            e_cases = [str(k).strip() for k in empirical_obj["approved_cases"].keys() if str(k).strip()]
        else:
            e_cases = [
                str(c.get("case_id") or "").strip()
                for c in (empirical_obj.get("cases") or [])
                if isinstance(c, dict) and _nonempty(c.get("case_id"))
            ]
        if e_status != "waived" and e_app != "not_applicable" and e_cases:
            outline_blob = json.dumps(data, ensure_ascii=False)
            referenced = [cid for cid in e_cases if cid in outline_blob]
            if not referenced:
                fails.append(
                    f"已审定采纳的 S6b 现实案例 {e_cases} 未排入论文大纲任何章节（请在对应 section 添加 empirical_cases 或引用 case_id）"
                )
            elif redteam_text.strip() and not re.search(r"现实案例|实证对照|樱桃采摘|empirical|cherry", redteam_text, re.I):
                warns.append("大纲已引入现实案例，建议红队报告补充第 6 维「现实案例相关性与非樱桃采摘」审查结论")

    # 独立红队审查门禁
    if require_redteam and not redteam_text.strip():
        fails.append("已开启 --require-redteam 但缺少独立红队大纲审查报告 work/outline_review.md")
    elif redteam_text.strip():
        verdict_m = re.search(r"(?:最终结论|结论|审查结论|Verdict|Final\s+Verdict)\s*\*{0,2}\s*[:：]\s*\*{0,2}\s*(PASS|REVISE|FAIL)\b", redteam_text, re.I)
        if not verdict_m:
            fails.append("outline_review.md 未找到明确的最终结论行（如 `最终结论：PASS` 或 `Verdict: PASS`）")
        elif verdict_m.group(1).upper() != "PASS":
            fails.append(f"独立红队大纲审查结论为 {verdict_m.group(1).upper()}（非 PASS），须先修订大纲再进入 S7b 图表规划")
        dims_hit = sum(
            1
            for pat in (
                r"核心矛盾|主线|spine|coherence",
                r"逻辑|断层|因果|transition|flow",
                r"奥卡姆|冗余|删减|occam|bloat",
                r"交付形态|答案形态|deliverable|verb",
                r"图槽位|图表|视觉证明|figure\s+slot|visual",
            )
            if re.search(pat, redteam_text, re.I)
        )
        if dims_hit < 4:
            warns.append(f"outline_review.md 仅覆盖 {dims_hit}/5 项红队审查维度，建议补齐主线/逻辑/奥卡姆/交付形态/图槽位全维审计")

    summary = {
        "sections": len(sections),
        "total_pages": round(total_pages, 1),
        "page_limit": page_limit,
        "schematic_slots": n_schematic,
        "data_chart_slots": n_data,
        "covered_subquestions": sorted(covered_qs),
    }
    return fails, warns, summary


def _sample_outline() -> dict[str, Any]:
    return {
        "meta": {
            "paper_title": "Balancing Nighttime Utility and Ecological Integrity: Radiative-Decay Multi-Objective Light Pollution Control",
            "competition": "MCM/ICM",
            "mode": "o_award",
            "page_limit": 24,
            "core_contradiction": "夜间照明同时带来安全收益与生态光污染代价，最优策略不是一刀切降亮度，而是沿空间衰减与光谱敏感轴精准削减无效溢光。",
        },
        "sections": [
            {
                "id": "SEC-1",
                "title": "Introduction & Problem Analysis",
                "sub_questions": ["Q1"],
                "core_claim": "界定光污染空间溢出与光谱非线性的核心矛盾，给出全篇数据流与因果闭环框架。",
                "page_budget": 3.0,
                "result_keys": [],
                "figure_slots": [
                    {
                        "slot_id": "FIG-01",
                        "kind": "schematic",
                        "purpose_claim": "以全局方法论流程图一图讲透从 VIIRS 空间数据到物理核、多目标前沿与市政决策表的端到端闭环。",
                        "expected_chart_type": "methodology-architecture-flowchart",
                    }
                ],
                "table_slots": ["TAB-01"],
            },
            {
                "id": "SEC-2",
                "title": "Model I: Radiative-Decay Spectral Risk Field (Q1)",
                "sub_questions": ["Q1"],
                "core_claim": "构建距离衰减与生态光谱加权风险场，并验证其对四类典型区域的跨尺度区分力。",
                "page_budget": 5.0,
                "result_keys": ["Q1.risk_index_urban", "Q1.risk_index_protected"],
                "figure_slots": [
                    {
                        "slot_id": "FIG-02",
                        "kind": "schematic",
                        "purpose_claim": "以物理机理剖面图直观展示城市溢光经大气散射跨界侵入保护区及蓝光节律抑制机制。",
                        "expected_chart_type": "physical-mechanism-diagram",
                    },
                    {
                        "slot_id": "FIG-03",
                        "kind": "data_chart",
                        "purpose_claim": "揭示四类区域光污染风险的多峰后验分布差异及城市—郊区过渡带的陡峭跃变拐点。",
                        "expected_chart_type": "morandi-ridgeline",
                    },
                ],
                "table_slots": ["TAB-02"],
            },
            {
                "id": "SEC-3",
                "title": "Model II: Epsilon-Constraint Multi-Objective Intervention (Q2)",
                "sub_questions": ["Q2"],
                "core_claim": "求解生态—成本—治安三目标 Pareto 前沿，定位边际减光收益急剧衰减的膝点策略。",
                "page_budget": 6.0,
                "result_keys": ["Q2.pareto_knee_cost", "Q2.eco_reduction_pct"],
                "figure_slots": [
                    {
                        "slot_id": "FIG-04",
                        "kind": "data_chart",
                        "purpose_claim": "刻画成本与生态风险的二元响应曲面及底面 Pareto 等高投影，突出边际拐点膝点。",
                        "expected_chart_type": "morandi-3d-surface-proj",
                    },
                    {
                        "slot_id": "FIG-05",
                        "kind": "data_chart",
                        "purpose_claim": "展示三种干预政策从改造预算流向各区域减光收益的定量分配结构。",
                        "expected_chart_type": "morandi-sankey-flow",
                    },
                ],
                "table_slots": ["TAB-03"],
            },
            {
                "id": "SEC-4",
                "title": "Validation, Sensitivity & Policy Deployment (Q3)",
                "sub_questions": ["Q3"],
                "core_claim": "通过同口径消融、CRN 灵敏度与前后对照证明物理核与膝点方案稳健，输出无公式市政速查表。",
                "page_budget": 6.5,
                "result_keys": ["validation.baseline_gain_pct", "validation.noise_floor_pct"],
                "figure_slots": [
                    {
                        "slot_id": "FIG-06",
                        "kind": "data_chart",
                        "purpose_claim": "对比干预前后四类典型区域的生态风险降幅，用哑铃增益直接证明精准控光谱优于一刀切降亮度。",
                        "expected_chart_type": "morandi-dumbbell",
                    },
                    {
                        "slot_id": "FIG-07",
                        "kind": "data_chart",
                        "purpose_claim": "揭示大气衰减指数与补贴率联合扰动下的策略稳健区间及蒙特卡洛噪声地板边界。",
                        "expected_chart_type": "paired-raincloud",
                    },
                ],
                "table_slots": ["TAB-04"],
                "empirical_cases": ["CASE-01", "CASE-02", "CASE-03"],
            },
        ],
    }


def self_test() -> int:
    cases: list[tuple[str, bool, str]] = []
    brief = "# Brief\n### 问题1\n- x\n### 问题2\n- y\n### 问题3\n- z\n"
    results = {
        "Q1": {"risk_index_urban": 0.84, "risk_index_protected": 0.19},
        "Q2": {"pareto_knee_cost": 1.42, "eco_reduction_pct": 41.5},
        "validation": {"baseline_gain_pct": 18.2, "noise_floor_pct": 1.4},
    }
    redteam_ok = (
        "# Outline Red-Team Review\n"
        "- 核心矛盾与主线一致性：PASS\n"
        "- 逻辑连贯性与因果衔接：PASS\n"
        "- 奥卡姆冗余检查：PASS\n"
        "- 答案形态与交付对齐：PASS\n"
        "- 图槽位论证必要性：PASS\n"
        "- **最终结论**：PASS\n"
    )
    ok_data = _sample_outline()

    # 1. 合规大纲 + 红队 PASS 放行
    f1, w1, _ = validate_outline(ok_data, brief_text=brief, results_obj=results, redteam_text=redteam_ok, require_redteam=True)
    cases.append(("合规大纲 + 真实 results 路径 + 红队 PASS 应 0 FAIL", len(f1) == 0 and len(w1) == 0, f"f={f1}, w={w1}"))

    # 2. 超页数上限应拦截
    over = json.loads(json.dumps(ok_data))
    over["sections"][0]["page_budget"] = 12.0
    f2, _, _ = validate_outline(over, brief_text=brief, results_obj=results)
    cases.append(("页数预算超过竞赛上限应拦截", any("超过竞赛上限" in x for x in f2), f"f={f2}"))

    # 3. 缺少 schematic 槽位应拦截
    no_sch = json.loads(json.dumps(ok_data))
    for s in no_sch["sections"]:
        s["figure_slots"] = [sl for sl in s["figure_slots"] if sl["kind"] != "schematic"]
    f3, _, _ = validate_outline(no_sch, brief_text=brief, results_obj=results)
    cases.append(("缺少流程/机理/结构图槽位(schematic)应拦截", any("schematic" in x for x in f3), f"f={f3}"))

    # 4. 引用不存在的 results.json 路径应拦截
    bad_rk = json.loads(json.dumps(ok_data))
    bad_rk["sections"][1]["result_keys"].append("Q1.hallucinated_metric")
    f4, _, _ = validate_outline(bad_rk, brief_text=brief, results_obj=results)
    cases.append(("大纲引用不存在的 results.json 键路径应拦截", any("hallucinated_metric" in x for x in f4), f"f={f4}"))

    # 5. 漏掉 brief 小问 Q3 应拦截
    miss_q = json.loads(json.dumps(ok_data))
    miss_q["sections"][3]["sub_questions"] = ["Q2"]
    f5, _, _ = validate_outline(miss_q, brief_text=brief, results_obj=results)
    cases.append(("漏覆盖 brief 小问 Q3 应拦截", any("Q3" in x for x in f5), f"f={f5}"))

    # 6. 红队结论为 REVISE 时应拦截
    f6, _, _ = validate_outline(ok_data, brief_text=brief, results_obj=results, redteam_text="最终结论：REVISE\n", require_redteam=True)
    cases.append(("红队审查结论为 REVISE 应阻断进入画图", any("REVISE" in x for x in f6), f"f={f6}"))

    # 7. 存在已审定 S6b empirical_benchmarks 时大纲遗漏应拦截、排入放行；WAIVE 时放行防死锁；pending 审批硬拦
    emp = {"status": "confirmed", "approved_cases": {"CASE-01": {}, "CASE-02": {}}}
    no_emp = json.loads(json.dumps(ok_data))
    no_emp["sections"][3]["empirical_cases"] = []
    f7a, _, _ = validate_outline(no_emp, brief_text=brief, results_obj=results, empirical_obj=emp)
    f7b, _, _ = validate_outline(ok_data, brief_text=brief, results_obj=results, empirical_obj=emp)
    f7c, _, _ = validate_outline(no_emp, brief_text=brief, results_obj=results, empirical_obj={"status": "waived", "approved_cases": {}})
    f7d, _, _ = validate_outline(ok_data, brief_text=brief, results_obj=results, manifest_text="approvals:\n  - id: S6b_empirical_cases_approval\n    status: pending\n")
    cases.append((
        "S6b 审定案例漏排拦截、排入放行、WAIVE 不死锁且 pending 审批硬拦",
        any("CASE-01" in x for x in f7a) and len(f7b) == 0 and len(f7c) == 0 and any("S6b_empirical_cases_approval" in x for x in f7d),
        f"f7a={f7a}, f7b={f7b}, f7c={f7c}, f7d={f7d}",
    ))

    bad = 0
    for name, ok, detail in cases:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if not ok else ""))
        if not ok:
            bad += 1
    print(f"check_outline self-test: {len(cases) - bad}/{len(cases)} 通过")
    return 1 if bad else 0


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()
    ap = argparse.ArgumentParser(description="S7a 论文大纲确定性门禁检查器")
    ap.add_argument("--outline", default="work/paper_outline.json", help="论文大纲 JSON 路径")
    ap.add_argument("--brief", default="", help="可选：work/brief.md 路径（核对小问全覆盖）")
    ap.add_argument("--results", default="", help="可选：work/results.json 路径（核对数值键真实存在）")
    ap.add_argument("--redteam", default="", help="可选：work/outline_review.md 路径")
    ap.add_argument("--empirical", default="", help="可选：work/empirical_cases.json 路径（核对 S6b 现实案例已排入大纲）")
    ap.add_argument("--require-redteam", action="store_true", help="强制要求独立红队审查报告且结论为 PASS")
    ap.add_argument("--emit-sample", default="", help="可选：向指定路径写出合法大纲样例 JSON 后退出")
    args = ap.parse_args()

    if args.emit_sample:
        sp = Path(args.emit_sample)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(_sample_outline(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已写入大纲样例模板：{sp}")
        return 0

    op = Path(args.outline)
    if not op.is_file():
        print(f"[FAIL] 找不到论文大纲文件：{op}")
        return 1
    try:
        data = json.loads(op.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 大纲 JSON 解析失败：{exc}")
        return 1

    work_dir = op.parent
    brief_p = Path(args.brief) if args.brief else (work_dir / "brief.md")
    res_p = Path(args.results) if args.results else (work_dir / "results.json")
    rt_p = Path(args.redteam) if args.redteam else (work_dir / "outline_review.md")
    emp_p = Path(args.empirical) if args.empirical else (work_dir / "empirical_benchmarks.json")
    mf_p = work_dir / "run_manifest.yaml"

    brief_txt = brief_p.read_text(encoding="utf-8", errors="ignore") if brief_p.is_file() else ""
    res_obj = json.loads(res_p.read_text(encoding="utf-8")) if res_p.is_file() else None
    rt_txt = rt_p.read_text(encoding="utf-8", errors="ignore") if rt_p.is_file() else ""
    emp_obj = json.loads(emp_p.read_text(encoding="utf-8")) if emp_p.is_file() else None
    mf_txt = mf_p.read_text(encoding="utf-8", errors="ignore") if mf_p.is_file() else ""

    fails, warns, summary = validate_outline(
        data,
        brief_text=brief_txt,
        results_obj=res_obj,
        redteam_text=rt_txt,
        require_redteam=args.require_redteam,
        empirical_obj=emp_obj,
        manifest_text=mf_txt,
    )
    for w in warns:
        print(f"[WARN] {w}")
    for f in fails:
        print(f"[FAIL] {f}")
    if fails:
        print(f"\nS7a 大纲门禁未通过：{len(fails)} FAIL / {len(warns)} WARN（禁止进入 S7b 图表规划）")
        return 1
    print(
        f"[OK] S7a 大纲门禁通过（0 FAIL / {len(warns)} WARN）："
        f"{summary['sections']} 章 / {summary['total_pages']}/{summary['page_limit']} 页 / "
        f"{summary['schematic_slots']} 示意图槽位 + {summary['data_chart_slots']} 数据图槽位"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
