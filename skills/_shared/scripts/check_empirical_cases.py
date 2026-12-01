#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S6b 现实相似案例外部实证对照门禁校验、交互式 HTML 审定页与 results.json 同步工具（纯 Python 标准库）。

职责：
1. 校验 work/empirical_cases.json：
   - 防时间穿越（publish_year <= contest_year）；
   - 防编造来源（合法 source_type + 真实 URL/DOI + cite_key，可选 --verify-urls 活体 HTTP 核验）；
   - 单源溯源（model_result_key 必须在 work/results.json 中真实存在）；
   - 防樱桃采摘（强制填写口径换算 unit_alignment_note、偏差归因 deviation_explanation 与局限 caveats，
     o_award 档多案例须含边界/偏差对照例 L1_boundary_counterexample 或显性假设归因）；
   - 宁缺毋滥支持（applicability == 'not_applicable' 且写明理由时合法放行）。
2. 生成可读 Markdown 摘要（work/empirical_cases.md）与零外部依赖交互式审核页（work/empirical_cases.html），
   供用户在 S6b 硬停顿（WAITING_HUMAN）期间逐条筛选采纳/剔除，一键复制 [S6b_EMPIRICAL_CASES_DECISION]。
3. 用户批准后，通过 --sync-results work/results.json --approved-ids CASE-01,CASE-02
   将通过审定的现实案例关键数值写入 results.json["empirical_benchmarks"]，打通 S8 单源宏与 S10 反向数字审计。

用法：
    python check_empirical_cases.py --input work/empirical_cases.json --out-html work/empirical_cases.html --out-md work/empirical_cases.md
    python check_empirical_cases.py --input work/empirical_cases.json --verify-urls
    python check_empirical_cases.py --input work/empirical_cases.json --sync-results work/results.json --approved-ids CASE-01,CASE-02
    python check_empirical_cases.py --emit-sample work/empirical_cases.json
    python check_empirical_cases.py --self-test
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER)\b|待补充|待填|待定|占位符", re.I)
URL_RE = re.compile(r"^(?:https?://\S+|doi:\s*10\.\d{4,9}/\S+)$", re.I)

VALID_APPLICABILITY = ("required", "optional", "fermi_only", "not_applicable")
VALID_SOURCE_TYPES = {
    "official_stat": "政府/国际组织官方统计",
    "peer_reviewed": "同行评审期刊论文",
    "institutional_report": "权威研究机构/市政白皮书",
    "news_verified": "权威媒体核验报道",
}
ALIGNMENT_META = {
    "L3_quantitative_calibration": {
        "label": "L3 · 定量数值对账",
        "color": "#1E4D45",
        "bg": "#E4EFEC",
        "desc": "同口径输入模型，数值区间与现实实测直接定量对比",
    },
    "L2_order_and_direction": {
        "label": "L2 · 量级与方向印证",
        "color": "#1F3B5C",
        "bg": "#E6EEF4",
        "desc": "验证数量级、弹性符号、拐点区间或策略优先级一致",
    },
    "L1_boundary_counterexample": {
        "label": "L1 · 偏差/边界对照例",
        "color": "#8F6E5D",
        "bg": "#F5ECE6",
        "desc": "部分偏离预测的真实案例，用于归因简化假设与界定适用边界（反樱桃采摘）",
    },
}


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _nonempty(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _has_placeholder(v: Any) -> bool:
    return isinstance(v, str) and bool(PLACEHOLDER_RE.search(v))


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


def _load_ref_keys(refs_path: Path | None) -> set[str] | None:
    if refs_path is None or not refs_path.is_file():
        return None
    keys: set[str] = set()
    with refs_path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        if not reader.fieldnames or "cite_key" not in reader.fieldnames:
            return None
        for row in reader:
            ck = (row.get("cite_key") or "").strip()
            if ck:
                keys.add(ck)
    return keys


def _probe_url(url: str, timeout: float = 8.0) -> tuple[bool, str]:
    target = url.strip()
    if target.lower().startswith("doi:"):
        doi = target.split(":", 1)[1].strip()
        target = f"https://api.crossref.org/works/{doi}"
    req = urllib.request.Request(
        target,
        method="HEAD",
        headers={"User-Agent": "MathModelingWorkflow/4.5 (EmpiricalCaseVerifier)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (resp.status < 400), f"HTTP {resp.status}"
    except urllib.error.HTTPError as he:
        if he.code in (403, 405):
            # 某些站点拒绝 HEAD 或防爬虫 403，改试 GET 轻量读取
            req_get = urllib.request.Request(target, headers={"User-Agent": "Mozilla/5.0"})
            try:
                with urllib.request.urlopen(req_get, timeout=timeout) as resp2:
                    return (resp2.status < 400), f"HTTP {resp2.status}"
            except Exception as e2:  # noqa: BLE001
                return False, str(e2)
        return False, f"HTTP {he.code}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def validate_empirical_cases(
    data: dict[str, Any],
    results_obj: dict[str, Any] | None = None,
    ref_keys: set[str] | None = None,
    verify_urls: bool = False,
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

    app = str(meta.get("applicability") or "required").strip().lower()
    if app not in VALID_APPLICABILITY:
        fails.append(f"meta.applicability='{app}' 非法（允许：{', '.join(VALID_APPLICABILITY)}）")

    if app == "not_applicable":
        if not _nonempty(meta.get("not_applicable_reason")):
            fails.append("meta.applicability='not_applicable' 时必须填写 not_applicable_reason（说明为何本题不适用外部现实案例）")
        return fails, warns

    contest_year = meta.get("contest_year")
    if not isinstance(contest_year, int) or not (1990 <= contest_year <= 2100):
        fails.append(f"meta.contest_year 必须为合理整数年份（用于防时间穿越校验），当前：{contest_year}")
        contest_year = 2100

    mode = str(meta.get("mode") or "competition").strip().lower()
    cases = data.get("cases")
    min_cases = 2 if (mode == "o_award" and app == "required") else 1
    if not isinstance(cases, list) or len(cases) < min_cases:
        fails.append(f"现实对照案例数不足：当前 {len(cases) if isinstance(cases, list) else 0} 条，要求至少 {min_cases} 条（mode={mode}, applicability={app}）")
        return fails, warns

    seen_ids: set[str] = set()
    has_l1_or_boundary = False
    has_l2_or_l3 = False

    for idx, c in enumerate(cases, 1):
        if not isinstance(c, dict):
            fails.append(f"cases[{idx}] 必须是对象")
            continue
        cid = str(c.get("case_id") or f"CASE-{idx:02d}").strip()
        if cid in seen_ids:
            fails.append(f"case_id 重复：{cid}")
        seen_ids.add(cid)

        for k, label in (
            ("case_name", "案例名称"),
            ("source_title", "来源文献/报告标题"),
            ("cite_key", "引用 cite_key"),
            ("model_result_key", "对应 results.json 键"),
            ("model_value", "模型输出值/区间"),
            ("real_value", "现实案例实测值"),
            ("unit_alignment_note", "口径与单位换算说明"),
            ("evidence_takeaway", "实证结论要点"),
            ("deviation_explanation", "偏差归因分析"),
            ("caveats", "可比性局限说明"),
            ("planned_section", "拟写入论文大纲章节"),
        ):
            v = c.get(k)
            if not _nonempty(v) or _has_placeholder(v):
                fails.append(f"{cid} 缺少必填项 {k}（{label}）或含占位符")

        st = str(c.get("source_type") or "").strip().lower()
        if st not in VALID_SOURCE_TYPES:
            fails.append(f"{cid}.source_type='{st}' 非法（允许：{', '.join(VALID_SOURCE_TYPES)}）")

        lvl = str(c.get("alignment_level") or "").strip()
        if lvl not in ALIGNMENT_META:
            fails.append(f"{cid}.alignment_level='{lvl}' 非法（允许：{', '.join(ALIGNMENT_META)}）")
        else:
            if lvl == "L1_boundary_counterexample":
                has_l1_or_boundary = True
            else:
                has_l2_or_l3 = True

        # 防时间穿越校验
        py = c.get("publish_year")
        if not isinstance(py, int) or py < 1900:
            fails.append(f"{cid}.publish_year 必须为有效整数年份，当前：{py}")
        elif py > contest_year:
            fails.append(f"{cid} 时间穿越违规：publish_year={py} > contest_year={contest_year}（严禁引用赛后数据）")

        # 来源 URL / DOI 格式与可选活体核验
        url = str(c.get("source_url") or "").strip()
        doi = str(c.get("doi") or "").strip()
        if not url and not doi:
            fails.append(f"{cid} 必须提供 source_url 或 doi（零无源数据）")
        elif url and not URL_RE.match(url):
            fails.append(f"{cid}.source_url='{url}' 格式非法（须以 https:// / http:// / doi: 开头）")
        elif verify_urls:
            probe_target = url or f"doi:{doi}"
            ok, msg = _probe_url(probe_target)
            if not ok:
                fails.append(f"{cid} 活体 URL/DOI 核验失败（{probe_target}）：{msg}")

        # 核对 results.json 单源绑定
        rk = str(c.get("model_result_key") or "").strip()
        if results_obj is not None and rk and not _resolve_dot_path(results_obj, rk):
            fails.append(f"{cid} 绑定的 model_result_key='{rk}' 在 work/results.json 中不存在")

        # 核对 references.csv 同步提醒
        ck = str(c.get("cite_key") or "").strip()
        if ref_keys is not None and ck and ck not in ref_keys:
            warns.append(f"{cid} 的 cite_key='{ck}' 尚未写入 work/references.csv（进入 S8 写作前必须同步入库并过 verify_references.py）")

        # v4.6.0 S6b->S5 实证偏差校准返工提醒：若 L2/L3 显式带符号相对偏差超过 ±20%，提醒评估是否回 S5 补机理/重标定而非仅丢进 Weaknesses
        if lvl in ("L3_quantitative_calibration", "L2_order_and_direction"):
            dev_txt = str(c.get("relative_deviation") or "")
            pct_hits = [
                abs(float(m))
                for m in re.findall(r"(?:[+-]|偏差\s*[+-]?)\s*(\d+(?:\.\d+)?)\s*%", dev_txt)
            ]
            if pct_hits and max(pct_hits) > 20.0:
                warns.append(
                    f"{cid}（{lvl}）报告的最大相对偏差达 {max(pct_hits):.1f}%（>20%）："
                    "若归因于单一项可补物理机制或参数失准，请优先触发 S6b→S5 模型校准迭代（M1→M1.1）并展示修正前后残差降幅，勿仅写入 Model Weaknesses 却宣称已验证物理模型"
                )

    # 防樱桃采摘检查
    if mode == "o_award" and len(cases) >= 2 and not has_l1_or_boundary:
        fails.append(
            "o_award 档多案例对照缺少 L1_boundary_counterexample（偏差/边界对照例）："
            "请补充 1 个部分偏离预测的真实案例并归因至具体假设，防止樱桃采摘嫌疑"
        )
    if not has_l2_or_l3:
        warns.append("全部案例均为 L1 边界反例，缺少 L2/L3 正向实证印证案例")

    return fails, warns


def render_markdown(data: dict[str, Any]) -> str:
    meta = data.get("meta", {})
    cases = data.get("cases") or []
    lines = [
        f"# S6b 现实相似案例外部实证对照（{meta.get('problem_title', '')}）",
        "",
        f"- **适用性**：`{meta.get('applicability', 'required')}` | **赛题年份红线**：`<= {meta.get('contest_year', '-')}` | **档位**：`{meta.get('mode', 'competition')}`",
    ]
    if meta.get("applicability") == "not_applicable":
        lines += ["", f"> 不适用原因：{meta.get('not_applicable_reason', '')}"]
        return "\n".join(lines) + "\n"

    lines += [
        "",
        "| 编号 | 现实案例 | 对照层级 | 年份 | 模型输出 | 现实实测 | 偏差 | 拟入章节 | 引用键 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        lines.append(
            f"| {c.get('case_id')} | {c.get('case_name')} | `{c.get('alignment_level')}` | {c.get('publish_year')} "
            f"| {c.get('model_value')} | {c.get('real_value')} | {c.get('relative_deviation', '-')} "
            f"| {c.get('planned_section')} | `{c.get('cite_key')}` |"
        )
    for c in cases:
        lines += [
            "",
            f"## {c.get('case_id')}：{c.get('case_name')}",
            f"- **来源**：[{c.get('source_title')}]({c.get('source_url') or ('https://doi.org/' + str(c.get('doi', '')))})（`{c.get('source_type')}`，{c.get('publish_year')}，`cite_key={c.get('cite_key')}`）",
            f"- **绑定模型结果键**：`{c.get('model_result_key')}` → 模型 `{c.get('model_value')}` vs 现实 `{c.get('real_value')}`（偏差 `{c.get('relative_deviation', '-')}`）",
            f"- **口径换算**：{c.get('unit_alignment_note')}",
            f"- **实证结论**：{c.get('evidence_takeaway')}",
            f"- **偏差归因**：{c.get('deviation_explanation')}",
            f"- **可比性局限**：{c.get('caveats')}",
        ]
    return "\n".join(lines) + "\n"


def render_html(data: dict[str, Any], warns: list[str]) -> str:
    meta = data.get("meta", {})
    cases = data.get("cases") or []
    n_l3 = sum(1 for c in cases if c.get("alignment_level") == "L3_quantitative_calibration")
    n_l2 = sum(1 for c in cases if c.get("alignment_level") == "L2_order_and_direction")
    n_l1 = sum(1 for c in cases if c.get("alignment_level") == "L1_boundary_counterexample")

    rows = ""
    cards = ""
    for c in cases:
        cid = str(c.get("case_id"))
        lvl = str(c.get("alignment_level") or "L2_order_and_direction")
        lm = ALIGNMENT_META.get(lvl, ALIGNMENT_META["L2_order_and_direction"])
        src_url = str(c.get("source_url") or (f"https://doi.org/{c['doi']}" if c.get("doi") else ""))
        st_lbl = VALID_SOURCE_TYPES.get(str(c.get("source_type")), str(c.get("source_type")))

        rows += (
            "<tr>"
            f"<td><strong>{_esc(cid)}</strong></td>"
            f"<td><strong>{_esc(c.get('case_name'))}</strong><div class='muted'>{_esc(c.get('region_or_domain', ''))}</div></td>"
            f"<td><span class='pill' style='background:{lm['bg']};color:{lm['color']}'>{_esc(lm['label'])}</span></td>"
            f"<td>{_esc(c.get('publish_year'))}</td>"
            f"<td><code>{_esc(c.get('model_result_key'))}</code><div>{_esc(c.get('model_value'))}</div></td>"
            f"<td>{_esc(c.get('real_value'))}</td>"
            f"<td><strong>{_esc(c.get('relative_deviation', '-'))}</strong></td>"
            f"<td>{_esc(c.get('planned_section'))}</td>"
            "</tr>"
        )

        chart_tag = '<span class="pill chart-pill">建议入 S7b 对照图</span>' if c.get("suggest_chart") else ""
        link_html = f'<a class="src-link" href="{_esc(src_url)}" target="_blank" rel="noopener">核验原始出处 ↗</a>' if src_url else ""
        cards += f"""
        <div class="case-card" style="border-left:5px solid {lm['color']}">
          <div class="case-head">
            <span class="cid" style="background:{lm['color']}">{_esc(cid)}</span>
            <strong>{_esc(c.get('case_name'))}</strong>
            <span class="pill" style="background:{lm['bg']};color:{lm['color']}">{_esc(lm['label'])}</span>
            <span class="pill">{_esc(st_lbl)} · {_esc(c.get('publish_year'))}</span>
            <span class="pill">cite_key: <code>{_esc(c.get('cite_key'))}</code></span>
            {chart_tag}
            {link_html}
          </div>
          <div class="compare-strip">
            <div><span class="lbl">模型输出（<code>{_esc(c.get('model_result_key'))}</code>）</span><div class="val">{_esc(c.get('model_value'))}</div></div>
            <div><span class="lbl">现实公开实测</span><div class="val">{_esc(c.get('real_value'))}</div></div>
            <div><span class="lbl">相对偏差</span><div class="val">{_esc(c.get('relative_deviation', '-'))}</div></div>
            <div><span class="lbl">拟写入大纲章节</span><div class="val">{_esc(c.get('planned_section'))}</div></div>
          </div>
          <p><b>实证印证结论：</b>{_esc(c.get('evidence_takeaway'))}</p>
          <p><b>口径与单位换算说明：</b>{_esc(c.get('unit_alignment_note'))}</p>
          <div class="two-col">
            <div class="sub-box"><h4>偏差归因（拒绝零偏差吹嘘）</h4><p>{_esc(c.get('deviation_explanation'))}</p></div>
            <div class="sub-box"><h4>可比性局限与风险提示</h4><p>{_esc(c.get('caveats'))}</p></div>
          </div>
          <div class="muted" style="margin-top:8px">出处标题：{_esc(c.get('source_title'))}</div>
        </div>
        """

    warn_html = ""
    if warns:
        warn_html = '<div class="warn-box"><strong>门禁提示（WARN）：</strong><ul>' + "".join(f"<li>{_esc(w)}</li>" for w in warns) + "</ul></div>"

    client_payload = json.dumps(
        {
            "cases": [
                {
                    "case_id": str(c.get("case_id")),
                    "case_name": str(c.get("case_name")),
                    "alignment_level": str(c.get("alignment_level")),
                    "recommended_usage": str(c.get("recommended_usage") or ("main_text_and_chart" if c.get("suggest_chart") else "main_text_table")),
                }
                for c in cases
            ]
        },
        ensure_ascii=False,
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>S6b 现实相似案例实证对照审核页 · {_esc(meta.get('problem_title', 'Math Modeling'))}</title>
<style>
  :root {{
    --bg: #F5F6F8;
    --surface: #FFFFFF;
    --soft: #F8FAFC;
    --ink: #1E293B;
    --muted: #5A6778;
    --border: #DCE2EA;
    --primary: #1F3B5C;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--ink); line-height: 1.58; }}
  .wrap {{ max-width: 1220px; margin: 0 auto; padding: 22px 20px 64px; }}
  .stop-banner {{ background: var(--primary); color: #FFF; border-radius: 10px; padding: 13px 18px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; }}
  .stop-tag {{ background: #E9ECEF; color: var(--primary); font-weight: 800; font-size: 12px; padding: 3px 10px; border-radius: 999px; }}
  .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 20px 22px; margin-bottom: 18px; box-shadow: 0 2px 8px rgba(30,41,59,0.04); }}
  h1 {{ margin: 0 0 8px; font-size: 22px; color: var(--primary); }}
  h2 {{ margin: 0 0 14px; font-size: 18px; color: var(--primary); }}
  h4 {{ margin: 0 0 6px; font-size: 13.5px; color: var(--primary); }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; margin-top: 12px; }}
  .kpi {{ background: var(--soft); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px; }}
  .kpi-num {{ font-size: 21px; font-weight: 800; color: var(--primary); }}
  .kpi-lbl {{ font-size: 12px; color: var(--muted); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border-bottom: 1px solid var(--border); padding: 9px 8px; text-align: left; vertical-align: top; }}
  th {{ background: var(--soft); color: var(--primary); font-weight: 700; }}
  .pill {{ display: inline-block; font-size: 11.5px; font-weight: 700; padding: 2px 9px; border-radius: 999px; background: #EDF1F5; color: #334155; }}
  .chart-pill {{ background: #E6EEF4; color: #1F3B5C; }}
  .case-card {{ background: var(--soft); border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; margin-bottom: 14px; }}
  .case-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 7px; margin-bottom: 10px; }}
  .cid {{ color: #FFF; font-weight: 800; font-size: 12px; padding: 2px 8px; border-radius: 5px; }}
  .src-link {{ margin-left: auto; font-size: 12.5px; color: var(--primary); text-decoration: none; font-weight: 700; }}
  .compare-strip {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; background: #FFF; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; }}
  .compare-strip .lbl {{ font-size: 11.5px; color: var(--muted); }}
  .compare-strip .val {{ font-size: 14px; font-weight: 700; color: var(--ink); margin-top: 2px; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 8px; }}
  @media (max-width: 780px) {{ .two-col {{ grid-template-columns: 1fr; }} }}
  .sub-box {{ background: #FFF; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; font-size: 13px; }}
  .sub-box p {{ margin: 0; }}
  .muted {{ color: var(--muted); font-size: 12.5px; }}
  .warn-box {{ background: #FEF6E7; border: 1px solid #E5C185; color: #7A470E; border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; font-size: 13px; }}
  .decision-card {{ border: 2px solid var(--primary); }}
  .pick-row {{ display: grid; grid-template-columns: 95px 1fr 250px; gap: 10px; align-items: center; padding: 7px 0; border-bottom: 1px solid var(--border); font-size: 13px; }}
  select, textarea {{ width: 100%; padding: 7px 9px; border: 1px solid #C5CED8; border-radius: 6px; font-family: inherit; font-size: 13px; background: #FFF; }}
  .btn-primary {{ background: var(--primary); color: #FFF; border: none; padding: 10px 18px; border-radius: 8px; font-size: 14px; font-weight: 700; cursor: pointer; }}
  .btn-secondary {{ background: #EDF1F5; color: var(--ink); border: 1px solid var(--border); padding: 10px 16px; border-radius: 8px; font-size: 13.5px; font-weight: 600; cursor: pointer; }}
  .btn-row {{ display: flex; gap: 10px; flex-wrap: wrap; margin-top: 12px; align-items: center; }}
  pre.out-preview {{ background: #1B2430; color: #E6EDF3; padding: 12px 14px; border-radius: 8px; font-size: 12.5px; white-space: pre-wrap; margin-top: 12px; }}
  .toast {{ font-size: 13px; color: #236B52; font-weight: 700; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="stop-banner">
    <div>
      <span class="stop-tag">S6b · WAITING_HUMAN 现实案例筛选停顿</span>
      <span style="margin-left:10px;font-weight:600">请核验候选现实案例的来源真实性、口径可比性与偏差归因，勾选要写入论文大纲与终稿的案例后回传 Agent。</span>
    </div>
    <div style="font-size:12px;opacity:.9">防幻觉 · 防时间穿越 · 反樱桃采摘</div>
  </div>

  {warn_html}

  <section class="card">
    <h1>{_esc(meta.get('problem_title', 'S6b 现实相似案例外部实证对照'))}</h1>
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-num">{len(cases)}</div><div class="kpi-lbl">候选现实案例总数</div></div>
      <div class="kpi"><div class="kpi-num">{n_l3} / {n_l2}</div><div class="kpi-lbl">L3 定量 / L2 量级印证</div></div>
      <div class="kpi"><div class="kpi-num">{n_l1}</div><div class="kpi-lbl">L1 偏差与边界对照例</div></div>
      <div class="kpi"><div class="kpi-num">≤ {_esc(meta.get('contest_year', '-'))}</div><div class="kpi-lbl">赛题年份时间线红线</div></div>
    </div>
  </section>

  <section class="card">
    <h2>一、模型结果 vs. 现实相似案例全景对照表</h2>
    <div style="overflow-x:auto">
      <table>
        <thead><tr><th>编号</th><th>现实案例</th><th>实证层级</th><th>年份</th><th>模型输出</th><th>现实实测</th><th>偏差</th><th>拟入大纲章节</th></tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  </section>

  <section class="card">
    <h2>二、逐案来源核验、口径换算与偏差归因详情</h2>
    {cards}
  </section>

  <section class="card decision-card">
    <h2>三、人工筛选与采纳决策回传台</h2>
    <div id="casePickList"></div>
    <div style="margin-top:12px">
      <label style="font-size:13.5px;font-weight:700">补充审核意见（例如：要求补搜某地区案例、核实某口径、或跳过现实案例直进大纲）：</label>
      <textarea id="caseNotes" rows="3" placeholder="例如：采纳 CASE-01 与 CASE-02 进正文并配对照图，CASE-03 放进 Model Weaknesses 讨论……" oninput="renderDecision()"></textarea>
    </div>
    <div class="btn-row">
      <button class="btn-primary" onclick="copyDecision()">📋 一键复制案例采纳决策给 Agent</button>
      <button class="btn-secondary" onclick="downloadJson()">⬇ 导出 empirical_decision.json</button>
      <span class="toast" id="toastMsg"></span>
    </div>
    <pre class="out-preview" id="decisionPreview"></pre>
  </section>
</div>

<script>
const CFG = {client_payload};

function init() {{
  const box = document.getElementById('casePickList');
  CFG.cases.forEach(c => {{
    const row = document.createElement('div');
    row.className = 'pick-row';
    const defVal = c.recommended_usage || 'main_text_table';
    row.innerHTML = `
      <strong>${{c.case_id}}</strong>
      <div><div>${{c.case_name}}</div><div class="muted">${{c.alignment_level}}</div></div>
      <select class="case-act" data-cid="${{c.case_id}}" onchange="renderDecision()">
        <option value="main_text_and_chart" ${{defVal === 'main_text_and_chart' ? 'selected' : ''}}>✅ 采纳进正文 + 建议配 S7b 对照图</option>
        <option value="main_text_table" ${{defVal === 'main_text_table' ? 'selected' : ''}}>✅ 采纳进正文对比表/文字</option>
        <option value="discussion_weakness" ${{defVal === 'discussion_weakness' ? 'selected' : ''}}>📌 仅用于局限/边界反例讨论</option>
        <option value="drop">✖ 剔除（不写入论文）</option>
      </select>`;
    box.appendChild(row);
  }});
  renderDecision();
}}

function buildDecision() {{
  const actions = {{}};
  const approved = [];
  document.querySelectorAll('.case-act').forEach(s => {{
    actions[s.dataset.cid] = s.value;
    if (s.value !== 'drop') approved.push(s.dataset.cid);
  }});
  return {{
    gate: "S6b_empirical_cases_approval",
    status: approved.length ? "confirmed" : "waived",
    approved_cases: approved,
    case_actions: actions,
    notes: document.getElementById('caseNotes').value.trim()
  }};
}}

function renderDecision() {{
  const d = buildDecision();
  const lines = ["[S6b_EMPIRICAL_CASES_DECISION]"];
  if (d.approved_cases.length) {{
    lines.push("决定：确认采纳以下现实案例进入 S7a 论文大纲与最终论文：" + d.approved_cases.join(", "));
    lines.push("使用方式：" + Object.entries(d.case_actions).map(([k, v]) => `${{k}}=${{v}}`).join("；"));
  }} else {{
    lines.push("决定：全部剔除（WAIVE S6b 现实案例，直接进入 S7a 论文大纲）");
  }}
  if (d.notes) lines.push("审阅意见：" + d.notes);
  lines.push("请据此更新 work/run_manifest.yaml（S6b_empirical_cases_approval），导出 work/empirical_benchmarks.json 并同步 references.csv，然后进入 S7a 论文大纲。");
  document.getElementById('decisionPreview').textContent = lines.join("\\n");
}}

function copyDecision() {{
  const txt = document.getElementById('decisionPreview').textContent;
  const toast = document.getElementById('toastMsg');
  const ok = () => {{ toast.textContent = "已复制决策，粘贴回复 Agent 即可！"; setTimeout(() => toast.textContent = "", 3200); }};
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
  a.download = "empirical_decision.json";
  a.click();
  URL.revokeObjectURL(url);
}}

init();
</script>
</body>
</html>
"""


def export_benchmarks(
    cases_data: dict[str, Any],
    out_path: Path,
    approved_ids: list[str] | None,
    waived: bool = False,
) -> int:
    """导出纯下游产物 work/empirical_benchmarks.json（绝不反向改写上游 work/results.json，彻底避免 DAG 自标脏死循环）。"""
    allow = {x.strip() for x in approved_ids if x.strip()} if approved_ids is not None else None
    approved: dict[str, Any] = {}
    if not waived:
        for c in cases_data.get("cases") or []:
            cid = str(c.get("case_id") or "").strip()
            if allow is not None and cid not in allow:
                continue
            entry = {
                "case_name": c.get("case_name"),
                "alignment_level": c.get("alignment_level"),
                "publish_year": c.get("publish_year"),
                "cite_key": c.get("cite_key"),
                "model_result_key": c.get("model_result_key"),
                "model_value": c.get("model_value"),
                "real_value": c.get("real_value"),
                "relative_deviation": c.get("relative_deviation"),
                "planned_section": c.get("planned_section"),
            }
            if c.get("real_numeric") is not None:
                entry["real_numeric"] = c.get("real_numeric")
            approved[cid] = entry
    payload = {
        "status": "waived" if (waived or not approved) else "confirmed",
        "contest_year": (cases_data.get("meta") or {}).get("contest_year"),
        "approved_cases": approved,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] 已导出下游实证基准 {out_path}（status={payload['status']}，收录 {len(approved)} 条审定案例）")
    return 0


REF_COLUMNS = [
    "cite_key", "title", "authors", "year", "doi", "link",
    "core_method", "relevance", "fulltext_status", "sub_question", "data_needs", "transferable",
]


def sync_to_references(
    cases_data: dict[str, Any],
    refs_path: Path,
    approved_ids: list[str] | None,
) -> int:
    """将已审定现实案例按 cite_key 去重同步追加至 work/references.csv。"""
    allow = {x.strip() for x in approved_ids if x.strip()} if approved_ids is not None else None
    existing_rows: list[dict[str, str]] = []
    existing_keys: set[str] = set()
    fieldnames = list(REF_COLUMNS)

    if refs_path.is_file():
        with refs_path.open("r", encoding="utf-8-sig", newline="") as fp:
            reader = csv.DictReader(fp)
            if reader.fieldnames:
                fieldnames = list(reader.fieldnames)
                for col in REF_COLUMNS:
                    if col not in fieldnames:
                        fieldnames.append(col)
            for row in reader:
                existing_rows.append(dict(row))
                ck = (row.get("cite_key") or "").strip()
                if ck:
                    existing_keys.add(ck)

    added = 0
    for c in cases_data.get("cases") or []:
        cid = str(c.get("case_id") or "").strip()
        if allow is not None and cid not in allow:
            continue
        ck = str(c.get("cite_key") or "").strip()
        if not ck or ck in existing_keys:
            continue
        row = {col: "" for col in fieldnames}
        row["cite_key"] = ck
        row["title"] = str(c.get("source_title") or c.get("case_name") or "")
        row["authors"] = str(c.get("region_or_domain") or c.get("source_type") or "")
        row["year"] = str(c.get("publish_year") or "")
        row["doi"] = str(c.get("doi") or "")
        row["link"] = str(c.get("source_url") or (f"https://doi.org/{c['doi']}" if c.get("doi") else ""))
        row["core_method"] = f"Empirical benchmark ({c.get('alignment_level', '')})"
        row["relevance"] = str(c.get("evidence_takeaway") or "")[:140]
        row["fulltext_status"] = "citation-ready"
        row["sub_question"] = str(c.get("planned_section") or "")
        row["data_needs"] = str(c.get("real_value") or "")
        row["transferable"] = str(c.get("unit_alignment_note") or "")[:140]
        existing_rows.append(row)
        existing_keys.add(ck)
        added += 1

    refs_path.parent.mkdir(parents=True, exist_ok=True)
    with refs_path.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(existing_rows)
    print(f"[OK] 已向 {refs_path} 同步追加 {added} 条现实案例出处（按 cite_key 去重，当前共 {len(existing_rows)} 条）")
    return 0


def _sample_empirical_cases() -> dict[str, Any]:
    return {
        "meta": {
            "problem_title": "Balancing Nighttime Utility and Ecological Integrity (Sample S6b Empirical Cases)",
            "competition": "MCM/ICM",
            "contest_year": 2026,
            "mode": "o_award",
            "applicability": "required",
            "not_applicable_reason": "",
        },
        "cases": [
            {
                "case_id": "CASE-01",
                "case_name": "Tucson, Arizona LED Shielding & Dimming Retrofit",
                "region_or_domain": "美国亚利桑那州图森市（市政全屏蔽+色温改造）",
                "alignment_level": "L3_quantitative_calibration",
                "recommended_usage": "main_text_and_chart",
                "source_type": "peer_reviewed",
                "source_title": "Barentine et al., Skyglow changes over Tucson, Arizona, resulting from a municipal LED street lighting conversion, JQSRT",
                "source_url": "https://doi.org/10.1016/j.jqsrt.2018.02.038",
                "doi": "10.1016/j.jqsrt.2018.02.038",
                "cite_key": "barentine2018tucson",
                "publish_year": 2018,
                "model_result_key": "Q2.eco_reduction_pct",
                "model_value": "41.5% ± 4.2%（屏蔽+低色温+分时调光综合膝点方案）",
                "real_value": "约 7% 全城天顶辉光降幅（对应仅路灯贡献子集约 35%–45% 溢光削减）",
                "real_numeric": 40.0,
                "relative_deviation": "+3.8%（路灯子集口径内高度一致）",
                "unit_alignment_note": "图森实测总天顶辉光含私人商业照明背景（路灯约占总人工光源 18%–22%），折算回市政路灯可控口径后与模型 Q2 可控减排率 41.5% 直接可比。",
                "evidence_takeaway": "实证验证了模型核心发现：仅靠市政路灯全屏蔽与后半夜调光即可大幅削减路灯溢光，但若不协同治理私人商业照明，全城天顶亮度降幅仍受限于背景占比。",
                "deviation_explanation": "模型对私人商业外溢光采用静态背景项估计，而图森实测期间商业区仍有新建光源增长，导致全城总辉光净降幅低于纯路灯理论值。",
                "caveats": "图森属干旱晴空沙漠气候，气溶胶散射系数低于沿海潮湿城市，外推至高湿都市需重标定衰减指数 α。",
                "planned_section": "SEC-4 (Validation & External Empirical Grounding)",
                "suggest_chart": True,
            },
            {
                "case_id": "CASE-02",
                "case_name": "Flagstaff, Arizona Dark-Sky Spectral Zoning Ordinance",
                "region_or_domain": "美国弗拉格斯塔夫市（国际暗夜城市分区色温管制）",
                "alignment_level": "L2_order_and_direction",
                "recommended_usage": "main_text_and_chart",
                "source_type": "institutional_report",
                "source_title": "City of Flagstaff Outdoor Lighting Code & Flagstaff Dark Skies Coalition Monitoring Summary",
                "source_url": "https://www.flagstaffdarkskies.org/",
                "doi": "",
                "cite_key": "flagstaff_code2020",
                "publish_year": 2020,
                "model_result_key": "Q1.risk_index_protected",
                "model_value": "保护区边界风险指数 0.19（显著低于无光谱管制基准 0.44）",
                "real_value": "邻近天文台保持 Bortle 2–3 级暗夜，蓝光波段散射比同规模常规城市低约 55%",
                "real_numeric": 55.0,
                "relative_deviation": "方向与降幅量级一致（模型预测蓝光加权风险降 56.8%）",
                "unit_alignment_note": "将弗拉格斯塔夫分三区流明上限与琥珀色温限制映射为模型中光谱权重 w(λ) 下调场景，对比无管制同人口规模城市。",
                "evidence_takeaway": "从现实分区立法层面印证了模型 Q3 提出的“按距保护区距离实施分级光谱阈值”具备高落地可行性且不损害基本夜间通行安全。",
                "deviation_explanation": "弗拉格斯塔夫拥有长达数十年的公众暗夜保护共识与严格执法配套，合规率接近 100%，高于普通城市初期推行预期。",
                "caveats": "样本城市体量偏小（约 7.5 万人），直接迁移至千万级超大都市核心商业区需增加过渡缓冲带。",
                "planned_section": "SEC-4 (Validation & Policy Deployment)",
                "suggest_chart": True,
            },
            {
                "case_id": "CASE-03",
                "case_name": "Milan 2015 White-LED Streetlight Conversion (Rebound Counterexample)",
                "region_or_domain": "意大利米兰市（高色温 4000K 白光 LED 改造反例）",
                "alignment_level": "L1_boundary_counterexample",
                "recommended_usage": "discussion_weakness",
                "source_type": "peer_reviewed",
                "source_title": "Kyba et al., Artificially lit surface of Earth at night increasing in radiance and extent, Science Advances",
                "source_url": "https://doi.org/10.1126/sciadv.1701528",
                "doi": "10.1126/sciadv.1701528",
                "cite_key": "kyba2017",
                "publish_year": 2017,
                "model_result_key": "validation.baseline_gain_pct",
                "model_value": "纯能耗导向 LED 替换在静态假设下预测能耗降 30%，但蓝光生态风险反向上升",
                "real_value": "VIIRS 未检出明显降亮且人眼/生物节律蓝光散射显著反弹（+20% 以上）",
                "real_numeric": 20.0,
                "relative_deviation": "暴露纯亮度口径失效（反例印证模型光谱加权必要性）",
                "unit_alignment_note": "VIIRS DNB 传感器对 450 nm 蓝光峰不敏感，导致卫星读数低估高色温白光 LED 的真实生态冲击，与模型引入 w(λ) 修正的动机完全吻合。",
                "evidence_takeaway": "以真实反弹案例证伪“盲目换节能 LED 就能减光污染”的直觉陷阱，并揭示单靠 VIIRS 波段观测的传感器盲区（直接支撑 Model Weaknesses）。",
                "deviation_explanation": "若模型仅使用 VIIRS 宽波段辐射值而不叠加色温代理，会严重低估 4000K 白光 LED 造成的生态反弹——该偏差直接归因于假设 A2（卫星代理与生态节律光谱响应等价性）。",
                "caveats": "该案例同时叠加了欧洲能源补贴导致的照明时长反弹效应（Jevons 悖论），本模型静态框架未显式内生化反弹需求。",
                "planned_section": "SEC-4 (Model Weaknesses & Operating Limits)",
                "suggest_chart": False,
            },
        ],
    }


def self_test() -> int:
    cases: list[tuple[str, bool, str]] = []
    results = {
        "Q1": {"risk_index_urban": 0.84, "risk_index_protected": 0.19},
        "Q2": {"pareto_knee_cost": 1.42, "eco_reduction_pct": 41.5},
        "validation": {"baseline_gain_pct": 18.2, "noise_floor_pct": 1.4},
    }
    ref_keys = {"barentine2018tucson", "flagstaff_code2020", "kyba2017"}
    ok_data = _sample_empirical_cases()

    # 1. 合规 3 案例（含 L3 + L2 + L1 反例）应 0 FAIL 并生成 Markdown + HTML
    f1, w1 = validate_empirical_cases(ok_data, results_obj=results, ref_keys=ref_keys)
    html_out = render_html(ok_data, w1)
    md_out = render_markdown(ok_data)
    cases.append((
        "合规 S6b 三案例（含 L1 反例）应 0 FAIL 并产出交互式 HTML 与 MD",
        len(f1) == 0 and len(w1) == 0 and "S6b_EMPIRICAL_CASES_DECISION" in html_out and "CASE-03" in md_out,
        f"f={f1}, w={w1}",
    ))

    # 2. 时间穿越（publish_year > contest_year）应拦截
    tt = json.loads(json.dumps(ok_data))
    tt["cases"][0]["publish_year"] = 2027
    f2, _ = validate_empirical_cases(tt, results_obj=results, ref_keys=ref_keys)
    cases.append(("赛后年份时间穿越应拦截", any("时间穿越" in x for x in f2), f"f={f2}"))

    # 3. 绑定不存在的 results.json 键应拦截
    bad_rk = json.loads(json.dumps(ok_data))
    bad_rk["cases"][0]["model_result_key"] = "Q2.fake_key"
    f3, _ = validate_empirical_cases(bad_rk, results_obj=results, ref_keys=ref_keys)
    cases.append(("引用不存在的 results.json 键应拦截", any("Q2.fake_key" in x for x in f3), f"f={f3}"))

    # 4. o_award 档只报喜不报忧（无 L1 边界/偏差反例）应拦截
    cherry = json.loads(json.dumps(ok_data))
    cherry["cases"] = cherry["cases"][:2]
    f4, _ = validate_empirical_cases(cherry, results_obj=results, ref_keys=ref_keys)
    cases.append(("o_award 档缺 L1 偏差/边界反例（樱桃采摘风险）应拦截", any("L1_boundary_counterexample" in x for x in f4), f"f={f4}"))

    # 5. not_applicable 优雅降级放行
    na = {"meta": {"problem_title": "Pure Abstract Graph", "applicability": "not_applicable", "not_applicable_reason": "纯抽象图论博弈，无现实统计映射"}, "cases": []}
    f5, _ = validate_empirical_cases(na, results_obj=results)
    cases.append(("纯抽象题标 not_applicable 且给理由应放行", len(f5) == 0, f"f={f5}"))

    # 6. export_benchmarks 独立写出下游 empirical_benchmarks.json（不改上游 results.json）+ sync_to_references 去重追加
    with tempfile.TemporaryDirectory(prefix="emp_sync_") as td:
        bp = Path(td) / "empirical_benchmarks.json"
        rc = export_benchmarks(ok_data, bp, ["CASE-01", "CASE-03"])
        after = json.loads(bp.read_text(encoding="utf-8"))
        ok6 = rc == 0 and after["status"] == "confirmed" and set(after.get("approved_cases", {}).keys()) == {"CASE-01", "CASE-03"}
        cases.append(("export_benchmarks 仅导出审定案例到独立下游 empirical_benchmarks.json", ok6, str(after)))

        rfp = Path(td) / "references.csv"
        rfp.write_text("cite_key,title,year\nkyba2017,Existing,2017\n", encoding="utf-8")
        rc2 = sync_to_references(ok_data, rfp, ["CASE-01", "CASE-03"])
        keys_after = _load_ref_keys(rfp) or set()
        ok7 = rc2 == 0 and keys_after == {"kyba2017", "barentine2018tucson"}
        cases.append(("sync_to_references 按 cite_key 去重追加审定案例出处", ok7, str(keys_after)))

    bad = 0
    for name, ok, detail in cases:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if not ok else ""))
        if not ok:
            bad += 1
    print(f"check_empirical_cases self-test: {len(cases) - bad}/{len(cases)} 通过")
    return 1 if bad else 0


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()
    ap = argparse.ArgumentParser(description="S6b 现实相似案例实证对照门禁与审定页生成器")
    ap.add_argument("--input", default="work/empirical_cases.json", help="输入案例 JSON 路径")
    ap.add_argument("--results", default="", help="可选：work/results.json 路径（核对 model_result_key）")
    ap.add_argument("--refs", default="", help="可选：work/references.csv 路径（提示 cite_key 同步）")
    ap.add_argument("--out-html", default="", help="输出交互式审定页 HTML 路径（如 work/empirical_cases.html）")
    ap.add_argument("--out-md", default="", help="输出可读 Markdown 摘要路径（如 work/empirical_cases.md）")
    ap.add_argument("--verify-urls", action="store_true", help="对 source_url/doi 发起活体 HTTP 可达性校验")
    ap.add_argument("--export-benchmarks", default="", help="导出审定现实案例至独立下游 JSON（如 work/empirical_benchmarks.json，不改写 results.json）")
    ap.add_argument("--waive", action="store_true", help="配合 --export-benchmarks 使用：显式记录用户全部剔除/WAIVE S6b")
    ap.add_argument("--sync-refs", default="", help="将审定现实案例出处按 cite_key 去重追加至 work/references.csv")
    ap.add_argument("--approved-ids", default="", help="逗号分隔的已批准 case_id（配合 --export-benchmarks / --sync-refs 使用）")
    ap.add_argument("--emit-sample", default="", help="向指定路径写出合法样例 JSON 后退出")
    args = ap.parse_args()

    if args.emit_sample:
        sp = Path(args.emit_sample)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(_sample_empirical_cases(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已写入现实案例样例模板：{sp}")
        return 0

    inp = Path(args.input)
    if not inp.is_file():
        print(f"[FAIL] 找不到现实案例文件：{inp}")
        return 1
    try:
        data = json.loads(inp.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] JSON 解析失败：{exc}")
        return 1

    work_dir = inp.parent
    res_p = Path(args.results) if args.results else (work_dir / "results.json")
    refs_p = Path(args.refs) if args.refs else (work_dir / "references.csv")
    res_obj = json.loads(res_p.read_text(encoding="utf-8")) if res_p.is_file() else None
    ref_keys = _load_ref_keys(refs_p if refs_p.is_file() else None)

    fails, warns = validate_empirical_cases(data, results_obj=res_obj, ref_keys=ref_keys, verify_urls=args.verify_urls)
    for w in warns:
        print(f"[WARN] {w}")
    for f in fails:
        print(f"[FAIL] {f}")
    if fails:
        print(f"\nS6b 现实案例门禁未通过：{len(fails)} FAIL / {len(warns)} WARN")
        return 1

    if args.out_md:
        mp = Path(args.out_md)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(render_markdown(data), encoding="utf-8")
        print(f"[OK] 已写出可读摘要：{mp}")
    if args.out_html:
        hp = Path(args.out_html)
        hp.parent.mkdir(parents=True, exist_ok=True)
        hp.write_text(render_html(data, warns), encoding="utf-8")
        print(f"[OK] 已生成 S6b 交互式审核页：{hp}")
        print("     下一步：进入 WAITING_HUMAN 停顿，请用户筛选采纳案例后再进入 S7a 论文大纲。")
    ids = [x.strip() for x in args.approved_ids.split(",") if x.strip()] if args.approved_ids else None
    if args.export_benchmarks:
        rc = export_benchmarks(data, Path(args.export_benchmarks), ids, waived=args.waive)
        if rc != 0:
            return rc
    if args.sync_refs and not args.waive:
        rc = sync_to_references(data, Path(args.sync_refs), ids)
        if rc != 0:
            return rc

    print(f"[OK] S6b 现实案例门禁通过（0 FAIL / {len(warns)} WARN，共 {len(data.get('cases') or [])} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
