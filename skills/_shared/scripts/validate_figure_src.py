#!/usr/bin/env python3
"""Static preflight for publication-figure Python and R source files.

The validator is intentionally dependency-free. It checks portable source-level
requirements before the selected backend renders the figure; it does not claim
to validate statistics or replace visual inspection.

The rule structure incorporates and refactors ideas from the Apache-2.0
academic-figure-skill QA workflow without retaining its path-bound runners.
"""

from __future__ import annotations

import argparse
import ast
import colorsys
import json
import re
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable


LEVEL_ORDER = {"PASS": 0, "WARN": 1, "FAIL": 2}
PYTHON_SUFFIXES = {".py"}
R_SUFFIXES = {".r", ".rmd", ".qmd"}


@dataclass(frozen=True)
class Finding:
    check_id: str
    level: str
    message: str
    evidence: list[str]

    @property
    def passed(self) -> bool:
        return self.level == "PASS"


def finding(check_id: str, level: str, message: str, evidence: Iterable[str] = ()) -> Finding:
    if level not in LEVEL_ORDER:
        raise ValueError(f"unknown finding level: {level}")
    return Finding(check_id, level, message, list(evidence))


def detect_backend(path: Path, requested: str) -> str:
    if requested != "auto":
        return requested
    suffix = path.suffix.lower()
    if suffix in PYTHON_SUFFIXES:
        return "python"
    if suffix in R_SUFFIXES:
        return "r"
    raise ValueError(f"cannot infer backend from {path.name}; pass --backend python or --backend r")


def regex_hits(patterns: Iterable[str], source: str, flags: int = re.IGNORECASE) -> list[str]:
    hits: list[str] = []
    for pattern in patterns:
        match = re.search(pattern, source, flags)
        if match:
            hits.append(match.group(0).strip())
    return hits


def check_syntax(source: str, backend: str) -> Finding:
    if backend == "python":
        try:
            ast.parse(source)
        except SyntaxError as exc:
            location = f"line {exc.lineno}" if exc.lineno else "unknown line"
            return finding("SOURCE-SYNTAX", "FAIL", f"Python syntax error at {location}: {exc.msg}")
        return finding("SOURCE-SYNTAX", "PASS", "Python source parses successfully")

    pairs = {"(": ")", "[": "]", "{": "}"}
    stack: list[str] = []
    quote: str | None = None
    escaped = False
    for char in source:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = None
            continue
        if char in {'"', "'"}:
            quote = char
        elif char in pairs:
            stack.append(char)
        elif char in pairs.values():
            if not stack or pairs[stack.pop()] != char:
                return finding("SOURCE-SYNTAX", "FAIL", "R source has unbalanced brackets")
    if stack or quote:
        return finding("SOURCE-SYNTAX", "FAIL", "R source has unbalanced brackets or quotes")
    return finding(
        "SOURCE-SYNTAX",
        "WARN",
        "Basic R delimiter check passed; run Rscript parse() when R is available",
    )


# Sans, serif, and CJK serif families are all publication-safe; only the default
# screen fonts (DejaVu) are not. Chinese contest/journal figures use 宋体/Songti.
PUBLICATION_FONT_PATTERNS = (
    r"Arial",
    r"Helvetica",
    r"Liberation Sans",
    r"sans-serif",
    r"base_family\s*=\s*['\"]sans['\"]",
    r"Times New Roman",
    r"Liberation Serif",
    r"\b(?:font\.family|family)\s*[:=]\s*['\"]serif['\"]",
    r"base_family\s*=\s*['\"]serif['\"]",
    r"Songti SC",
    r"STSong",
    r"SimSun",
    r"宋体",
    r"Noto Serif CJK",
    r"Source Han (?:Serif|Sans)",
    r"PingFang SC",
)


def check_font_family(source: str, backend: str) -> Finding:
    families = regex_hits(PUBLICATION_FONT_PATTERNS, source)
    if families:
        return finding(
            "FONT-FAMILY",
            "PASS",
            "A publication-safe font family is configured (sans, serif, or CJK serif)",
            families,
        )
    label = "matplotlib rcParams" if backend == "python" else "ggplot/theme or graphics device"
    return finding(
        "FONT-FAMILY",
        "FAIL",
        f"No explicit publication-safe font family found in {label}; "
        "set font.family/font.serif or base_family (Arial, Helvetica, Times, Songti/宋体 for CJK)",
    )


def explicit_font_sizes(source: str) -> list[float]:
    patterns = [
        r"(?:font\.size|fontsize|labelsize|titlesize|legend\.fontsize)\s*['\"]?\s*[:=]\s*(\d+(?:\.\d+)?)",
        r"base_size\s*=\s*(\d+(?:\.\d+)?)",
        r"element_text\s*\([^)]*?size\s*=\s*(\d+(?:\.\d+)?)",
    ]
    values: list[float] = []
    for pattern in patterns:
        values.extend(float(value) for value in re.findall(pattern, source, re.IGNORECASE | re.DOTALL))
    return values


def check_font_sizes(source: str, _backend: str) -> Finding:
    sizes = explicit_font_sizes(source)
    if not sizes:
        return finding("FONT-SIZE", "WARN", "No explicit text sizes found; verify readability at final physical size")
    minimum = min(sizes)
    if minimum < 5:
        return finding("FONT-SIZE", "FAIL", f"Explicit text size falls below the 5 pt floor: {minimum:g} pt")
    return finding("FONT-SIZE", "PASS", f"All detected text sizes are at least 5 pt (minimum {minimum:g} pt)")


def check_mathtext_glyph_floor(source: str, backend: str) -> Finding:
    if backend != "python":
        return finding("FONT-GLYPH-FLOOR", "PASS", "Python mathtext superscript scaling is not applicable")
    hits = regex_hits([r"\$[^$\n]*[\^_](?:\{[^}]+\}|[^$\s])[^$\n]*\$"], source, flags=0)
    if not hits:
        return finding("FONT-GLYPH-FLOOR", "PASS", "No mathtext superscript/subscript expression detected")
    sizes = explicit_font_sizes(source)
    if not sizes:
        return finding(
            "FONT-GLYPH-FLOOR",
            "WARN",
            "Mathtext superscript/subscript detected without an auditable parent font size; inspect the exported PDF",
            hits,
        )
    # 母字号取「检测到的最大字号」：静态预检看不出这段 mathtext 到底挂在轴标签（8 pt）
    # 还是图例（6.5 pt）上，取最小值会把 $x_d$ 这类正常写法一律误报。
    # 真正的小字由 audit_pdf_text.py 读 PDF Tf 算子逐run核对，这里只兜住「全图都小」的极端。
    minimum_parent = max(sizes)
    estimated_script = minimum_parent * 0.7
    if estimated_script < 5:
        return finding(
            "FONT-GLYPH-FLOOR",
            "WARN",
            f"Mathtext may shrink script glyphs below 5 pt (about {estimated_script:.2f} pt from the largest parent {minimum_parent:g} pt); raise the parent size or audit PDF Tf operators",
            hits,
        )
    return finding(
        "FONT-GLYPH-FLOOR",
        "PASS",
        f"Mathtext scripts stay above the 5 pt floor (about {estimated_script:.2f} pt from the largest parent {minimum_parent:g} pt); confirm with the PDF Tf audit",
        hits,
    )


def literal_legend_labels(source: str, backend: str) -> list[str]:
    if backend == "python":
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        labels: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            call_name = ""
            if isinstance(node.func, ast.Attribute):
                call_name = node.func.attr
            elif isinstance(node.func, ast.Name):
                call_name = node.func.id
            label_calls = {
                "plot",
                "bar",
                "barh",
                "scatter",
                "errorbar",
                "fill_between",
                "hist",
                "axhline",
                "axvline",
                "legend",
            }
            if call_name == "legend" and node.args and isinstance(node.args[0], (ast.List, ast.Tuple)):
                labels.extend(
                    item.value
                    for item in node.args[0].elts
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                )
            for keyword in node.keywords:
                if (
                    call_name in label_calls
                    and keyword.arg == "label"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ):
                    labels.append(keyword.value.value)
                elif call_name == "legend" and keyword.arg == "labels" and isinstance(keyword.value, (ast.List, ast.Tuple)):
                    labels.extend(
                        item.value
                        for item in keyword.value.elts
                        if isinstance(item, ast.Constant) and isinstance(item.value, str)
                    )
        return labels

    labels: list[str] = []
    for content in re.findall(r"labels\s*=\s*c\(([^)]*)\)", source, re.IGNORECASE | re.DOTALL):
        labels.extend(re.findall(r"['\"]([^'\"]+)['\"]", content))
    return labels


def check_legend_label_case(source: str, backend: str) -> Finding:
    labels = [label for label in literal_legend_labels(source, backend) if label and label != "_nolegend_"]
    lower_initial = []
    for label in labels:
        # Latin sentence-case is meaningless for CJK-labelled figures: judge a label
        # only when its first character is a Latin letter, not a later variable name.
        head = re.sub(r"^\s*\+\s*", "", label)
        if not re.match(r"[A-Za-z]", head):
            continue
        if head[0].islower():
            lower_initial.append(label)
    if lower_initial:
        return finding(
            "LEGEND-LABEL-CASE",
            "WARN",
            "Literal legend labels should start with display-style capitalization while preserving canonical model names",
            lower_initial,
        )
    if labels:
        return finding("LEGEND-LABEL-CASE", "PASS", "Detected literal legend labels start with display-style capitalization")
    return finding("LEGEND-LABEL-CASE", "PASS", "No auditable literal legend labels detected")


def check_interpolation_monotonicity(source: str, backend: str) -> Finding:
    if backend != "python" or not re.search(r"\bnp\.interp\s*\(", source):
        return finding("INTERP-MONOTONIC", "PASS", "No NumPy interpolation requiring an increasing x-grid detected")
    guards = regex_hits(
        [
            r"interp_(?:need_dec|monotone|strict)",
            r"np\.diff\s*\([^)]*\)\s*[><]=?\s*0",
            r"np\.argsort\s*\(",
            r"\[\s*::\s*-1\s*\]",
        ],
        source,
    )
    if guards:
        return finding(
            "INTERP-MONOTONIC",
            "PASS",
            "NumPy interpolation has an explicit monotonicity/reordering safeguard",
            guards,
        )
    return finding(
        "INTERP-MONOTONIC",
        "WARN",
        "np.interp requires an increasing xp grid and can silently return plausible wrong values for decreasing curves; assert monotonicity or reverse/sort xp and fp together",
        ["np.interp("],
    )


def check_uncertainty_encoding(source: str, _backend: str) -> Finding:
    stochastic = regex_hits(
        [
            r"\bseed(?:s|_[A-Za-z0-9_]+)?\b",
            r"random_state",
            r"\b(?:cv|cross_validation|validation)_folds?\b",
            r"\bfold_(?:id|index|score|scores|metric|metrics|mean|median)\b",
            r"\bn_folds?\b",
            r"\bn_splits\b",
            r"\b(?:train|test|validation|data|random)_split\b",
        ],
        source,
    )
    summaries = regex_hits([r"\bmedian\b", r"\bmean\b", r"\baverage\b"], source)
    if not stochastic or not summaries:
        return finding("UNCERTAINTY-ENCODING", "PASS", "No stochastic aggregate requiring a variability audit was inferred")
    encodings = regex_hits(
        [
            r"\b(?:xerr|yerr)\s*=",
            r"\.errorbar\s*\(",
            r"\.fill_between\s*\(",
            r"geom_(?:errorbar|ribbon|linerange|pointrange)\s*\(",
        ],
        source,
    )
    if encodings:
        return finding(
            "UNCERTAINTY-ENCODING",
            "PASS",
            "A stochastic aggregate and uncertainty encoding are both present; still verify every comparable panel",
            encodings,
        )
    return finding(
        "UNCERTAINTY-ENCODING",
        "WARN",
        "Seed/fold/split aggregates are present without an obvious error bar or uncertainty band",
        [*stochastic, *summaries],
    )


def check_rotation_anchor(source: str, backend: str) -> Finding:
    if backend != "python":
        return finding("ROTATION-ANCHOR", "PASS", "Matplotlib rotation anchoring is not applicable")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return finding("ROTATION-ANCHOR", "WARN", "Rotation anchoring could not be audited until Python syntax is valid")

    anchored_receivers: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "set_rotation_mode" or not node.args:
            continue
        argument = node.args[0]
        if isinstance(argument, ast.Constant) and argument.value == "anchor":
            anchored_receivers.add(ast.dump(node.func.value, include_attributes=False))

    rotated: list[str] = []
    unanchored: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        line = getattr(node, "lineno", "?")
        rotation_keyword = next((keyword for keyword in node.keywords if keyword.arg == "rotation"), None)
        if rotation_keyword is not None:
            evidence = f"line {line}: rotation=..."
            rotated.append(evidence)
            mode_keyword = next((keyword for keyword in node.keywords if keyword.arg == "rotation_mode"), None)
            anchored = (
                mode_keyword is not None
                and isinstance(mode_keyword.value, ast.Constant)
                and mode_keyword.value.value == "anchor"
            )
            if not anchored:
                unanchored.append(evidence)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "set_rotation":
            evidence = f"line {line}: set_rotation(...)"
            rotated.append(evidence)
            receiver = ast.dump(node.func.value, include_attributes=False)
            if receiver not in anchored_receivers:
                unanchored.append(evidence)

    if not rotated:
        return finding("ROTATION-ANCHOR", "PASS", "No rotated Matplotlib text detected")
    if not unanchored:
        return finding("ROTATION-ANCHOR", "PASS", "Every detected rotated text call uses anchor-based placement", rotated)
    return finding(
        "ROTATION-ANCHOR",
        "WARN",
        "Some rotated text calls lack rotation_mode='anchor' and may cross their intended anchors after rotation",
        unanchored,
    )


def check_annotation_workarounds(source: str, backend: str) -> Finding:
    if backend != "python":
        return finding("ANNOTATION-WORKAROUND", "PASS", "No Matplotlib annotation workaround audit required")
    hits = regex_hits(
        [
            r"(?:LABEL|ANNOTATION)_Y\s*=\s*[-+]?\d+(?:\.\d+)?",
            r"bbox\s*=\s*dict\s*\([^)]*(?:facecolor|fc)\s*=\s*['\"](?:white|#fff(?:fff)?)['\"]",
        ],
        source,
    )
    if hits:
        return finding(
            "ANNOTATION-WORKAROUND",
            "WARN",
            "Hard-coded annotation heights or opaque white text masks can collide with uncertainty or cut visible gaps in curves; position from rendered/data bounds instead",
            hits,
        )
    return finding("ANNOTATION-WORKAROUND", "PASS", "No high-risk hard-coded label height or opaque white text mask detected")


def check_colormaps(source: str, _backend: str) -> Finding:
    hits = regex_hits(
        [
            r"(?:cmap|palette|colormap)\s*=\s*['\"](?:jet|rainbow|hsv)['\"]",
            r"plt\.cm\.(?:jet|rainbow|hsv)\b",
            r"scale_(?:color|fill)_(?:gradientn|distiller)\s*\([^)]*(?:rainbow|jet|hsv)",
            r"\brainbow\s*\(",
        ],
        source,
    )
    if hits:
        return finding("COLOR-MAP", "FAIL", "Rainbow/jet/hsv color mapping is not publication-safe", hits)
    return finding("COLOR-MAP", "PASS", "No rainbow/jet/hsv color mapping detected")


def check_color_harmony(source: str, _backend: str) -> Finding:
    """检查源码是否误用高饱和纯色或高反差多色相混色（v4.4.0 同色系低饱和度门禁）。"""
    mixed_pal_hits = regex_hits(
        [
            r"(?:cmap|palette|colormap)\s*=\s*['\"](?:tab10|Set1|Dark2|Paired|brg|gist_rainbow|nipy_spectral)['\"]",
            r"plt\.cm\.(?:tab10|Set1|Dark2|Paired|brg|gist_rainbow)\b",
        ],
        source,
    )
    hex_codes = sorted({f"#{m.upper()}" for m in re.findall(r"#([0-9a-fA-F]{6})\b", source)})
    garish: list[str] = []
    chromatic_hues: list[tuple[str, float]] = []
    for hx in hex_codes:
        r, g, b = int(hx[1:3], 16) / 255.0, int(hx[3:5], 16) / 255.0, int(hx[5:7], 16) / 255.0
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        h_deg = h * 360.0
        if s > 0.72 and v > 0.50:
            garish.append(f"{hx}(S={s:.2f})")
        if s >= 0.22 and 0.15 <= v <= 0.94:
            chromatic_hues.append((hx, h_deg))

    # 聚类不同色相簇（间隔 > 45° 视作不同色相）
    hue_clusters: list[float] = []
    for _, hd in chromatic_hues:
        if all(min(abs(hd - c) % 360.0, 360.0 - (abs(hd - c) % 360.0)) > 45.0 for c in hue_clusters):
            hue_clusters.append(hd)

    if len(garish) >= 2:
        return finding(
            "COLOR-HARMONY",
            "FAIL",
            "Detected multiple high-saturation garish hex colors; use low-saturation monochromatic themes (plot_style.apply('mono_slate'))",
            garish,
        )
    if len(hue_clusters) >= 3 and (garish or mixed_pal_hits):
        return finding(
            "COLOR-HARMONY",
            "FAIL",
            "High-contrast multi-hue palette mixing violates monochromatic low-saturation aesthetics (1A rule)",
            mixed_pal_hits + [hx for hx, _ in chromatic_hues[:6]],
        )
    if mixed_pal_hits or garish or len(hue_clusters) >= 3:
        ev = mixed_pal_hits + garish + ([f"{len(hue_clusters)} distinct hues"] if len(hue_clusters) >= 3 else [])
        return finding(
            "COLOR-HARMONY",
            "WARN",
            "Detected non-monochromatic or elevated-saturation colors; prefer plot_style mono_slate/mono_sage/mono_indigo/mono_sand (max 1 restrained accent)",
            ev,
        )
    return finding("COLOR-HARMONY", "PASS", "Color choices conform to low-saturation monochromatic harmony")


def check_editable_text(source: str, backend: str) -> Finding:
    if backend == "python":
        has_svg = bool(re.search(r"svg\.fonttype['\"]?\s*[:=]\s*['\"]none['\"]", source, re.IGNORECASE))
        has_pdf = bool(re.search(r"pdf\.fonttype['\"]?\s*[:=]\s*42\b", source, re.IGNORECASE))
        if has_svg and has_pdf:
            return finding("EDITABLE-TEXT", "PASS", "SVG and PDF editable-text settings are configured")
        missing = []
        if not has_svg:
            missing.append("svg.fonttype='none'")
        if not has_pdf:
            missing.append("pdf.fonttype=42")
        return finding("EDITABLE-TEXT", "FAIL", "Missing editable-text settings", missing)

    has_svg = bool(re.search(r"(?:svglite::)?svglite\s*\(", source))
    has_pdf = bool(re.search(r"(?:grDevices::)?cairo_pdf\s*\(", source))
    if has_svg and has_pdf:
        return finding("EDITABLE-TEXT", "PASS", "svglite and cairo_pdf editable-text devices are configured")
    missing = []
    if not has_svg:
        missing.append("svglite")
    if not has_pdf:
        missing.append("cairo_pdf")
    return finding("EDITABLE-TEXT", "FAIL", "Missing preferred editable-vector devices", missing)


def extension_tokens(source: str) -> set[str]:
    """Extensions may be written as `file.svg` or delegated to a shared save(...,
    formats=("png", "svg", "pdf")) helper; both count as configured exports."""
    tokens = {value.lower() for value in re.findall(r"\.([A-Za-z]{3,4})\b", source)}
    tokens |= {value.lower() for value in re.findall(r"['\"]([A-Za-z]{3,4})['\"]", source)}
    return tokens


def check_vector_exports(source: str, _backend: str) -> Finding:
    ext = extension_tokens(source)
    has_svg = bool(re.search(r"\.svg\b|svglite\s*\(|\bsavefig\s*\([^)]*format\s*=\s*['\"]svg", source, re.IGNORECASE)) or "svg" in ext
    has_pdf = bool(re.search(r"\.pdf\b|cairo_pdf\s*\(|\bpdf\s*\(", source, re.IGNORECASE)) or "pdf" in ext
    if has_svg and has_pdf:
        return finding("EXPORT-VECTOR", "PASS", "Both SVG and PDF exports are present")
    missing = [name for name, present in (("SVG", has_svg), ("PDF", has_pdf)) if not present]
    return finding("EXPORT-VECTOR", "FAIL", f"Missing required vector export: {', '.join(missing)}")


def check_raster_exports(source: str, _backend: str) -> Finding:
    ext = extension_tokens(source)
    has_tiff = bool(re.search(r"\.tiff?\b|agg_tiff\s*\(|\btiff\s*\(", source, re.IGNORECASE)) or bool(ext & {"tif", "tiff"})
    has_png = bool(re.search(r"\.png\b|agg_png\s*\(|\bpng\s*\(", source, re.IGNORECASE)) or "png" in ext
    if has_tiff:
        return finding("EXPORT-RASTER", "PASS", "TIFF raster export is present")
    if has_png:
        # A LaTeX/typst paper embeds vector PDF, so PNG + vector is a complete
        # submission set; TIFF is only mandatory on the raster-only journal path.
        has_vector = bool(re.search(r"\.pdf\b|\.svg\b|cairo_pdf\s*\(|svglite\s*\(", source, re.IGNORECASE)) or bool(
            extension_tokens(source) & {"pdf", "svg"}
        )
        if has_vector:
            return finding(
                "EXPORT-RASTER",
                "PASS",
                "PNG raster plus vector PDF/SVG export (paper embeds the vector file); TIFF only required for raster-only submission",
            )
        return finding("EXPORT-RASTER", "WARN", "PNG preview is present but no vector or TIFF submission export was found")
    return finding("EXPORT-RASTER", "FAIL", "No TIFF or PNG raster export found")


def check_resolution(source: str, _backend: str, mode: str = "competition") -> Finding:
    values = [
        int(value)
        for value in re.findall(r"(?:dpi|res)['\"]?\s*[:=]\s*(\d+)", source, re.IGNORECASE)
    ]
    if not values:
        return finding("RASTER-DPI", "WARN", "No explicit raster DPI/resolution found")
    target_dpi = 600 if mode == "journal" else 300
    below_minimum = sorted({value for value in values if value < 300})
    if below_minimum:
        return finding("RASTER-DPI", "FAIL", "Raster resolution below 300 dpi", [str(v) for v in below_minimum])
    if max(values) < target_dpi:
        return finding(
            "RASTER-DPI",
            "WARN",
            f"Raster export meets the 300 dpi floor but not the {target_dpi} dpi {mode} target",
            [str(max(values))],
        )
    return finding(
        "RASTER-DPI",
        "PASS",
        f"A raster export of at least {target_dpi} dpi is configured ({mode} mode)",
        [str(max(values))],
    )


def candidate_widths_mm(source: str, backend: str) -> list[float]:
    widths: list[float] = []
    for value in re.findall(r"(?:fig_)?width_mm\s*[:=]\s*(\d+(?:\.\d+)?)", source, re.IGNORECASE):
        widths.append(float(value))
    if backend == "python":
        for value in re.findall(r"figsize\s*=\s*\(\s*(\d+(?:\.\d+)?)", source, re.IGNORECASE):
            widths.append(float(value) * 25.4)
    else:
        mm_calls = re.findall(
            r"(?:ggsave|agg_tiff|svglite|cairo_pdf)\s*\([^)]*?width\s*=\s*(\d+(?:\.\d+)?)[^)]*?units\s*=\s*['\"]mm['\"]",
            source,
            re.IGNORECASE | re.DOTALL,
        )
        widths.extend(float(value) for value in mm_calls)
    return widths


def check_dimensions(source: str, backend: str) -> Finding:
    widths = candidate_widths_mm(source, backend)
    if not widths:
        return finding("FINAL-WIDTH", "WARN", "No static final width detected; verify the target journal's current specification")
    width = widths[0]
    if abs(width - 89) <= 4 or abs(width - 183) <= 6:
        return finding("FINAL-WIDTH", "PASS", f"Detected width {width:.1f} mm matches a common journal column width")
    return finding(
        "FINAL-WIDTH",
        "WARN",
        f"Detected width {width:.1f} mm is not near the common 89/183 mm defaults; verify the target journal",
    )


def check_sampling(source: str, _backend: str) -> Finding:
    hits = regex_hits(
        [
            r"np\.random\.choice\s*\(",
            r"\.sample\s*\(",
            r"\bsample_n\s*\(",
            r"\bsample_frac\s*\(",
            r"\bslice_sample\s*\(",
        ],
        source,
    )
    if not hits:
        return finding("DATA-SAMPLING", "PASS", "No high-confidence row-sampling operation detected")
    documented = bool(re.search(r"sampling_(?:reason|rationale)|sampling\s+rationale|sample_size|random_state|set\.seed", source, re.IGNORECASE))
    if documented:
        return finding("DATA-SAMPLING", "WARN", "Sampling is present; confirm it is user-requested or scientifically justified and report its effect", hits)
    return finding("DATA-SAMPLING", "WARN", "Potential silent sampling detected; do not reduce data for rendering convenience", hits)


def check_exclusions(source: str, _backend: str) -> Finding:
    hits = regex_hits(
        [r"\.dropna\s*\(", r"\bna\.omit\s*\(", r"\bcomplete\.cases\s*\(", r"drop_na\s*\("],
        source,
    )
    if not hits:
        return finding("DATA-EXCLUSION", "PASS", "No high-confidence missing-data exclusion detected")
    reported = bool(re.search(r"n_before|n_after|before_count|after_count|excluded_count|dropped_count", source, re.IGNORECASE))
    if reported:
        return finding("DATA-EXCLUSION", "PASS", "Missing-data exclusion includes count-tracking markers", hits)
    return finding("DATA-EXCLUSION", "WARN", "Missing-data exclusion found without explicit before/after count tracking", hits)


def check_demo_data(source: str, _backend: str) -> Finding:
    hits = regex_hits(
        [
            r"np\.random\.(?:normal|uniform|rand|randn|poisson)\s*\(",
            r"(?:np\.random\.)?default_rng\s*\(",
            r"\brng\.(?:normal|uniform|poisson|choice)\s*\(",
            r"\b(?:rnorm|runif|rpois)\s*\(",
            r"make_(?:classification|regression|blobs)\s*\(",
        ],
        source,
    )
    if not hits:
        return finding("DEMO-DATA", "PASS", "No obvious simulated-data generator detected")
    isolated = bool(re.search(r"--demo|demo_mode|if\s*\([^)]*demo|if\s+.*demo", source, re.IGNORECASE))
    if isolated:
        return finding("DEMO-DATA", "WARN", "Simulated data is present behind an apparent demo path; keep it out of production runs", hits)
    return finding("DEMO-DATA", "WARN", "Simulated data appears in the plotting source without an explicit demo boundary", hits)


def check_log_guards(source: str, _backend: str) -> Finding:
    log_hits = regex_hits(
        [r"\bnp\.log(?:2|10)?\s*\(", r"\blog(?:2|10)?\s*\(", r"set_[xy]scale\s*\(\s*['\"]log", r"scale_[xy]_log10\s*\("],
        source,
    )
    if not log_hits:
        return finding("LOG-GUARD", "PASS", "No logarithmic transform or axis detected")
    guards = regex_hits(
        [
            r"clip\s*\([^)]*lower\s*=",
            r"pmax\s*\(",
            r"not\s+0\s*<[^\n]{0,80}",
            r"np\.any\s*\([^)]*<=\s*0",
            r"(?:padj|pval|p_value|pvalue)[^\n]{0,50}<=\s*0",
            r"non.?positive",
            r"assert\s+[^\n]*(?:>\s*0|>=\s*[1eE]|<=\s*0)",
            r"raise\s+\w*Error[^\n]{0,60}(?:<=\s*0|positive|non-positive)",
            r"strictly\s+positive|pseudocount|epsilon|eps\b",
        ],
        source,
    )
    if guards:
        return finding("LOG-GUARD", "PASS", "A logarithmic transform/axis and a positivity or pseudocount guard were both detected", guards)
    return finding("LOG-GUARD", "WARN", "Logarithmic operation found without an obvious positivity/pseudocount guard", log_hits)


def check_backend_exclusivity(source: str, backend: str) -> Finding:
    if backend == "python":
        hits = regex_hits([r"\bRscript\b", r"\brpy2\b", r"ggplot2|ComplexHeatmap|patchwork"], source)
    else:
        hits = regex_hits([r"matplotlib|seaborn|plotly|reticulate::py_run"], source)
    if hits:
        return finding("BACKEND-EXCLUSIVE", "WARN", f"Possible cross-backend plotting reference found in {backend} source", hits)
    return finding("BACKEND-EXCLUSIVE", "PASS", f"No obvious cross-backend plotting reference found for {backend}")


# Style-contract checks prove that a journal style is *applied*, not where the
# settings literally sit. Real projects keep the style in one shared module that
# every figure script imports, so the local import is resolved and inlined.
STYLE_CHECK_IDS = frozenset(
    {
        "FONT-FAMILY",
        "FONT-SIZE",
        "FONT-GLYPH-FLOOR",
        "EDITABLE-TEXT",
        "EXPORT-VECTOR",
        "EXPORT-RASTER",
        "RASTER-DPI",
    }
)

STYLE_IMPORT_PATTERNS = {
    "python": (r"^\s*import\s+([A-Za-z_][\w.]*)", r"^\s*from\s+([A-Za-z_][\w.]*)\s+import"),
    "r": (r'\bsource\s*\(\s*["\']([^"\']+?)["\']',),
}
MAX_STYLE_MODULES = 5
MAX_STYLE_MODULE_BYTES = 200_000

STYLE_CONTRACT_FUNCS = frozenset(
    {
        "check_font_family",
        "check_font_sizes",
        "check_mathtext_glyph_floor",
        "check_editable_text",
        "check_vector_exports",
        "check_raster_exports",
        "check_resolution",
    }
)


def style_module_paths(path: Path, source: str, backend: str) -> list[Path]:
    """Return sibling files for the local modules the figure script imports."""
    names: list[str] = []
    for pattern in STYLE_IMPORT_PATTERNS.get(backend, ()):
        for match in re.finditer(pattern, source, re.MULTILINE):
            names.append(match.group(1).strip().lstrip("."))

    suffixes = ("*.py",) if backend == "python" else ("*.r", "*.R")
    found: list[Path] = []
    for name in names:
        if not name or name.startswith(("matplotlib", "numpy", "pandas", "scipy", "seaborn", "ggplot")):
            continue
        stem = Path(name).name
        for suffix in suffixes:
            candidate = path.parent / f"{stem}{suffix[1:]}"
            if candidate.is_file() and candidate != path:
                found.append(candidate)
    seen: list[Path] = []
    for candidate in found:
        if candidate not in seen:
            seen.append(candidate)
    return seen[:MAX_STYLE_MODULES]


def read_style_modules(modules: list[Path]) -> str:
    chunks = []
    for module in modules:
        try:
            if module.stat().st_size > MAX_STYLE_MODULE_BYTES:
                continue
            chunks.append(module.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError):
            continue
    return "\n".join(chunks)


CHECKS: tuple[Callable[[str, str], Finding], ...] = (
    check_syntax,
    check_font_family,
    check_font_sizes,
    check_mathtext_glyph_floor,
    check_legend_label_case,
    check_colormaps,
    check_color_harmony,
    check_editable_text,
    check_vector_exports,
    check_raster_exports,
    check_resolution,
    check_dimensions,
    check_sampling,
    check_exclusions,
    check_demo_data,
    check_log_guards,
    check_interpolation_monotonicity,
    check_uncertainty_encoding,
    check_rotation_anchor,
    check_annotation_workarounds,
    check_backend_exclusivity,
)


def validate_source(
    source: str,
    backend: str,
    style_source: str = "",
    mode: str = "competition",
) -> list[Finding]:
    """Run the static rules; style-contract checks also see imported style modules."""
    combined = source if not style_source else f"{source}\n{style_source}"
    out: list[Finding] = []
    for check in CHECKS:
        src = combined if check.__name__ in STYLE_CONTRACT_FUNCS else source
        if check is check_resolution:
            out.append(check_resolution(src, backend, mode=mode))
        else:
            out.append(check(src, backend))
    return out



def summarize(findings: Iterable[Finding], strict: bool = False) -> dict[str, object]:
    rows = list(findings)
    counts = {level: sum(row.level == level for row in rows) for level in ("PASS", "WARN", "FAIL")}
    ready = counts["FAIL"] == 0 and (not strict or counts["WARN"] == 0)
    return {"ready": ready, "strict": strict, "counts": counts}


def render_text(
    path: Path,
    backend: str,
    findings: list[Finding],
    strict: bool,
    style_modules: Iterable[Path] = (),
) -> str:
    summary = summarize(findings, strict)
    lines = [
        "Nature Figure Static Preflight",
        f"source: {path}",
        f"backend: {backend}",
    ]
    for module in style_modules:
        lines.append(f"style module (inlined for style checks): {module}")
    lines.append("")
    for row in findings:
        lines.append(f"[{row.level}] {row.check_id}: {row.message}")
        for item in row.evidence:
            lines.append(f"  - {item}")
    counts = summary["counts"]
    lines.extend(
        [
            "",
            f"summary: {counts['PASS']} pass, {counts['WARN']} warn, {counts['FAIL']} fail",
            f"verdict: {'READY FOR VISUAL QA' if summary['ready'] else 'FIX BEFORE DELIVERY'}",
            "note: static preflight does not validate statistics, source-data truth, or rendered appearance",
        ]
    )
    return "\n".join(lines)


def run_self_tests() -> None:
    good_python = '''
import matplotlib as mpl
import matplotlib.pyplot as plt
mpl.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica"],
    "font.size": 7,
    "svg.fonttype": "none",
    "pdf.fonttype": 42,
})
width_mm = 183
values = values[values > 0]
fig, ax = plt.subplots(figsize=(width_mm / 25.4, 120 / 25.4))
ax.set_yscale("log")
fig.savefig("figure.svg", bbox_inches="tight")
fig.savefig("figure.pdf", bbox_inches="tight")
fig.savefig("figure.tiff", dpi=600, bbox_inches="tight")
'''
    good_r = '''
library(ggplot2)
width_mm <- 183
p <- ggplot(df, aes(x, y)) + theme_classic(base_size = 7, base_family = "Arial")
svglite::svglite("figure.svg", width = width_mm / 25.4, height = 4)
print(p)
dev.off()
grDevices::cairo_pdf("figure.pdf", width = width_mm / 25.4, height = 4, family = "Arial")
print(p)
dev.off()
ragg::agg_tiff("figure.tiff", width = width_mm / 25.4, height = 4, units = "in", res = 600)
print(p)
dev.off()
'''
    bad_python = '''
import numpy as np
import matplotlib.pyplot as plt
x = np.random.normal(size=100)
x = np.random.choice(x, 12)
fig, ax = plt.subplots(figsize=(4, 3))
ax.scatter(x, np.log(x), c=x, cmap="jet")
ax.tick_params(labelsize=4)
fig.savefig("figure.png", dpi=72)
'''
    risky_rendered_python = good_python + '''
seed_values = np.median(seed_scores, axis=0)
equivalent_n = np.interp(target_error, errors_decreasing, sample_counts)
ax.plot(x, seed_values, label="+ semantic guidance")
ax.text(0.5, 0.5, "$R^2$", fontsize=7, rotation=45,
        bbox=dict(facecolor="white", edgecolor="none"))
LABEL_Y = 96.4
'''

    good_py_findings = validate_source(good_python, "python")
    good_py_failures = [row for row in good_py_findings if row.level == "FAIL"]
    assert not good_py_failures, good_py_failures

    garish_python = good_python + '\nCOLORS = ["#FF0000", "#00DD00", "#9900FF"]\n'
    garish_map = {row.check_id: row for row in validate_source(garish_python, "python")}
    assert garish_map["COLOR-HARMONY"].level == "FAIL", garish_map["COLOR-HARMONY"]

    mono_python = good_python + '\nCOLORS = ["#1F3B5C", "#3D6285", "#678AA8", "#8F6E5D"]\n'
    mono_map = {row.check_id: row for row in validate_source(mono_python, "python")}
    assert mono_map["COLOR-HARMONY"].level == "PASS", mono_map["COLOR-HARMONY"]

    good_r_findings = validate_source(good_r, "r")
    good_r_failures = [row for row in good_r_findings if row.level == "FAIL"]
    assert not good_r_failures, good_r_failures

    bad = {row.check_id: row for row in validate_source(bad_python, "python")}
    for check_id in ("FONT-FAMILY", "FONT-SIZE", "COLOR-MAP", "EDITABLE-TEXT", "EXPORT-VECTOR", "RASTER-DPI"):
        assert bad[check_id].level == "FAIL", (check_id, bad[check_id])
    for check_id in ("DATA-SAMPLING", "DEMO-DATA", "LOG-GUARD"):
        assert bad[check_id].level == "WARN", (check_id, bad[check_id])

    delegated_python = """import matplotlib.pyplot as plt
from figstyle import jload, save, use_journal_style
import pandas as pd

df = jload("tables/example.csv")
use_journal_style()
fig, ax = plt.subplots(figsize=(7.2, 4.6))
ax.plot(df["x"], df["y"], lw=1.2, marker="o", ms=3.5)
ax.set_xlabel("Treatment dose (mg/kg)")
ax.set_ylabel("Response fraction")
save(fig, "figures/example")
"""
    delegated_style = """import matplotlib as mpl

def use_journal_style():
    mpl.rcParams.update({
        "font.family": "sans-serif",
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
    })

def save(fig, stem):
    fig.savefig(f"{stem}.png", dpi=600)
    fig.savefig(f"{stem}.svg")
    fig.savefig(f"{stem}.pdf")
"""
    delegated = {
        row.check_id: row
        for row in validate_source(delegated_python, "python", style_source=delegated_style)
    }
    for check_id in ("FONT-FAMILY", "EDITABLE-TEXT", "EXPORT-VECTOR", "EXPORT-RASTER", "RASTER-DPI"):
        assert delegated[check_id].level in ("PASS", "WARN"), (check_id, delegated[check_id])
    serif_cjk_python = """
import matplotlib.pyplot as plt
plt.rcParams["font.family"] = "serif"
plt.rcParams["font.serif"] = ["Songti SC", "Times New Roman"]
fig, ax = plt.subplots(figsize=(7.2, 4.6))
ax.plot([1, 2], [3, 4])
ax.legend(["\u4e24\u53e3\u5f84\u76f8\u7b49\uff08y = x\uff09", "Pareto frontier"])
for ext in ("png", "svg", "pdf"):
    fig.savefig(f"figure.{ext}", dpi=600)
"""
    serif_cjk = {row.check_id: row for row in validate_source(serif_cjk_python, "python")}
    assert serif_cjk["FONT-FAMILY"].level == "PASS", serif_cjk["FONT-FAMILY"]
    assert serif_cjk["EXPORT-VECTOR"].level == "PASS", serif_cjk["EXPORT-VECTOR"]
    assert serif_cjk["EXPORT-RASTER"].level in ("PASS", "WARN"), serif_cjk["EXPORT-RASTER"]
    assert serif_cjk["LEGEND-LABEL-CASE"].level == "PASS", serif_cjk["LEGEND-LABEL-CASE"]
    latin_case = {
        row.check_id: row
        for row in validate_source(
            serif_cjk_python.replace('"Pareto frontier"', '"pareto frontier"'), "python"
        )
    }
    assert latin_case["LEGEND-LABEL-CASE"].level == "WARN", latin_case["LEGEND-LABEL-CASE"]

    # The same figure script alone must still fail: inlining is scoped, not global.
    alone = {row.check_id: row for row in validate_source(delegated_python, "python")}
    assert alone["EDITABLE-TEXT"].level == "FAIL", alone["EDITABLE-TEXT"]
    assert alone["EXPORT-VECTOR"].level == "FAIL", alone["EXPORT-VECTOR"]
    module_dir = Path(tempfile.mkdtemp(prefix="validate-figure-src-"))
    (module_dir / "figstyle.py").write_text(delegated_style, encoding="utf-8")
    (module_dir / "fig_example.py").write_text(delegated_python, encoding="utf-8")
    discovered = style_module_paths(
        module_dir / "fig_example.py", delegated_python, "python"
    )
    assert [m.name for m in discovered] == ["figstyle.py"], discovered

    tiny_mathtext_python = good_python.replace('base_size = 7', 'base_size = 9') + """
ax.set_xlabel(r"Concentration $c_i$")
ax.tick_params(labelsize=5.0)
mpl.rcParams["font.size"] = 6.0
"""
    tiny = {row.check_id: row for row in validate_source(tiny_mathtext_python, "python")}
    assert tiny["FONT-GLYPH-FLOOR"].level == "WARN", tiny["FONT-GLYPH-FLOOR"]
    normal_mathtext = (
        tiny_mathtext_python.replace('"font.size": 7,', '"font.size": 9,')
        .replace("labelsize=5.0", "labelsize=7.5")
        .replace('mpl.rcParams["font.size"] = 6.0', 'mpl.rcParams["font.size"] = 8.0')
    )
    assert {r.check_id: r for r in validate_source(normal_mathtext, "python")}[
        "FONT-GLYPH-FLOOR"
    ].level == "PASS", normal_mathtext

    risky = {row.check_id: row for row in validate_source(risky_rendered_python, "python")}
    for check_id in (
        "FONT-GLYPH-FLOOR",
        "LEGEND-LABEL-CASE",
        "INTERP-MONOTONIC",
        "UNCERTAINTY-ENCODING",
        "ROTATION-ANCHOR",
        "ANNOTATION-WORKAROUND",
    ):
        assert risky[check_id].level == "WARN", (check_id, risky[check_id])

    dpi300_python = good_python.replace("dpi=600", "dpi=300")
    dpi150_python = good_python.replace("dpi=600", "dpi=150")
    r300_comp = {row.check_id: row for row in validate_source(dpi300_python, "python", mode="competition")}
    r300_jour = {row.check_id: row for row in validate_source(dpi300_python, "python", mode="journal")}
    r600_comp = {row.check_id: row for row in validate_source(good_python, "python", mode="competition")}
    r600_jour = {row.check_id: row for row in validate_source(good_python, "python", mode="journal")}
    r150_comp = {row.check_id: row for row in validate_source(dpi150_python, "python", mode="competition")}
    r150_jour = {row.check_id: row for row in validate_source(dpi150_python, "python", mode="journal")}
    assert r300_comp["RASTER-DPI"].level == "PASS", r300_comp["RASTER-DPI"]
    assert r300_jour["RASTER-DPI"].level == "WARN", r300_jour["RASTER-DPI"]
    assert r600_comp["RASTER-DPI"].level == "PASS", r600_comp["RASTER-DPI"]
    assert r600_jour["RASTER-DPI"].level == "PASS", r600_jour["RASTER-DPI"]
    assert r150_comp["RASTER-DPI"].level == "FAIL", r150_comp["RASTER-DPI"]
    assert r150_jour["RASTER-DPI"].level == "FAIL", r150_jour["RASTER-DPI"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, help="Python or R plotting source")
    parser.add_argument("--backend", choices=("auto", "python", "r"), default="auto")
    parser.add_argument(
        "--mode",
        choices=("competition", "journal"),
        default="competition",
        help="DPI threshold profile: competition (300 dpi default) or journal (600 dpi)",
    )
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--strict", action="store_true", help="treat warnings as not ready")
    parser.add_argument("--self-test", action="store_true", help="run dependency-free validator tests")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.self_test:
        run_self_tests()
        print("validate_figure.py self-test: PASS")
        return 0
    if args.source is None:
        build_parser().error("source is required unless --self-test is used")
    if not args.source.is_file():
        print(f"error: source file not found: {args.source}", file=sys.stderr)
        return 2
    try:
        backend = detect_backend(args.source, args.backend)
        source = args.source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    style_modules = style_module_paths(args.source, source, backend)
    style_source = read_style_modules(style_modules)
    findings = validate_source(source, backend, style_source, mode=args.mode)
    summary = summarize(findings, args.strict)
    if args.json:
        payload = {
            "source": str(args.source),
            "backend": backend,
            "mode": args.mode,
            "style_modules": [str(module) for module in style_modules],
            "summary": summary,
            "findings": [asdict(row) for row in findings],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_text(args.source, backend, findings, args.strict, style_modules))
    return 0 if summary["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
