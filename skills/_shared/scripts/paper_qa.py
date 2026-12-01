#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""论文源码与编译产物一体化终审门禁（Paper Pre-Submission QA Gate）。

把分散的终审手工检查合并为一个单命令脚本，覆盖六大项：
  1. SOURCE-HYGIENE   源码卫生：防 Markdown 语法泄漏进 .tex（**粗体** / ## 标题 / 链接 / 单反引号代码）或 LaTeX 残留进 .typ、待补充占位符
  2. COMPILE-LOG      编译日志：双编译/日志核对（^! 错误、未定义引用、Overfull \hbox 阈值、\headheight 警告）
  3. PAGE-LIMIT       竞赛页数：MCM/ICM ≤25p（自动排除文末 Report on Use of AI）、CUMCM ≤20p、华为杯等
  4. SUMMARY-OVERFLOW 摘要页检查：MCM/ICM Summary Sheet 严格占第 1 页不溢出到第 2 页；国赛摘要与关键词在预算页内
  5. FONT-EMBED       字体嵌入：pdffonts 全嵌入核查，严禁 emb=no 或 Type 3 点阵字体
  6. FIGURE-AUDIT     插图引用：检查全部 \includegraphics / #image 文件存在性，并对嵌入的 .pdf 图运行 audit_pdf_text 字号审计
  7. CODE-LEAK        代码腔扫描：拦截正文/表/图中未翻译为自然学术命名的 snake_case 标识与 4 位无效尾零百分比
  8. DEPTH-CHECK      基础完整性核查：核查主文页数、编号公式与插图不低于最小可读下限（不强迫堆砌）
  9. BIB-AUDIT        文献核查：引用键双向一致（缺失 FAIL / 未引用 WARN）与出版年份不超 --max-year（FAIL）
 10. STYLE-ADVISORY   柔和文风提示（仅 WARN 不阻断）：提醒内部配色/工程质检泄漏与高频 AI 副词

用法：
    python paper_qa.py --paper-dir output/paper --competition mcm
    python paper_qa.py --paper-dir output/paper --compile --clean --competition mcm --mode o_award --out work/paper_qa_report.md
    python paper_qa.py --self-test

退出码：0 = 通过（0 FAIL，可能有 WARN）；1 = 存在 FAIL；2 = 用法或关键输入缺失错误。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit_pdf_text  # noqa: E402

COMPETITION_DEFAULTS: dict[str, tuple[int, int]] = {
    "mcm": (25, 1),
    "icm": (25, 1),
    "cumcm": (20, 2),
    "huaweibei": (40, 2),
    "custom": (0, 0),
}


@dataclass
class CheckResult:
    check_id: str
    level: str  # PASS | WARN | FAIL
    message: str
    details: list[str]


def _read_text(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="ignore")


def _is_generated_macro_file(raw: str) -> bool:
    head = "\n".join(raw.splitlines()[:10])
    return "GENERATED-BY: export_paper_macros.py" in head


def _preserve_newlines(m: re.Match[str]) -> str:
    return "\n" * m.group(0).count("\n") or " "


def _strip_tex_nonprose(raw: str) -> str:
    """剔除 .tex 注释、代码环境、数学环境（防止 ^{**} 显著性星号误报）、URL、texttt 后再查泄漏。"""
    text = re.sub(
        r"\\begin\{(?:lstlisting|verbatim|Verbatim|minted|comment|equation\*?|align\*?|gather\*?)\}.*?\\end\{(?:lstlisting|verbatim|Verbatim|minted|comment|equation\*?|align\*?|gather\*?)\}",
        _preserve_newlines,
        raw,
        flags=re.S,
    )
    text = re.sub(r"\\lstinline(?:\[[^\]]*\])?(?:(.)(.*?)\1|\{[^}]*\})", _preserve_newlines, text, flags=re.S)
    text = re.sub(r"\\verb\*?(.)(.*?)\1", _preserve_newlines, text, flags=re.S)
    text = re.sub(r"\\(?:url|texttt)\{[^}]*\}", _preserve_newlines, text)
    text = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", text)
    text = re.sub(r"(?<!\\)%[^\n]*", "", text)
    text = re.sub(r"(?<!\\)\$\$[^$]+\$\$", lambda m: " MATH" + ("\n" * m.group(0).count("\n")) + " ", text, flags=re.S)
    text = re.sub(r"(?<!\\)\$[^$\n]+\$", " MATH ", text)
    text = re.sub(r"\\\([^)]*\\\)", lambda m: " MATH" + ("\n" * m.group(0).count("\n")) + " ", text, flags=re.S)
    text = re.sub(r"\\\[[^\]]*\\\]", lambda m: " MATH" + ("\n" * m.group(0).count("\n")) + " ", text, flags=re.S)
    return text


def _strip_typ_nonprose(raw: str) -> str:
    text = re.sub(r"/\*.*?\*/", _preserve_newlines, raw, flags=re.S)
    text = re.sub(r"(?<!:)//[^\n]*", "", text)
    text = re.sub(r"```.*?```", _preserve_newlines, text, flags=re.S)
    return text


def check_source_hygiene(paper_dir: Path, main_name: str | None = None) -> CheckResult:
    """检查源码中的 Markdown/LaTeX 混用泄漏与未清理占位符。"""
    main_ext = Path(main_name).suffix.lower() if main_name else ""
    tex_files = sorted(p for p in paper_dir.rglob("*.tex") if p.is_file())
    typ_files = sorted(p for p in paper_dir.rglob("*.typ") if p.is_file())

    if main_ext == ".typ":
        targets = typ_files
        mode = "typ"
    elif main_ext == ".tex" or tex_files:
        targets = tex_files
        mode = "tex"
    elif typ_files:
        targets = typ_files
        mode = "typ"
    else:
        return CheckResult("SOURCE-HYGIENE", "FAIL", f"{paper_dir} 内未找到 .tex 或 .typ 源文件", [])

    issues: list[str] = []
    placeholder_pat = re.compile(r"\b(?:TODO|TBD|FIXME)\b|待补充|请填写|在此输入")

    for path in targets:
        raw = _read_text(path)
        if _is_generated_macro_file(raw):
            continue
        rel = path.relative_to(paper_dir).as_posix()
        if mode == "tex":
            # 在剥离数学环境前拦截两类高频 LaTeX 源码硬错（保留行号与字面反斜杠）
            raw_no_verb = re.sub(
                r"\\begin\{(?:lstlisting|verbatim|Verbatim|minted|comment)\}.*?\\end\{(?:lstlisting|verbatim|Verbatim|minted|comment)\}",
                _preserve_newlines,
                raw,
                flags=re.S,
            )
            raw_no_verb = re.sub(
                r"\\lstinline(?:\[[^\]]*\])?(?:(.)(.*?)\1|\{[^}]*\})",
                _preserve_newlines,
                raw_no_verb,
                flags=re.S,
            )
            raw_no_verb = re.sub(r"\\verb\*?(.)(.*?)\1", _preserve_newlines, raw_no_verb, flags=re.S)
            raw_no_verb = re.sub(r"((?<!\\)(?:\\\\)*)%[^\n]*", r"\1", raw_no_verb)

            for lno, line in enumerate(raw_no_verb.splitlines(), 1):
                if re.search(r"\\(?:resizebox|scalebox)\{[^{}]*\}(?:\{[^{}]*\})?\{\s*\\%", line):
                    issues.append(
                        f"{rel}:{lno}: 检测到 \\resizebox/\\scalebox 括号后误写 \\%（应为行尾注释 %，否则会在表前打印多余百分号）"
                    )

            align_env_re = re.compile(
                r"\\begin\{(cases|dcases|aligned|align\*?|matrix|pmatrix|bmatrix|vmatrix|array)\}(.*?)\\end\{\1\}",
                flags=re.S,
            )
            for m_env in align_env_re.finditer(raw_no_verb):
                start_line = raw_no_verb[: m_env.start()].count("\n") + 1
                inner = m_env.group(2)
                inner_clean = re.sub(
                    r"\\(?:text|textrm|mathrm|mbox|texttt|textbf|textit)\{(?:[^{}]|\{[^{}]*\})*\}",
                    _preserve_newlines,
                    inner,
                )
                for offset, eline in enumerate(inner_clean.splitlines()):
                    if re.search(r"(?<!\\)(?:\\\\)*\\&", eline):
                        issues.append(
                            f"{rel}:{start_line + offset}: 公式对齐环境 `{m_env.group(1)}` 内检测到误转义 \\&（对齐符应为裸 &）"
                        )

            clean = _strip_tex_nonprose(raw)
            for lno, line in enumerate(clean.splitlines(), 1):
                if re.search(r"(?<!\*)\*\*(?!\s|\*)[^*\n]+?(?<!\s|\*)\*\*(?!\*)", line):
                    issues.append(f"{rel}:{lno}: 检测到裸 Markdown 加粗 **...** -> 应改为 \\textbf{{...}}")
                if re.match(r"^\s*#{1,6}\s+\S", line):
                    issues.append(f"{rel}:{lno}: 检测到 Markdown 标题 #{line.strip()[:40]}")
                if re.search(r"(?<!!)\[[^\]\n]{1,60}\]\(https?://[^)\s]+\)", line):
                    issues.append(f"{rel}:{lno}: 检测到 Markdown 链接 [text](url) -> 应改为 \\href / \\url")
                if "```" in line:
                    issues.append(f"{rel}:{lno}: 检测到 Markdown 代码围栏 ```")
                # 只抓 Markdown 行内代码 `ident_or_file.py`，不误伤 LaTeX 正反引号 ``quote'' 或 `quote'
                m_bt = re.search(r"(?<![`\\])`([A-Za-z0-9_./:-]{2,})`(?!`)", line)
                if m_bt:
                    issues.append(f"{rel}:{lno}: 检测到 Markdown 行内代码 `{m_bt.group(1)}` -> 应改为 \\texttt{{...}}")
                m_ph = placeholder_pat.search(line)
                if m_ph:
                    issues.append(f"{rel}:{lno}: 检测到未清理占位符 `{m_ph.group(0)}`")
        else:
            clean = _strip_typ_nonprose(raw)
            for lno, line in enumerate(clean.splitlines(), 1):
                m_tex = re.search(r"\\(?:textbf|textit|section|subsection|begin|cite|ref|eqref)\s*\{", line)
                if m_tex:
                    issues.append(f"{rel}:{lno}: Typst 源码残留 LaTeX 命令 `{m_tex.group(0)}`")
                m_ph = placeholder_pat.search(line)
                if m_ph:
                    issues.append(f"{rel}:{lno}: 检测到未清理占位符 `{m_ph.group(0)}`")

    if issues:
        return CheckResult(
            "SOURCE-HYGIENE",
            "FAIL",
            f"发现 {len(issues)} 处源码格式泄漏或未清理占位符",
            issues[:30],
        )
    return CheckResult("SOURCE-HYGIENE", "PASS", f"源码卫生通过（核查 {len(targets)} 个文件，0 泄漏/占位）", [])


def _select_source_targets(paper_dir: Path, main_name: str | None) -> tuple[list[Path], str]:
    main_ext = Path(main_name).suffix.lower() if main_name else ""
    tex_files = sorted(p for p in paper_dir.rglob("*.tex") if p.is_file())
    typ_files = sorted(p for p in paper_dir.rglob("*.typ") if p.is_file())
    if main_ext == ".typ":
        return typ_files, "typ"
    if main_ext == ".tex" or tex_files:
        return tex_files, "tex"
    if typ_files:
        return typ_files, "typ"
    return [], "tex"


def _is_backmatter_source(path: Path) -> bool:
    stem = path.stem.lower()
    return stem in {"b_ai_report", "ai_report", "a_code", "code_appendix", "appendix_code"}


def _strip_tex_for_code_leak(raw: str) -> str:
    """剥离注释、代码框、LaTeX 引用/路径/宏命令与数学公式，仅保留自然散文、标题与表单元格文本。"""
    text = re.sub(
        r"\\begin\{(?:lstlisting|verbatim|Verbatim|minted|comment|equation\*?|align\*?|gather\*?|multline\*?)\}.*?\\end\{(?:lstlisting|verbatim|Verbatim|minted|comment|equation\*?|align\*?|gather\*?|multline\*?)\}",
        _preserve_newlines,
        raw,
        flags=re.S,
    )
    text = re.sub(r"\\lstinline(?:\[[^\]]*\])?(?:(.)(.*?)\1|\{[^}]*\})", _preserve_newlines, text, flags=re.S)
    text = re.sub(r"\\verb\*?(.)(.*?)\1", _preserve_newlines, text, flags=re.S)
    text = re.sub(r"(?<!\\)%[^\n]*", "", text)
    # Strip math blocks & inline math
    text = re.sub(r"(?<!\\)\$\$.*?\$\$", _preserve_newlines, text, flags=re.S)
    text = re.sub(r"(?<!\\)\$[^$\n]+\$", " ", text)
    text = re.sub(r"\\\(.*?\\\)", _preserve_newlines, text, flags=re.S)
    text = re.sub(r"\\\[.*?\\\]", _preserve_newlines, text, flags=re.S)
    # Strip commands whose arguments legitimately contain underscores/filenames/keys
    text = re.sub(
        r"\\(?:url|path|texttt|label|ref|eqref|autoref|cref|Cref|pageref|input|include|IfFileExists|InputIfFileExists|lstinputlisting|bibliography|bibliographystyle|ResVal|ResPct|ResSmart|ResPctSmart|ResInt|ResRaw|begin|end)\b(?:\[[^\]]*\])?\{[^}]*\}",
        _preserve_newlines,
        text,
    )
    text = re.sub(r"\\(?:cite|citep|citet|includegraphics)\b(?:\[[^\]]*\])?\{[^}]*\}", _preserve_newlines, text)
    text = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\(?:newcommand|renewcommand|providecommand|newtcolorbox|definecolor)\b[^{\n]*\{[^}]*\}", " ", text)
    text = re.sub(r"\\graphicspath\s*\{(?:\{[^}]+\}\s*)+\}", _preserve_newlines, text)
    text = re.sub(r"\\(?:documentclass|usepackage)\b(?:\[[^\]]*\])?\{[^}]*\}", " ", text)
    return text


def detect_mode(paper_dir: Path, explicit: str = "auto") -> str:
    if explicit and explicit != "auto":
        return explicit.lower()
    manifest = paper_dir.parent.parent / "work" / "run_manifest.yaml"
    if manifest.is_file():
        m = re.search(r"(?m)^\s*mode:\s*[\"']?([A-Za-z0-9_-]+)", _read_text(manifest))
        if m:
            return m.group(1).strip().lower()
    return "competition"


def check_code_leaks(
    paper_dir: Path,
    main_name: str | None = None,
    mode: str = "competition",
    strict: bool = False,
) -> CheckResult:
    """扫描正文、标题与表格中裸露的 snake_case 代码变量名及 4 位无效尾零百分比。"""
    targets, lang = _select_source_targets(paper_dir, main_name)
    if not targets:
        return CheckResult("CODE-LEAK", "PASS", "未发现源码文件，跳过代码腔检查", [])

    snake_re = re.compile(r"(?<![\\A-Za-z0-9])([A-Za-z][A-Za-z0-9]*(?:\\_|_)[A-Za-z0-9]+(?:(?:\\_|_)[A-Za-z0-9]+)*)")
    pct_zero_re = re.compile(r"(?<![0-9])\d+\.\d{2}00\s*(?:\\?%)" if lang == "tex" else r"(?<![0-9])\d+\.\d{2}00\s*%")

    snake_hits: list[str] = []
    pct_hits: list[str] = []

    for path in targets:
        raw = _read_text(path)
        if _is_generated_macro_file(raw) or _is_backmatter_source(path):
            continue
        rel = path.relative_to(paper_dir).as_posix()
        if lang == "tex":
            clean = _strip_tex_for_code_leak(raw)
        else:
            clean = _strip_typ_nonprose(raw)
            clean = re.sub(r"`[^`\n]+`", " ", clean)
            clean = re.sub(r"#(?:image|raw)\([^)]*\)", " ", clean)
            clean = re.sub(r"\$[^$\n]+\$", " ", clean)

        for lno, line in enumerate(clean.splitlines(), 1):
            for m in snake_re.finditer(line):
                tok = m.group(1)
                snake_hits.append(f"{rel}:{lno}: 裸露代码标识 `{tok}`（请改用自然学术名称或数学符号）")
            for m in pct_zero_re.finditer(line):
                pct_hits.append(f"{rel}:{lno}: 4 位尾零百分比 `{m.group(0)}`（建议用 \\ResPctSmart 精简）")

    if snake_hits:
        lvl = "FAIL" if (mode == "o_award" or strict) else "WARN"
        return CheckResult(
            "CODE-LEAK",
            lvl,
            f"发现 {len(snake_hits)} 处疑似代码变量名泄漏" + (f"、{len(pct_hits)} 处尾零百分比" if pct_hits else ""),
            (snake_hits + pct_hits)[:30],
        )
    if pct_hits:
        return CheckResult(
            "CODE-LEAK",
            "WARN",
            f"无代码变量泄漏，但发现 {len(pct_hits)} 处 4 位尾零百分比建议精简",
            pct_hits[:20],
        )
    return CheckResult("CODE-LEAK", "PASS", f"0 处代码变量名泄漏与冗余尾零百分比（核查 {len(targets)} 个源文件）", [])


def audit_compile_log(log_text: str, overfull_pt: float = 10.0, compile_rc: int | None = None) -> CheckResult:
    """解析 LaTeX .log（或编译结果），分级判定 fatal / undefined / Overfull / headheight。"""
    fails: list[str] = []
    warns: list[str] = []

    if compile_rc is not None and compile_rc != 0:
        fails.append(f"编译器返回非零退出码 {compile_rc}")

    for lno, ln in enumerate(log_text.splitlines(), 1):
        s = ln.rstrip()
        if s.startswith("! "):
            fails.append(f"L{lno}: {s}")
        elif "LaTeX Error:" in s:
            fails.append(f"L{lno}: {s.strip()}")
        elif re.search(r"LaTeX Warning:\s*(?:Reference|Citation)\s+.*undefined", s):
            fails.append(f"L{lno}: {s.strip()}")
        elif re.search(r"There were undefined (?:references|citations)", s):
            fails.append(f"L{lno}: {s.strip()}")
        elif "There were multiply-defined labels" in s:
            warns.append(f"L{lno}: {s.strip()}")
        elif "headheight is too small" in s:
            warns.append(f"L{lno}: {s.strip()}")

    overfulls = [float(x) for x in re.findall(r"Overfull \\hbox \(([0-9]+(?:\.[0-9]+)?)pt too wide\)", log_text)]
    max_ov = max(overfulls, default=0.0)
    if overfulls:
        if max_ov > overfull_pt:
            fails.append(
                f"Overfull \\hbox {len(overfulls)} 处超阈值（最大 {max_ov:.2f}pt > {overfull_pt:g}pt）"
            )
        else:
            warns.append(
                f"存在 {len(overfulls)} 处轻微 Overfull \\hbox（最大 {max_ov:.2f}pt <= {overfull_pt:g}pt）"
            )

    if fails:
        return CheckResult(
            "COMPILE-LOG",
            "FAIL",
            f"编译日志发现 {len(fails)} 项阻断问题（含 Overfull/错误/未定义引用）",
            (fails + warns)[:25],
        )
    if warns:
        return CheckResult(
            "COMPILE-LOG",
            "WARN",
            f"编译日志无报错，但有 {len(warns)} 项排版警告",
            warns[:20],
        )
    return CheckResult("COMPILE-LOG", "PASS", "编译日志干净（0 错误、0 未定义引用、0 Overfull \\hbox）", [])


def _extract_pdf_pages_text(pdf_path: Path) -> tuple[int | None, list[str], str]:
    """提取总页数与每页文本列表（优先 pdfinfo + 一次 pdftotext，异常时退回逐页）。"""
    total_pages: int | None = None
    if shutil.which("pdfinfo"):
        pi = subprocess.run(
            ["pdfinfo", str(pdf_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if pi.returncode == 0:
            m = re.search(r"^Pages:\s*(\d+)", pi.stdout, re.M)
            if m:
                total_pages = int(m.group(1))

    if total_pages is None:
        raw_bytes = pdf_path.read_bytes()
        counts = [int(x) for x in re.findall(rb"/Type\s*/Pages\b[^<>]*/Count\s+(\d+)", raw_bytes)]
        if counts:
            total_pages = max(counts)
        else:
            leaf_pages = len(re.findall(rb"/Type\s*/Page(?![A-Za-z])", raw_bytes))
            if leaf_pages:
                total_pages = leaf_pages

    pages: list[str] = []
    if shutil.which("pdftotext"):
        pt = subprocess.run(
            ["pdftotext", str(pdf_path), "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if pt.returncode == 0:
            chunks = pt.stdout.split("\x0c")
            if chunks and not chunks[-1].strip():
                chunks = chunks[:-1]
            if total_pages is None or len(chunks) == total_pages:
                pages = chunks
                total_pages = len(chunks)
            elif total_pages:
                for pno in range(1, total_pages + 1):
                    one = subprocess.run(
                        ["pdftotext", "-f", str(pno), "-l", str(pno), str(pdf_path), "-"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    pages.append(one.stdout if one.returncode == 0 else "")
        return total_pages, pages, "pdftotext"

    return total_pages, pages, "missing_pdftotext"


def _excluded_backmatter_pages(pages_text: list[str], competition: str) -> tuple[int, str]:
    comp = competition.lower()
    if comp in ("mcm", "icm") and pages_text:
        for idx in range(2, len(pages_text)):  # Page 3+
            top_lines = "\n".join([ln.strip() for ln in pages_text[idx].splitlines() if ln.strip()][:12])
            if re.search(
                r"(?im)^\s*(?:Appendix\s+[A-Z0-9]+\s*[:：.\-]?\s*)?(?:Report\s+on\s+Use\s+of\s+AI|AI\s+Use\s+Report)\b",
                top_lines,
            ):
                ai_start = idx + 1
                total = len(pages_text)
                excl = total - ai_start + 1
                return excl, f"，已自动排除第 {ai_start}–{total} 页 Report on Use of AI（{excl} 页）"
    elif comp == "cumcm" and pages_text:
        for idx in range(3, len(pages_text)):  # Page 4+
            top_lines = "\n".join([ln.strip() for ln in pages_text[idx].splitlines() if ln.strip()][:10])
            if re.search(r"^\s*(?:附录\s*[A-Z0-9一二三四]?|AI\s*使用情况说明)", top_lines):
                appx_start = idx + 1
                total = len(pages_text)
                excl = total - appx_start + 1
                return excl, f"，已排除第 {appx_start}–{total} 页附录/AI说明（{excl} 页）"
    return 0, ""


def check_page_limit(
    total_pages: int | None,
    pages_text: list[str],
    competition: str,
    max_pages: int,
) -> CheckResult:
    if max_pages <= 0:
        return CheckResult("PAGE-LIMIT", "PASS", f"总页数 {total_pages or '?'}（custom 模式不限页数）", [])
    if total_pages is None:
        return CheckResult("PAGE-LIMIT", "WARN", "无法获取 PDF 总页数（缺少 pdfinfo/pdftotext）", [])

    excluded, note = _excluded_backmatter_pages(pages_text, competition)
    counted = total_pages - excluded
    if counted > max_pages:
        return CheckResult(
            "PAGE-LIMIT",
            "FAIL",
            f"计分页数超限：{counted} 页 > 上限 {max_pages} 页（PDF 总 {total_pages} 页{note}）",
            [],
        )
    return CheckResult(
        "PAGE-LIMIT",
        "PASS",
        f"页数合规：{counted} 页 <= 上限 {max_pages} 页（PDF 总 {total_pages} 页{note}）",
        [],
    )


def check_summary_overflow(
    pages_text: list[str],
    competition: str,
    summary_max_pages: int,
) -> CheckResult:
    if summary_max_pages <= 0:
        return CheckResult("SUMMARY-OVERFLOW", "PASS", "custom 模式跳过摘要页溢出检查", [])
    if not pages_text:
        return CheckResult("SUMMARY-OVERFLOW", "WARN", "缺少 pdftotext 页面文本，跳过摘要溢出检查", [])

    comp = competition.lower()
    if comp in ("mcm", "icm") and summary_max_pages == 1:
        p1 = pages_text[0] if len(pages_text) >= 1 else ""
        p2 = pages_text[1] if len(pages_text) >= 2 else ""
        p1_clean = [ln.strip() for ln in p1.splitlines() if ln.strip()]
        p2_clean = [ln.strip() for ln in p2.splitlines() if ln.strip()]

        issues: list[str] = []
        if not re.search(r"\bSummary\b", p1, re.I):
            issues.append("第 1 页未检测到 Summary 标题")
        if any(re.match(r"^Keywords?\s*[:：]", ln, re.I) for ln in p2_clean):
            issues.append("第 2 页出现 `Keywords:` —— Summary Sheet 疑似溢出到第 2 页")

        # 去掉第 2 页可能出现的页眉（Team #xxxx / Page 2）后核对首行
        p2_body = [
            ln for ln in p2_clean
            if not re.match(r"^(?:Team\s*#?\d+|Page\s+\d+|\d+)$", ln, re.I)
        ]
        p2_head = p2_body[0] if p2_body else ""
        has_kw_p1 = any(re.match(r"^Keywords?\s*[:：]", ln, re.I) for ln in p1_clean)
        ok_p2_start = bool(
            re.match(r"^(?:Contents|Table\s+of\s+Contents|1(?:\.0)?\s+\S|Introduction\b|Section\s+1\b)", p2_head, re.I)
        )
        if not has_kw_p1 and not ok_p2_start:
            issues.append(f"第 1 页未见 Keywords 且第 2 页首行为 `{p2_head[:60]}`，疑似 Summary Sheet 跨页")

        if issues:
            return CheckResult("SUMMARY-OVERFLOW", "FAIL", "MCM/ICM Summary Sheet 疑似未严格收束在第 1 页", issues)
        return CheckResult("SUMMARY-OVERFLOW", "PASS", f"Summary Sheet 严格收束于第 1 页（第 2 页起始：`{p2_head[:40]}`）", [])

    # CUMCM / 华为杯等摘要 ≤ summary_max_pages
    front_text = "\n".join(pages_text[:summary_max_pages])
    next_page = pages_text[summary_max_pages] if len(pages_text) > summary_max_pages else ""
    next_clean = [ln.strip() for ln in next_page.splitlines() if ln.strip()]
    issues = []
    if "摘要" not in (pages_text[0] if pages_text else ""):
        issues.append("第 1 页未检测到「摘要」")
    if "关键词" not in front_text and "Key words" not in front_text and "Keywords" not in front_text:
        issues.append(f"前 {summary_max_pages} 页未检测到「关键词」")
    if any(re.match(r"^(?:关键词|Keywords?)\s*[:：]", ln, re.I) for ln in next_clean):
        issues.append(f"第 {summary_max_pages + 1} 页出现关键词行，摘要疑似超页")
    if issues:
        return CheckResult("SUMMARY-OVERFLOW", "FAIL", f"摘要未严格收束在前 {summary_max_pages} 页", issues)
    return CheckResult("SUMMARY-OVERFLOW", "PASS", f"摘要与关键词位于前 {summary_max_pages} 页内", [])


def parse_pdffonts_output(stdout: str) -> list[dict[str, str]]:
    """从右向左锚定 emb sub uni obj gen 5 列，稳健解析多词字体类型（CID TrueType / Type 1C）。"""
    rows: list[dict[str, str]] = []
    row_re = re.compile(
        r"^(?P<head>.*?)\s+(?P<emb>yes|no)\s+(?P<sub>yes|no)\s+(?P<uni>yes|no)\s+(?P<obj>\d+)\s+(?P<gen>\d+)\s*$"
    )
    for ln in stdout.splitlines():
        s = ln.rstrip()
        if not s or s.startswith("name ") or s.startswith("----"):
            continue
        m = row_re.match(s)
        if not m:
            continue
        head = m.group("head").strip()
        # encoding 是无空格末段（如 Identity-H / Builtin / Custom / WinAnsi），name 是首段，中间是 type
        hm = re.match(r"^(\S+)\s+(.+?)\s+(\S+)$", head)
        if hm:
            fname, ftype, fenc = hm.group(1), hm.group(2).strip(), hm.group(3)
        else:
            parts = head.split(None, 1)
            fname, ftype, fenc = parts[0], (parts[1] if len(parts) > 1 else ""), ""
        rows.append({
            "name": fname,
            "type": ftype,
            "encoding": fenc,
            "emb": m.group("emb"),
            "sub": m.group("sub"),
            "uni": m.group("uni"),
        })
    return rows


def check_font_embed(pdf_path: Path) -> CheckResult:
    if not shutil.which("pdffonts"):
        return CheckResult("FONT-EMBED", "WARN", "未检测到 pdffonts，跳过 PDF 字体嵌入核查", [])
    res = subprocess.run(
        ["pdffonts", str(pdf_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        return CheckResult("FONT-EMBED", "WARN", f"pdffonts 执行失败（code={res.returncode}）", [res.stderr.strip()])
    rows = parse_pdffonts_output(res.stdout)
    return audit_pdffonts_rows(rows)


def audit_pdffonts_rows(rows: list[dict[str, str]]) -> CheckResult:
    if not rows:
        return CheckResult("FONT-EMBED", "WARN", "pdffonts 未解析出字体表项（纯栅格或空文档）", [])
    bad: list[str] = []
    for r in rows:
        if r["emb"] != "yes":
            bad.append(f"{r['name']} ({r['type']}): emb={r['emb']} 未嵌入")
        if re.search(r"\bType\s*3\b", r["type"], re.I):
            bad.append(f"{r['name']}: 含 Type 3 点阵字体")
    if bad:
        return CheckResult("FONT-EMBED", "FAIL", f"发现 {len(bad)} 项字体嵌入/Type 3 隐患", bad[:20])
    return CheckResult("FONT-EMBED", "PASS", f"全部 {len(rows)} 项字体均已嵌入（0 Type 3 / 0 emb=no）", [])


def _resolve_figure_path(
    ref: str,
    src_file: Path,
    paper_dir: Path,
    graphics_paths: list[str],
    is_typ: bool,
) -> Path | None:
    ref_clean = ref.strip()
    if not ref_clean:
        return None
    candidates: list[Path] = []
    if is_typ:
        if ref_clean.startswith("/"):
            candidates.append(paper_dir / ref_clean.lstrip("/"))
        else:
            candidates.append(src_file.parent / ref_clean)
            candidates.append(paper_dir / ref_clean)
    else:
        candidates.append(paper_dir / ref_clean)
        for gp in graphics_paths:
            candidates.append(paper_dir / gp / ref_clean)
        candidates.append(src_file.parent / ref_clean)

    exts = ("", ".pdf", ".png", ".svg", ".jpg", ".jpeg") if not Path(ref_clean).suffix else ("",)
    for cand in candidates:
        for ext in exts:
            p = Path(str(cand) + ext)
            if p.is_file():
                return p.resolve()
    return None


def check_figures(paper_dir: Path, main_name: str | None = None, min_fig_pt: float = 5.0) -> CheckResult:
    main_ext = Path(main_name).suffix.lower() if main_name else ""
    tex_files = sorted(p for p in paper_dir.rglob("*.tex") if p.is_file())
    typ_files = sorted(p for p in paper_dir.rglob("*.typ") if p.is_file())
    if main_ext == ".typ":
        targets, is_typ = typ_files, True
    elif tex_files:
        targets, is_typ = tex_files, False
    else:
        targets, is_typ = typ_files, True

    graphics_paths: list[str] = []
    if not is_typ:
        for f in targets:
            raw = _read_text(f)
            for gp_blk in re.findall(r"\\graphicspath\s*\{((?:\{[^}]+\}\s*)+)\}", raw):
                graphics_paths.extend(re.findall(r"\{([^}]+)\}", gp_blk))

    refs: list[tuple[Path, str]] = []
    for f in targets:
        raw = _read_text(f)
        if _is_generated_macro_file(raw):
            continue
        clean = _strip_typ_nonprose(raw) if is_typ else re.sub(r"(?<!\\)%[^\n]*", "", raw)
        if is_typ:
            for m in re.finditer(r'#image\(\s*"([^"]+)"', clean):
                refs.append((f, m.group(1)))
        else:
            for m in re.finditer(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", clean):
                refs.append((f, m.group(1)))

    if not refs:
        return CheckResult("FIGURE-AUDIT", "PASS", "源码未引用外部插图", [])

    missing: list[str] = []
    fails: list[str] = []
    warns: list[str] = []
    audited_pdfs: set[Path] = set()
    ok_refs = 0

    for src_f, ref in refs:
        resolved = _resolve_figure_path(ref, src_f, paper_dir, graphics_paths, is_typ=is_typ)
        if resolved is None:
            missing.append(f"{src_f.relative_to(paper_dir).as_posix()}: 缺失插图 `{ref}`")
            continue
        ok_refs += 1
        if resolved.suffix.lower() == ".pdf" and resolved not in audited_pdfs:
            audited_pdfs.add(resolved)
            res = audit_pdf_text.audit_pdf(resolved.read_bytes(), minimum_pt=min_fig_pt)
            if res["below_minimum_count"]:
                fails.append(
                    f"{resolved.name}: 含 {res['below_minimum_count']} 处 < {min_fig_pt:g}pt 小字（最小 {res['minimum_found_pt']}pt）"
                )
            elif res.get("scaling_present"):
                warns.append(f"{resolved.name}: 含缩放矩阵（UNVERIFIED），需核对渲染后字号")

    all_fails = missing + fails
    if all_fails:
        return CheckResult(
            "FIGURE-AUDIT",
            "FAIL",
            f"插图审计失败：{len(missing)} 个缺失文件，{len(fails)} 个 PDF 小字不达标",
            (all_fails + warns)[:25],
        )
    if warns:
        return CheckResult(
            "FIGURE-AUDIT",
            "WARN",
            f"{ok_refs} 处插图文件齐备（{len(audited_pdfs)} 张 PDF 已审计），{len(warns)} 张含缩放告警",
            warns,
        )
    return CheckResult(
        "FIGURE-AUDIT",
        "PASS",
        f"全部 {ok_refs} 处插图文件齐备，{len(audited_pdfs)} 张 PDF 插图字号均 ≥ {min_fig_pt:g}pt",
        [],
    )


def check_paper_depth(
    paper_dir: Path,
    main_name: str | None,
    total_pages: int | None,
    pages_text: list[str],
    competition: str,
    mode: str,
) -> CheckResult:
    """o_award 档深度下限核查：正文页数、编号公式数量与插图数量。"""
    if mode != "o_award":
        return CheckResult("DEPTH-CHECK", "PASS", f"当前档位 {mode}，跳过 o_award 深度下限预警", [])

    targets, lang = _select_source_targets(paper_dir, main_name)
    eq_count = 0
    fig_count = 0
    for path in targets:
        raw = _read_text(path)
        if _is_generated_macro_file(raw) or _is_backmatter_source(path):
            continue
        if lang == "tex":
            clean = re.sub(
                r"\\begin\{(?:lstlisting|verbatim|Verbatim|minted|comment)\}.*?\\end\{(?:lstlisting|verbatim|Verbatim|minted|comment)\}",
                _preserve_newlines,
                raw,
                flags=re.S,
            )
            clean = re.sub(r"(?<!\\)%[^\n]*", "", clean)
            eq_count += len(re.findall(r"\\begin\{(?:equation|align|gather|multline)\}", clean))
            fig_count += len(re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{[^}]+\}", clean))
        else:
            clean = _strip_typ_nonprose(raw)
            eq_count += len(re.findall(r"(?m)^\s*\$\s+[^$]+\s+\$\s*(?:<[A-Za-z0-9_:-]+>)?\s*$", clean))
            fig_count += len(re.findall(r'#image\(\s*"[^"]+"', clean))

    comp = competition.lower()
    if comp in ("mcm", "icm"):
        min_pages, min_eq, min_fig = 12, 4, 4
    elif comp in ("cumcm", "huaweibei"):
        min_pages, min_eq, min_fig = 10, 4, 4
    else:
        min_pages, min_eq, min_fig = 0, 4, 4

    main_pages = 0
    if total_pages is not None:
        excl, _ = _excluded_backmatter_pages(pages_text, competition)
        main_pages = max(0, total_pages - excl)

    warns: list[str] = []
    if min_pages > 0 and main_pages > 0 and main_pages < min_pages:
        warns.append(f"正文页数偏短：{main_pages} 页 < 完整性下限 {min_pages} 页（确认核心分析已展开）")
    if eq_count < min_eq:
        warns.append(f"独立编号公式偏少：{eq_count} 个 < {min_eq} 个（建议将关键方程编号以便引用）")
    if fig_count < min_fig:
        warns.append(f"正文章节插图偏少：{fig_count} 张 < {min_fig} 张（确认关键机制与结果已可视化）")

    summary = f"正文 {main_pages or '?'} 页 | 编号公式 {eq_count} 个 | 插图 {fig_count} 张"
    if warns:
        return CheckResult("DEPTH-CHECK", "WARN", f"完整性检查提示（{summary}）", warns)
    return CheckResult("DEPTH-CHECK", "PASS", f"完整性达标（{summary}）", [])


def check_bibliography(paper_dir: Path, main_name: str | None = None, max_year: int | None = None) -> CheckResult:
    """客观文献审计：引用键双向一致（缺失 FAIL / 未引用 WARN）与年份上限（> max_year FAIL）。"""
    targets, lang = _select_source_targets(paper_dir, main_name)
    if lang != "tex" or not targets:
        return CheckResult("BIB-AUDIT", "PASS", "非 LaTeX 源码，跳过文献引用审计", [])

    cited_keys: set[str] = set()
    defined_entries: list[tuple[str, str, str]] = []  # (key, rel_file, raw_body)
    inferred_year: int | None = max_year

    for path in targets:
        raw = _read_text(path)
        if _is_generated_macro_file(raw):
            continue
        rel = path.relative_to(paper_dir).as_posix()
        clean = re.sub(
            r"\\begin\{(?:lstlisting|verbatim|Verbatim|minted|comment)\}.*?\\end\{(?:lstlisting|verbatim|Verbatim|minted|comment)\}",
            _preserve_newlines,
            raw,
            flags=re.S,
        )
        clean = re.sub(r"(?<!\\)%[^\n]*", "", clean)

        if inferred_year is None:
            m_yr = re.search(r"\\(?:newcommand|renewcommand)\{\\MCMYear\}\{\s*(20\d{2})\s*\}", clean)
            if m_yr:
                inferred_year = int(m_yr.group(1))

        for m in re.finditer(r"\\cite[a-zA-Z*]*\s*(?:\[[^\]]*\]\s*)*\{([^}]+)\}", clean):
            for k in m.group(1).split(","):
                kk = k.strip()
                if kk:
                    cited_keys.add(kk)

        bib_matches = list(re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}", clean))
        for idx, bm in enumerate(bib_matches):
            key = bm.group(1).strip()
            start = bm.end()
            end = bib_matches[idx + 1].start() if idx + 1 < len(bib_matches) else len(clean)
            body = clean[start:end]
            m_endbib = re.search(r"\\end\{thebibliography\}", body)
            if m_endbib:
                body = body[: m_endbib.start()]
            defined_entries.append((key, rel, body))

    # Also support external .bib files inside paper_dir
    for bibp in sorted(p for p in paper_dir.rglob("*.bib") if p.is_file()):
        btxt = _read_text(bibp)
        rel = bibp.relative_to(paper_dir).as_posix()
        b_matches = list(re.finditer(r"@\w+\s*\{\s*([^,\s]+)\s*,", btxt))
        for idx, bm in enumerate(b_matches):
            key = bm.group(1).strip()
            start = bm.end()
            end = b_matches[idx + 1].start() if idx + 1 < len(b_matches) else len(btxt)
            defined_entries.append((key, rel, btxt[start:end]))

    defined_keys = {k for k, _, _ in defined_entries}
    if not cited_keys and not defined_keys:
        return CheckResult("BIB-AUDIT", "PASS", "未检测到显式文献引用（跳过文献审计）", [])

    fails: list[str] = []
    warns: list[str] = []
    missing = sorted(cited_keys - defined_keys)
    unused = sorted(defined_keys - cited_keys)
    if missing:
        fails.append(f"存在 {len(missing)} 个未定义的引用键: {', '.join(missing)}")
    if unused:
        warns.append(f"存在 {len(unused)} 个未在正文引用的文献条目: {', '.join(unused)}")

    if inferred_year is not None:
        for key, rel, body in defined_entries:
            no_urls = re.sub(r"\\url\{[^}]*\}|\\href\{[^}]*\}|https?://\S+", " ", body)
            years = [int(y) for y in re.findall(r"\b(20\d{2})\b", no_urls)]
            future = [y for y in years if y > inferred_year]
            if future:
                fails.append(f"{rel}: `{key}` 含超赛题年份 {max(future)} > {inferred_year}")

    if fails:
        return CheckResult("BIB-AUDIT", "FAIL", f"文献审计未通过（缺失={len(missing)}, 未引={len(unused)}）", fails + warns)
    if warns:
        return CheckResult("BIB-AUDIT", "WARN", f"文献引用完整（{len(cited_keys)} 项），存在未引用条目", warns)
    yr_note = f"，年份 <= {inferred_year}" if inferred_year is not None else ""
    return CheckResult("BIB-AUDIT", "PASS", f"文献双向一致（{len(cited_keys)} 引 / {len(defined_keys)} 条目，0 缺失 / 0 未引{yr_note}）", [])


def check_style_advisory(paper_dir: Path, main_name: str | None = None) -> CheckResult:
    """柔和提示（仅 WARN 不阻断）：检测内部工程/配色词汇、自我表扬/过度声称、统计术语误用、超长标题与占位队号（v4.6.0）。"""
    targets, lang = _select_source_targets(paper_dir, main_name)
    if not targets:
        return CheckResult("STYLE-ADVISORY", "PASS", "未发现源码文件，跳过文风提示", [])

    eng_re = re.compile(
        r"\b(Morandi|terracotta|mono_slate|mono_sage|mono_indigo|mono_sand|Nano\s+Banana|Code-to-Academic|Safety\s+Standards|HTML\s+Composite|machine\s+precision|\d+\s*DPI)\b",
        re.I,
    )
    adverb_re = re.compile(r"\b(crucially|seamlessly|cleanly|fundamentally|remarkably|demonstrably|fatally\s+flawed)\b", re.I)
    self_praise_re = re.compile(
        r"(Navigation\s+Map\s+for\s+Judges|\b\d+/\d+\s+PASS\b|\b0\s+FAIL\b|\bhonest\s+residual\b|\bvalidates\s+our\s+physics\b|\bexact\s+(?:\\varepsilon|ε|epsilon)-constraint\b)",
        re.I,
    )

    warns: list[str] = []
    full_prose_parts: list[str] = []
    credible_hits: list[str] = []

    for path in targets:
        raw = _read_text(path)
        if _is_generated_macro_file(raw) or _is_backmatter_source(path):
            continue
        rel = path.relative_to(paper_dir).as_posix()

        # Check title length & placeholder TeamNumber on raw LaTeX definitions
        if lang == "tex":
            m_title = re.search(r"\\(?:newcommand|renewcommand)\{\\PaperTitle\}\{([^}]+)\}", raw)
            if m_title:
                t_txt = re.sub(r"\\[a-zA-Z]+\s*", "", m_title.group(1)).strip()
                t_words = [w for w in re.split(r"\s+", t_txt) if w]
                if len(t_words) > 18 or len(t_txt) > 135:
                    warns.append(f"{rel}: 论文标题偏长（{len(t_words)} 词 / {len(t_txt)} 字符，易折行至 3–4 行），建议精简至 ≤16–18 词（≤2 行）")
            m_team = re.search(r"\\(?:newcommand|renewcommand)\{\\TeamNumber\}\{\s*([^}\s]+)\s*\}", raw)
            if m_team and m_team.group(1).strip() in ("0000", "000000", "2600001", "1234567", "XXXX", "TBD"):
                warns.append(f"{rel}: TeamNumber 仍为模板占位号 `{m_team.group(1).strip()}`，正式提交前请替换为官方控制号")

        clean = _strip_tex_for_code_leak(raw) if lang == "tex" else _strip_typ_nonprose(raw)
        full_prose_parts.append(clean)
        for lno, line in enumerate(clean.splitlines(), 1):
            for m in eng_re.finditer(line):
                warns.append(f"{rel}:{lno}: 内部工程/配色词 `{m.group(0)}` 建议改为纯学术表述")
            for m in adverb_re.finditer(line):
                warns.append(f"{rel}:{lno}: 高频模板副词/绝对词 `{m.group(0)}` 建议精简或用具体数字替代")
            for m in self_praise_re.finditer(line):
                warns.append(f"{rel}:{lno}: 自我表扬/过度声称措辞 `{m.group(0)}` 易引发评委反感，建议改为克制客观陈述")
            if re.search(r"\bcredible\s+(?:interval|band)s?\b", line, re.I):
                credible_hits.append(f"{rel}:{lno}")

    full_prose = "\n".join(full_prose_parts)
    if credible_hits and not re.search(r"\b(Bayes(?:ian)?|posterior|MCMC|Metropolis|Gibbs|Dirichlet)\b", full_prose, re.I):
        warns.append(
            f"{credible_hits[0]}: 非贝叶斯分析中使用了 `credible interval/band`（共 {len(credible_hits)} 处），请改为 `prediction interval` 或 `uncertainty interval`"
        )

    if warns:
        return CheckResult("STYLE-ADVISORY", "WARN", f"发现 {len(warns)} 处文风/术语/工程词提示（仅作建议，不阻断）", warns[:20])
    return CheckResult("STYLE-ADVISORY", "PASS", "未发现明显工程/配色/过度声称/模板副词残留", [])


def detect_competition(paper_dir: Path, pages_text: list[str], explicit: str) -> str:
    if explicit != "auto":
        return explicit.lower()
    manifest = paper_dir.parent.parent / "work" / "run_manifest.yaml"
    if manifest.is_file():
        m = re.search(r"(?m)^\s*competition:\s*[\"']?([A-Za-z0-9_\u4e00-\u9fff-]+)", _read_text(manifest))
        if m:
            val = m.group(1).strip().lower()
            if val in ("mcm", "icm", "cumcm", "huaweibei"):
                return val
            if "国赛" in val:
                return "cumcm"
            if "华为" in val:
                return "huaweibei"
    if pages_text:
        p1 = pages_text[0]
        if re.search(r"\bMCM/ICM\b|Summary\s+Sheet", p1, re.I):
            return "mcm"
        if "摘要" in p1:
            return "cumcm"
    return "mcm"


def resolve_main_and_pdf(paper_dir: Path, main_arg: str, pdf_arg: str) -> tuple[Path | None, Path | None]:
    main_path: Path | None = None
    if main_arg:
        cand = Path(main_arg)
        main_path = cand if cand.is_absolute() else (paper_dir / cand)
    else:
        for name in ("main.tex", "main.typ", "paper.tex", "paper.typ"):
            if (paper_dir / name).is_file():
                main_path = paper_dir / name
                break

    pdf_path: Path | None = None
    if pdf_arg:
        cand = Path(pdf_arg)
        pdf_path = cand if cand.is_absolute() else (paper_dir / cand)
    else:
        candidates = [paper_dir / "paper.pdf"]
        if main_path is not None:
            candidates.append(paper_dir / f"{main_path.stem}.pdf")
        for c in candidates:
            if c.is_file():
                pdf_path = c
                break
        if pdf_path is None:
            pdf_path = candidates[-1]
    return main_path, pdf_path


def run_compile(paper_dir: Path, main_path: Path, clean: bool) -> tuple[int, str]:
    suf = main_path.suffix.lower()
    stem = main_path.stem
    if clean:
        for ext in (".aux", ".log", ".toc", ".out", ".bbl", ".blg"):
            p = paper_dir / f"{stem}{ext}"
            if p.exists():
                p.unlink()
        for aux in paper_dir.glob("sections/*.aux"):
            aux.unlink()

    if suf == ".tex":
        if not shutil.which("xelatex"):
            return 2, "! xelatex not installed"
        cmd = ["xelatex", "-interaction=nonstopmode", "-halt-on-error", main_path.name]
        rc = 0
        for _ in range(2):
            r = subprocess.run(cmd, cwd=paper_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
            rc = r.returncode
            if rc != 0:
                break
        log_file = paper_dir / f"{stem}.log"
        log_text = _read_text(log_file) if log_file.is_file() else (r.stdout + "\n" + r.stderr)
        return rc, log_text

    if suf == ".typ":
        if not shutil.which("typst"):
            return 2, "! typst not installed"
        out_pdf = paper_dir / f"{stem}.pdf"
        r = subprocess.run(
            ["typst", "compile", main_path.name, out_pdf.name],
            cwd=paper_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return r.returncode, r.stderr + "\n" + r.stdout

    return 2, f"! Unsupported main source suffix: {suf}"


def run_qa(
    paper_dir: Path,
    main_name: str = "",
    pdf_path_arg: str = "",
    competition: str = "auto",
    mode: str = "auto",
    strict_code_leak: bool = False,
    max_pages: int | None = None,
    summary_max_pages: int | None = None,
    overfull_pt: float = 10.0,
    min_fig_pt: float = 5.0,
    max_year: int | None = None,
    compile_pdf: bool = False,
    clean: bool = False,
) -> dict[str, Any]:
    main_path, pdf_path = resolve_main_and_pdf(paper_dir, main_name, pdf_path_arg)
    eff_mode = detect_mode(paper_dir, mode)
    checks: list[CheckResult] = []

    # 1. SOURCE-HYGIENE & CODE-LEAK
    checks.append(check_source_hygiene(paper_dir, main_path.name if main_path else None))
    checks.append(
        check_code_leaks(
            paper_dir,
            main_path.name if main_path else None,
            mode=eff_mode,
            strict=strict_code_leak,
        )
    )

    # 2. COMPILE-LOG
    if compile_pdf:
        if main_path is None or not main_path.is_file():
            checks.append(CheckResult("COMPILE-LOG", "FAIL", "请求了 --compile，但未找到主源文件", []))
        else:
            rc, log_text = run_compile(paper_dir, main_path, clean=clean)
            if main_path.suffix.lower() == ".tex":
                checks.append(audit_compile_log(log_text, overfull_pt=overfull_pt, compile_rc=rc))
            else:
                checks.append(
                    CheckResult(
                        "COMPILE-LOG",
                        "PASS" if rc == 0 else "FAIL",
                        "typst 编译成功" if rc == 0 else f"typst 编译失败 (exit={rc})",
                        [] if rc == 0 else log_text.splitlines()[-15:],
                    )
                )
            compiled_pdf = paper_dir / f"{main_path.stem}.pdf"
            if compiled_pdf.is_file():
                if compiled_pdf.name != "paper.pdf":
                    try:
                        shutil.copy2(compiled_pdf, paper_dir / "paper.pdf")
                    except OSError:
                        pass
                if not pdf_path_arg:
                    pdf_path = paper_dir / "paper.pdf" if (paper_dir / "paper.pdf").is_file() else compiled_pdf
    else:
        log_file = (paper_dir / f"{main_path.stem}.log") if main_path else (paper_dir / "main.log")
        if log_file.is_file():
            checks.append(audit_compile_log(_read_text(log_file), overfull_pt=overfull_pt, compile_rc=None))
        elif main_path and main_path.suffix.lower() == ".tex":
            checks.append(CheckResult("COMPILE-LOG", "WARN", f"未找到编译日志 {log_file.name}（可加 --compile）", []))
        else:
            checks.append(CheckResult("COMPILE-LOG", "PASS", "非 LaTeX 源码或未提供 .log，跳过日志扫描", []))

    # 3-5. PDF checks
    total_pages: int | None = None
    pages_text: list[str] = []
    comp = competition.lower() if competition != "auto" else "mcm"
    if pdf_path is None or not pdf_path.is_file():
        checks.append(CheckResult("PAGE-LIMIT", "FAIL", f"未找到输出 PDF: {pdf_path}", []))
        checks.append(CheckResult("SUMMARY-OVERFLOW", "FAIL", f"未找到输出 PDF: {pdf_path}", []))
        checks.append(CheckResult("FONT-EMBED", "FAIL", f"未找到输出 PDF: {pdf_path}", []))
    else:
        total_pages, pages_text, _ = _extract_pdf_pages_text(pdf_path)
        comp = detect_competition(paper_dir, pages_text, competition)
        def_max, def_sum = COMPETITION_DEFAULTS.get(comp, (0, 0))
        eff_max = def_max if max_pages is None else max_pages
        eff_sum = def_sum if summary_max_pages is None else summary_max_pages
        checks.append(check_page_limit(total_pages, pages_text, comp, eff_max))
        checks.append(check_summary_overflow(pages_text, comp, eff_sum))
        checks.append(check_font_embed(pdf_path))

    # 6. FIGURE-AUDIT
    checks.append(check_figures(paper_dir, main_path.name if main_path else None, min_fig_pt=min_fig_pt))

    # 7. DEPTH-CHECK, BIB-AUDIT, APPROVAL-GATE & STYLE-ADVISORY
    mf_cand = paper_dir.resolve().parent.parent / "work" / "run_manifest.yaml"
    if mf_cand.is_file():
        mf_txt = mf_cand.read_text(encoding="utf-8", errors="ignore")
        pending_gates = [
            gid
            for gid in ("S4a_route_selection", "S6b_empirical_cases_approval", "S7b_figure_plan_approval")
            if re.search(rf"id:\s*{gid}\b[\s\S]{{0,220}}?status:\s*pending\b", mf_txt)
        ]
        if pending_gates:
            checks.append(CheckResult("APPROVAL-GATE", "FAIL", f"存在未完成人工审批停顿：{pending_gates}", pending_gates))
        else:
            checks.append(CheckResult("APPROVAL-GATE", "PASS", "S4a/S6b/S7b 人工审定门禁均已闭环", []))
    checks.append(
        check_paper_depth(
            paper_dir,
            main_path.name if main_path else None,
            total_pages=total_pages,
            pages_text=pages_text,
            competition=comp,
            mode=eff_mode,
        )
    )
    checks.append(check_bibliography(paper_dir, main_path.name if main_path else None, max_year=max_year))
    checks.append(check_style_advisory(paper_dir, main_path.name if main_path else None))

    counts = {lvl: sum(1 for c in checks if c.level == lvl) for lvl in ("PASS", "WARN", "FAIL")}
    return {
        "paper_dir": str(paper_dir),
        "main": str(main_path) if main_path else None,
        "pdf": str(pdf_path) if pdf_path else None,
        "mode": eff_mode,
        "counts": counts,
        "ready": counts["FAIL"] == 0,
        "checks": [asdict(c) for c in checks],
    }


def render_markdown(report: dict[str, Any]) -> str:
    c = report["counts"]
    lines = [
        "# 论文终审质量门禁报告 (`paper_qa.py`)",
        "",
        f"- 源码目录：`{report['paper_dir']}`",
        f"- PDF：`{report['pdf']}`",
        f"- 汇总：**{c['PASS']} PASS / {c['WARN']} WARN / {c['FAIL']} FAIL** -> **{'PASS' if report['ready'] else 'FAIL'}**",
        "",
        "| 检查项 | 级别 | 结论 |",
        "|---|---|---|",
    ]
    for item in report["checks"]:
        lines.append(f"| `{item['check_id']}` | **{item['level']}** | {item['message']} |")
    details_sec = [item for item in report["checks"] if item["details"]]
    if details_sec:
        lines += ["", "## 明细"]
        for item in details_sec:
            lines.append(f"\n### {item['check_id']} ({item['level']})")
            for d in item["details"]:
                lines.append(f"- {d}")
    return "\n".join(lines) + "\n"


def self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="paper_qa_test_") as td:
        root = Path(td)

        # 1. SOURCE-HYGIENE: catches **bold**, ## heading, [url](...), `code.py`, TBD; ignores LaTeX ``quotes'' & lstlisting
        hyg_bad = root / "hyg_bad"
        hyg_bad.mkdir()
        (hyg_bad / "main.tex").write_text(
            "% comment with **ignored** and `ignored_code`\n"
            "\\begin{lstlisting}\n**not flagged**\n# not heading\n\\end{lstlisting}\n"
            "We say ``properly quoted'' and `single', and significance ($^*p<0.05$, $^{**}p<0.01$, $^{***}p<0.001$).\n"
            "Bad **markdown $Z_1$ bold** and `leak_var` and TBD.\n"
            "## Leaked Heading\n"
            "See [COMAP](https://www.comap.com) and \\href{https://a.com}{ok}.\n",
            encoding="utf-8",
        )
        r1 = check_source_hygiene(hyg_bad, "main.tex")
        assert r1.level == "FAIL" and len(r1.details) == 5, r1

        (hyg_bad / "main.tex").write_text(
            "Clean LaTeX with ``quotes'', `single', \\texttt{leak_var}, ($^*p<0.05$, $^{**}p<0.01$, $^{***}p<0.001$), and \\textbf{bold}.\n",
            encoding="utf-8",
        )
        assert check_source_hygiene(hyg_bad, "main.tex").level == "PASS"

        # 1b. LaTeX traps: \resizebox{!}{\% & escaped \& inside alignment envs vs valid syntax
        hyg_tex_bad = root / "hyg_tex_bad"
        hyg_tex_bad.mkdir()
        (hyg_tex_bad / "main.tex").write_text(
            "\\resizebox{\\textwidth}{!}{\\%\n"
            "\\begin{tabular}{cc} a & b \\end{tabular}}\n"
            "\\begin{equation}\n"
            "g(v) = \\begin{cases} \\ln v, \\& \\lambda = 0, \\\\\n"
            "v, \\& \\lambda > 0 \\end{cases}\n"
            "\\end{equation}\n",
            encoding="utf-8",
        )
        r1b = check_source_hygiene(hyg_tex_bad, "main.tex")
        assert r1b.level == "FAIL" and len(r1b.details) == 3, r1b

        (hyg_tex_bad / "main.tex").write_text(
            "\\resizebox{\\textwidth}{!}{%\n"
            "\\begin{tabular}{cc} a & b \\end{tabular}}\n"
            "\\begin{equation}\n"
            "\\begin{aligned}\n"
            "g(v) &= \\begin{cases} \\ln v, & \\lambda = 0, \\text{A \\& B} \\\\\\\\\n"
            "v, & \\lambda > 0 \\end{cases} \\\\& z = 1\n"
            "\\end{aligned}\n"
            "\\end{equation}\n",
            encoding="utf-8",
        )
        assert check_source_hygiene(hyg_tex_bad, "main.tex").level == "PASS", check_source_hygiene(hyg_tex_bad, "main.tex")

        # 2. COMPILE-LOG parser
        r_ov_fail = audit_compile_log("Overfull \\hbox (18.5pt too wide) in paragraph\n", overfull_pt=10.0)
        assert r_ov_fail.level == "FAIL", r_ov_fail
        r_ov_warn = audit_compile_log("Overfull \\hbox (4.2pt too wide) in paragraph\n", overfull_pt=10.0)
        assert r_ov_warn.level == "WARN", r_ov_warn
        r_undef = audit_compile_log("LaTeX Warning: Reference `tab:x' on page 3 undefined.\n")
        assert r_undef.level == "FAIL", r_undef
        r_head = audit_compile_log("Package Fancyhdr Warning: \\headheight is too small (12.0pt): make it at least 15.0pt.\n")
        assert r_head.level == "WARN", r_head
        assert audit_compile_log("Output written on main.pdf (2 pages).\n").level == "PASS"

        # 3. pdffonts parser
        sample_fonts = (
            "name                                 type              encoding         emb sub uni object ID\n"
            "------------------------------------ ----------------- ---------------- --- --- --- ---------\n"
            "QVIUWV+TimesNewRomanPS-BoldMT        CID TrueType      Identity-H       yes yes yes      4  0\n"
            "KOOBRH+CMMI10                        Type 1C           Builtin          yes yes yes     12  0\n"
        )
        assert audit_pdffonts_rows(parse_pdffonts_output(sample_fonts)).level == "PASS"
        bad_fonts = sample_fonts + "ABCD+BadFont                         Type 3            Custom           no  no  no      99  0\n"
        assert audit_pdffonts_rows(parse_pdffonts_output(bad_fonts)).level == "FAIL"

        # 4. SUMMARY-OVERFLOW detector
        assert check_summary_overflow(["Summary\n...\nKeywords: A, B", "Contents\n1 Introduction"], "mcm", 1).level == "PASS"
        assert check_summary_overflow(["Summary\n...\nMore text", "Keywords: A, B\nContents"], "mcm", 1).level == "FAIL"

        # 5. PAGE-LIMIT with AI report exclusion
        pages27 = [f"Body p{i}" for i in range(1, 26)] + ["Report on Use of AI\nTool list...", "Section 2..."]
        assert check_page_limit(27, pages27, "mcm", 25).level == "PASS"
        pages28 = [f"Body p{i}" for i in range(1, 27)] + ["Report on Use of AI\nTool list...", "Section 2..."]
        assert check_page_limit(28, pages28, "mcm", 25).level == "FAIL"

        # 5b. CODE-LEAK & DEPTH-CHECK (v4.2)
        leak_dir = root / "leak_test"
        leak_dir.mkdir()
        (leak_dir / "main.tex").write_text(
            "Under S1\\_standby, the metric avg\\_judge\\_z reaches 58.1000\\%.\n"
            "Clean code ref \\texttt{solve\\_q1.py}, macro \\ResVal{Q1.delta_coef}, and math $V_{\\text{cut}}$.\n",
            encoding="utf-8",
        )
        r_leak_warn = check_code_leaks(leak_dir, "main.tex", mode="competition", strict=False)
        assert r_leak_warn.level == "WARN" and len(r_leak_warn.details) == 3, r_leak_warn
        r_leak_fail = check_code_leaks(leak_dir, "main.tex", mode="o_award", strict=False)
        assert r_leak_fail.level == "FAIL" and len(r_leak_fail.details) == 3, r_leak_fail

        (leak_dir / "main.tex").write_text(
            "Under 4G Standby, the average judge score $\\bar{z}^J_i$ reaches 58.1\\%.\n"
            "Appendix script \\texttt{solve\\_q1.py} and $V_{\\text{cut}}$ remain clean.\n",
            encoding="utf-8",
        )
        assert check_code_leaks(leak_dir, "main.tex", mode="o_award").level == "PASS"

        # Depth checks (relaxed completeness floor: 12p/4eq/4fig for MCM)
        assert check_paper_depth(leak_dir, "main.tex", 10, [f"p{i}" for i in range(10)], "mcm", "competition").level == "PASS"
        r_depth_warn = check_paper_depth(leak_dir, "main.tex", 8, [f"p{i}" for i in range(8)], "mcm", "o_award")
        assert r_depth_warn.level == "WARN" and len(r_depth_warn.details) == 3, r_depth_warn

        deep_tex = ["\\documentclass{article}\\begin{document}"]
        for i in range(4):
            deep_tex.append(f"\\begin{{equation}}x_{i}={i}\\end{{equation}}")
        for i in range(4):
            deep_tex.append(f"\\includegraphics{{fig{i}.png}}")
        deep_tex.append("\\end{document}")
        (leak_dir / "main.tex").write_text("\n".join(deep_tex), encoding="utf-8")
        r_depth_ok = check_paper_depth(leak_dir, "main.tex", 15, [f"p{i}" for i in range(15)], "mcm", "o_award")
        assert r_depth_ok.level == "PASS", r_depth_ok

        # 5c. BIB-AUDIT & STYLE-ADVISORY
        bib_dir = root / "bib_test"
        bib_dir.mkdir()
        (bib_dir / "main.tex").write_text(
            "\\newcommand{\\MCMYear}{2024}\n"
            "Strictly convex and exact solution \\cite{RefA,RefBad}.\n"
            "This crucially uses Morandi palette words.\n"
            "\\begin{thebibliography}{2}\n"
            "\\bibitem{RefA} Author A, 2023. \\url{https://doi.org/10.1000/2026.01}\n"
            "\\bibitem{RefUnused} Author B, 2025.\n"
            "\\end{thebibliography}\n",
            encoding="utf-8",
        )
        r_bib_bad = check_bibliography(bib_dir, "main.tex")
        assert r_bib_bad.level == "FAIL" and "RefBad" in " ".join(r_bib_bad.details) and "2025" in " ".join(r_bib_bad.details), r_bib_bad
        r_style = check_style_advisory(bib_dir, "main.tex")
        assert r_style.level == "WARN" and len(r_style.details) == 2, r_style  # Morandi + crucially; ignores strictly/exact

        (bib_dir / "main.tex").write_text(
            "\\newcommand{\\MCMYear}{2024}\n"
            "Strictly convex and exact solution \\cite{RefA}.\n"
            "\\begin{thebibliography}{1}\n"
            "\\bibitem{RefA} Author A, 2023. \\url{https://doi.org/10.1000/2026.01}\n"
            "\\end{thebibliography}\n",
            encoding="utf-8",
        )
        assert check_bibliography(bib_dir, "main.tex").level == "PASS"
        assert check_style_advisory(bib_dir, "main.tex").level == "PASS"

        # 5d. v4.6.0 Overclaim / non-Bayesian credible interval / overlong title / placeholder TeamNumber checks
        v46_dir = root / "v46_style"
        v46_dir.mkdir()
        (v46_dir / "main.tex").write_text(
            "\\newcommand{\\TeamNumber}{2600001}\n"
            "\\newcommand{\\PaperTitle}{An Extremely Long Four-Line Mathematical Modeling Title That Packs Twenty-Five Different Technical Buzzwords Into One Overloaded Sentence}\n"
            "Navigation Map for Judges: 10/10 PASS and Monte Carlo credible interval validates our physics.\n",
            encoding="utf-8",
        )
        r_v46 = check_style_advisory(v46_dir, "main.tex")
        blob_v46 = " ".join(r_v46.details)
        assert r_v46.level == "WARN" and "TeamNumber" in blob_v46 and "标题偏长" in blob_v46 and "credible interval" in blob_v46 and "Navigation Map" in blob_v46, r_v46

        # 6. Live xelatex --compile --clean E2E check when available
        if shutil.which("xelatex"):
            e2e = root / "e2e"
            e2e.mkdir()
            (e2e / "main.tex").write_text(
                r"""\documentclass{article}
\begin{document}
\thispagestyle{empty}
\begin{center}\textbf{2026 MCM/ICM Summary Sheet}\\[0.5em]\textbf{Summary}\end{center}
We model the system quantitatively and present validated improvements.

\noindent\textbf{Keywords:} Optimization; Simulation
\newpage
\tableofcontents
\section{Introduction}
Clean minimal end-to-end test page.
\newpage
\section*{Report on Use of AI}
Used AI tools for proofreading.
\end{document}
""",
                encoding="utf-8",
            )
            rep = run_qa(e2e, main_name="main.tex", competition="mcm", compile_pdf=True, clean=True)
            assert rep["ready"] and (e2e / "paper.pdf").is_file(), rep
            print("[SELF-TEST] PASS 7/7 (including live xelatex --compile --clean E2E & paper.pdf auto-sync)")
        else:
            print("[SELF-TEST] PASS 5/5 + unit checks (xelatex not installed)")
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()

    ap = argparse.ArgumentParser(description="论文源码与编译产物一体化终审门禁")
    ap.add_argument("--paper-dir", default="output/paper", help="论文源码目录（默认 output/paper）")
    ap.add_argument("--main", default="", help="主源码文件名（自动探测 main.tex / main.typ）")
    ap.add_argument("--pdf", default="", help="已编译 PDF 路径（默认 paper.pdf 或 <main>.pdf）")
    ap.add_argument("--competition", default="auto", choices=("auto", "mcm", "icm", "cumcm", "huaweibei", "custom"))
    ap.add_argument(
        "--mode",
        default="auto",
        choices=("auto", "competition", "o_award", "high_assurance", "testbed"),
        help="运行档位（auto 自动读取 work/run_manifest.yaml；o_award 启用 strict CODE-LEAK 与 DEPTH-CHECK）",
    )
    ap.add_argument("--strict-code-leak", action="store_true", help="强制将正文代码变量名泄漏判为 FAIL")
    ap.add_argument("--max-pages", type=int, default=None, help="覆盖页数上限（0 表示不限）")
    ap.add_argument("--summary-max-pages", type=int, default=None, help="覆盖摘要最大页数（0 表示跳过）")
    ap.add_argument("--overfull-pt", type=float, default=10.0, help="Overfull \\hbox FAIL 阈值 pt（默认 10.0）")
    ap.add_argument("--min-fig-pt", type=float, default=5.0, help="PDF 插图最小字号阈值 pt（默认 5.0）")
    ap.add_argument("--max-year", type=int, default=None, help="参考文献允许最大出版年份（默认从 \\MCMYear 推断）")
    ap.add_argument("--compile", action="store_true", help="检查前先执行干净双编译（xelatex / typst）")
    ap.add_argument("--clean", action="store_true", help="配合 --compile 清理旧辅助文件后再编译")
    ap.add_argument("--out", default="", help="可选：输出 Markdown 报告路径")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检")
    args = ap.parse_args()

    paper_dir = Path(args.paper_dir)
    if not paper_dir.is_dir():
        print(f"[错误] 论文目录不存在: {paper_dir}")
        return 2

    rep = run_qa(
        paper_dir=paper_dir,
        main_name=args.main,
        pdf_path_arg=args.pdf,
        competition=args.competition,
        mode=args.mode,
        strict_code_leak=args.strict_code_leak,
        max_pages=args.max_pages,
        summary_max_pages=args.summary_max_pages,
        overfull_pt=args.overfull_pt,
        min_fig_pt=args.min_fig_pt,
        max_year=args.max_year,
        compile_pdf=args.compile,
        clean=args.clean,
    )

    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(render_markdown(rep), encoding="utf-8")

    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        for c in rep["checks"]:
            print(f"[{c['level']}] {c['check_id']}: {c['message']}")
            for d in c["details"][:8]:
                print(f"    - {d}")
            if len(c["details"]) > 8:
                print(f"    ... 等共 {len(c['details'])} 条")
        cnt = rep["counts"]
        print(f"\n汇总：{cnt['PASS']} PASS / {cnt['WARN']} WARN / {cnt['FAIL']} FAIL")

    return 0 if rep["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
