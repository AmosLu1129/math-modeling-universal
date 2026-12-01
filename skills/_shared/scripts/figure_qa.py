#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图表自检工具（math-figures 配套）。

三件事：
1. render_preview(fig, out, dpi=150)            —— 把画好的 Figure 渲染成 PNG 预览
2. audit_figure(fig, out_png=None)              —— 绘制时捕获 matplotlib 缺字/渲染警告，返回问题列表
3. check_files(paths, min_dpi=300)              —— 检查已导出文件：格式/DPI/非空/禁用 JPEG（原生展开通配符与目录）
4. generate_accessibility_previews(paths, ...)   —— 导出 _*_grayscale.png 与 _*_deuteranopia.png 灰度/色盲自检图

用法（在绘图脚本末尾）：
    import sys; sys.path.insert(0, "<本文件所在目录>")
    import figure_qa as fq

    fq.render_preview(fig, "work/figures/_preview.png")
    issues = fq.audit_figure(fig)
    fq.report(issues)

检查已导出文件：
    python figure_qa.py check "work/figures/*.png" --min-dpi 300
    python figure_qa.py check work/figures/ --min-dpi 300
    python figure_qa.py access work/figures/
    python figure_qa.py --self-test

需要环境：matplotlib；PNG DPI 与灰度/色盲模拟需要 Pillow + numpy。
"""

from __future__ import annotations

import argparse
import glob
import os
import sys
import tempfile
import warnings

import matplotlib

IMAGE_EXTS = {".png", ".svg", ".pdf", ".jpg", ".jpeg", ".tif", ".tiff"}


def render_preview(fig, out: str, dpi: int = 150) -> str:
    """把 Figure 渲染成 PNG 预览（供 AI 读图复核）。"""
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    fig.savefig(out, dpi=dpi, bbox_inches="tight")
    return out


def audit_figure(fig, out_png: str | None = None) -> list[tuple[str, str]]:
    """绘制时捕获缺字/字体/渲染警告，返回 [(级别, 说明), ...]。

    级别：FAIL（必须修）/ WARN（建议确认）。缺字（Glyph missing）判 FAIL。
    """
    issues: list[tuple[str, str]] = []
    with warnings.catch_warnings(record=True) as wlist:
        warnings.simplefilter("always")
        try:
            fig.canvas.draw()
            if out_png:
                render_preview(fig, out_png)
        except Exception as exc:  # noqa: BLE001
            issues.append(("FAIL", f"渲染异常：{exc}"))
    for w in wlist:
        msg = str(w.message)
        low = msg.lower()
        if "glyph" in low or "missing" in low or "font" in low or "cmap" in low:
            issues.append(("FAIL", f"缺字/字体/色图问题：{msg[:180]}"))
        else:
            issues.append(("WARN", f"matplotlib 警告：{msg[:180]}"))
    return issues


def _check_png(path: str, min_dpi: int) -> tuple[str, str, str]:
    try:
        from PIL import Image
    except ImportError:
        return (path, "WARN", "未安装 Pillow，跳过 DPI 检查")
    try:
        with Image.open(path) as im:
            dpi = round(im.info.get("dpi", (72, 72))[0])
        if dpi < min_dpi:
            return (path, "FAIL", f"DPI 不足：{dpi} < {min_dpi}")
        return (path, "PASS", f"DPI={dpi}")
    except Exception as exc:  # noqa: BLE001
        return (path, "FAIL", f"无法读取 PNG：{exc}")


def expand_paths(raw_paths: list[str]) -> list[str]:
    """在 Python 内部展开通配符（适配 Windows PowerShell 不自动展开 `*`）与目录。"""
    expanded: list[str] = []
    seen: set[str] = set()

    def add(item: str) -> None:
        if item not in seen:
            seen.add(item)
            expanded.append(item)

    for raw in raw_paths:
        if glob.has_magic(raw):
            matches = sorted(glob.glob(raw, recursive=True))
            files = [m for m in matches if os.path.isfile(m)]
            if files:
                for m in files:
                    add(m)
                continue
            dirs = [m for m in matches if os.path.isdir(m)]
            if dirs:
                for d in dirs:
                    for fn in sorted(os.listdir(d)):
                        fp = os.path.join(d, fn)
                        if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in IMAGE_EXTS:
                            add(fp)
                continue
            # 未匹配到任何文件：保留原模式串以便 check_files 显式报 FAIL
            add(raw)
        elif os.path.isdir(raw):
            hits = [
                os.path.join(raw, fn)
                for fn in sorted(os.listdir(raw))
                if os.path.isfile(os.path.join(raw, fn))
                and os.path.splitext(fn)[1].lower() in IMAGE_EXTS
            ]
            if hits:
                for h in hits:
                    add(h)
            else:
                add(raw)
        else:
            add(raw)
    return expanded


def check_files(paths: list[str], min_dpi: int = 300) -> list[tuple[str, str, str]]:
    """检查已导出图文件：存在性、格式、DPI、非空。返回 [(路径, 级别, 说明)]。"""
    results: list[tuple[str, str, str]] = []
    expanded = expand_paths(paths)
    skipped_preview = False
    for p in expanded:
        if os.path.basename(p).startswith("_"):
            skipped_preview = True
            continue  # 内部预览图（_preview.png）不参与正式检查
        if not os.path.exists(p):
            reason = "未匹配到文件" if glob.has_magic(p) else "文件不存在"
            results.append((p, "FAIL", reason))
            continue
        if os.path.isdir(p):
            results.append((p, "WARN", "目录内未发现图文件"))
            continue
        ext = os.path.splitext(p)[1].lower()
        if ext in (".jpg", ".jpeg"):
            results.append((p, "FAIL", "数据图禁用 JPEG"))
            continue
        if os.path.getsize(p) == 0:
            results.append((p, "FAIL", "空文件"))
            continue
        if ext == ".png":
            results.append(_check_png(p, min_dpi))
        elif ext == ".svg":
            with open(p, encoding="utf-8", errors="ignore") as fh:
                content = fh.read(200_000)
            if "data:image" in content and "base64" in content:
                results.append((p, "WARN", "SVG 内嵌 base64 位图，破坏矢量优势"))
            else:
                results.append((p, "PASS", "SVG 未发现内嵌位图"))
        elif ext == ".pdf":
            with open(p, "rb") as fh:
                head = fh.read(8)
            if head.startswith(b"%PDF"):
                results.append((p, "PASS", "PDF 文件头正常"))
            else:
                results.append((p, "FAIL", "PDF 文件头异常（缺少 %PDF 头）"))
        else:
            results.append((p, "WARN", f"未识别格式 {ext}（数据图优先 PDF/SVG/PNG）"))
    if not results and skipped_preview:
        results.append(("<input>", "WARN", "未发现正式图文件（已跳过下划线前缀预览图）"))
    return results


def _srgb_to_linear(arr: "np.ndarray") -> "np.ndarray":
    import numpy as np

    return np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(arr: "np.ndarray") -> "np.ndarray":
    import numpy as np

    arr = np.clip(arr, 0.0, 1.0)
    return np.where(arr <= 0.0031308, arr * 12.92, 1.055 * (arr ** (1.0 / 2.4)) - 0.055)


def generate_accessibility_previews(
    paths: list[str], out_dir: str | None = None
) -> list[tuple[str, str, str]]:
    """为正式 PNG 图生成 `_<stem>_grayscale.png` 与 `_<stem>_deuteranopia.png` 自检预览。"""
    try:
        import numpy as np
        from PIL import Image
    except ImportError as exc:
        return [("<env>", "FAIL", f"缺少 Pillow/numpy 依赖，无法生成无障碍预览：{exc}")]

    deut_mat = np.array(
        [
            [0.367322, 0.860646, -0.227968],
            [0.280085, 0.672501, 0.047413],
            [-0.011820, 0.042940, 0.968881],
        ],
        dtype=np.float32,
    )

    results: list[tuple[str, str, str]] = []
    expanded = expand_paths(paths)
    for p in expanded:
        base = os.path.basename(p)
        if base.startswith("_") or not os.path.isfile(p):
            continue
        if os.path.splitext(p)[1].lower() != ".png":
            continue
        dest_dir = os.path.abspath(out_dir) if out_dir else os.path.dirname(os.path.abspath(p))
        os.makedirs(dest_dir, exist_ok=True)
        stem = os.path.splitext(base)[0]

        with Image.open(p) as im:
            rgb = im.convert("RGB")
            arr = np.asarray(rgb, dtype=np.float32) / 255.0

        # Rec.709 luminance grayscale
        lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
        gray_u8 = np.clip(np.round(np.stack([lum, lum, lum], axis=2) * 255.0), 0, 255).astype(np.uint8)
        gray_p = os.path.join(dest_dir, f"_{stem}_grayscale.png")
        Image.fromarray(gray_u8, mode="RGB").save(gray_p, format="PNG")

        # Viénot/Machado linear-RGB deuteranopia simulation
        lin = _srgb_to_linear(arr)
        deut_lin = lin @ deut_mat.T
        deut_srgb = _linear_to_srgb(deut_lin)
        deut_u8 = np.clip(np.round(deut_srgb * 255.0), 0, 255).astype(np.uint8)
        deut_p = os.path.join(dest_dir, f"_{stem}_deuteranopia.png")
        Image.fromarray(deut_u8, mode="RGB").save(deut_p, format="PNG")

        results.append((p, "PASS", f"生成预览: {os.path.basename(gray_p)}, {os.path.basename(deut_p)}"))

    if not results:
        results.append(("<input>", "WARN", "未发现需要生成灰度/色盲预览的非下划线 .png 文件"))
    return results


def check_color_harmony_images(
    paths: list[str],
    max_garish_fail: float = 0.08,
    max_garish_warn: float = 0.03,
) -> list[tuple[str, str, str]]:
    """像素级同色系低饱和度配色和谐审计（v4.4.0 1A 规则：拦截刺眼高饱和与高反差多色相混色）。"""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return [("<env>", "WARN", "未安装 Pillow/numpy，跳过像素级配色和谐检查")]

    results: list[tuple[str, str, str]] = []
    for p in expand_paths(paths):
        if os.path.basename(p).startswith("_") or not os.path.isfile(p):
            continue
        if os.path.splitext(p)[1].lower() != ".png":
            continue
        with Image.open(p) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0

        # 下采样大图像以保证毫秒级审计
        h, w, _ = rgb.shape
        step = max(1, int(max(h, w) // 400))
        sub = rgb[::step, ::step, :].reshape(-1, 3)

        cmax = sub.max(axis=1)
        cmin = sub.min(axis=1)
        delta = cmax - cmin
        sat = np.where(cmax > 1e-6, delta / np.maximum(cmax, 1e-6), 0.0)
        val = cmax

        # 过滤背景白、近黑文字与中性灰
        chroma_mask = (sat >= 0.16) & (val >= 0.15) & (val <= 0.94)
        n_chroma = int(chroma_mask.sum())
        if n_chroma < 20:
            results.append((p, "PASS", "几乎纯黑白/中性灰阶图，满足低饱和度规范"))
            continue

        c_rgb = sub[chroma_mask]
        c_sat = sat[chroma_mask]
        c_val = val[chroma_mask]
        c_max = cmax[chroma_mask]
        c_del = delta[chroma_mask]

        # 计算 HSV 色相（度）
        r, g, b = c_rgb[:, 0], c_rgb[:, 1], c_rgb[:, 2]
        hue = np.zeros_like(c_max)
        m_r = (c_max == r) & (c_del > 1e-6)
        m_g = (c_max == g) & (c_del > 1e-6) & (~m_r)
        m_b = (c_del > 1e-6) & (~m_r) & (~m_g)
        hue[m_r] = (60.0 * (((g[m_r] - b[m_r]) / c_del[m_r]) % 6.0))
        hue[m_g] = (60.0 * (((b[m_g] - r[m_g]) / c_del[m_g]) + 2.0))
        hue[m_b] = (60.0 * (((r[m_b] - g[m_b]) / c_del[m_b]) + 4.0))

        garish_ratio = float(((c_sat > 0.70) & (c_val > 0.48)).mean())

        # 12 个 30° 色相桶，保留占比 >= 5% 的显著色相并合并相邻桶
        bins = np.floor(hue / 30.0).astype(int) % 12
        counts = np.bincount(bins, minlength=12) / float(n_chroma)
        active = sorted([i for i, frac in enumerate(counts) if frac >= 0.05])
        clusters: list[list[int]] = []
        for b_idx in active:
            if not clusters or b_idx - clusters[-1][-1] > 1:
                clusters.append([b_idx])
            else:
                clusters[-1].append(b_idx)
        # 环形首尾合并（桶 0 与桶 11 相邻）
        if len(clusters) >= 2 and clusters[0][0] == 0 and clusters[-1][-1] == 11:
            clusters[0] = clusters[-1] + clusters[0]
            clusters.pop()

        n_clusters = len(clusters)
        if garish_ratio > max_garish_fail:
            results.append((p, "FAIL", f"高饱和刺眼像素占比 {garish_ratio:.1%} > {max_garish_fail:.0%}（显著色相簇={n_clusters}），请切回 mono_slate 等低饱和同色系"))
        elif n_clusters >= 3:
            results.append((p, "FAIL", f"检测到 {n_clusters} 个分离色相簇（高反差混色，违反 1A 同色系最多 1 点缀规则；高饱和占比 {garish_ratio:.1%}）"))
        elif garish_ratio > max_garish_warn:
            results.append((p, "WARN", f"局部高饱和像素占比 {garish_ratio:.1%}（色相簇={n_clusters}），建议进一步压低饱和度"))
        else:
            results.append((p, "PASS", f"同色系低饱和度达标（色相簇={n_clusters}，高饱和占比={garish_ratio:.1%}）"))

    if not results:
        results.append(("<input>", "WARN", "未发现需要审计的非下划线 .png 文件"))
    return results


def report(issues: list[tuple[str, str]]) -> bool:
    """打印自检结果，全部无 FAIL 返回 True。"""
    if not issues:
        print("[figure_qa] PASS：未发现问题")
        return True
    ok = True
    for level, detail in issues:
        print(f"[figure_qa] {level}: {detail}")
        if level == "FAIL":
            ok = False
    if not ok:
        print("[figure_qa] 存在 FAIL，请修复后重新出图。")
    return ok


def self_test() -> int:
    from PIL import Image

    with tempfile.TemporaryDirectory(prefix="figqa_test_") as td:
        tdir = os.path.abspath(td)
        ok_png = os.path.join(tdir, "fig_ok.png")
        low_png = os.path.join(tdir, "fig_low.png")
        prev_png = os.path.join(tdir, "_preview.png")
        bad_jpg = os.path.join(tdir, "bad.jpg")
        good_pdf = os.path.join(tdir, "good.pdf")
        corrupt_pdf = os.path.join(tdir, "corrupt.pdf")

        Image.new("RGB", (20, 20), "white").save(ok_png, dpi=(300, 300))
        Image.new("RGB", (20, 20), "white").save(low_png, dpi=(72, 72))
        Image.new("RGB", (20, 20), "white").save(prev_png, dpi=(72, 72))
        with open(bad_jpg, "wb") as fh:
            fh.write(b"\xff\xd8\xff\xe0dummy")
        with open(good_pdf, "wb") as fh:
            fh.write(b"%PDF-1.4\n%%EOF\n")
        with open(corrupt_pdf, "wb") as fh:
            fh.write(b"NOT_A_PDF_HEADER")

        # 1. Windows glob "*.png" skips _preview.png, passes 300dpi, fails 72dpi
        r_png = {os.path.basename(p): lvl for p, lvl, _ in check_files([os.path.join(tdir, "*.png")], min_dpi=300)}
        assert r_png == {"fig_ok.png": "PASS", "fig_low.png": "FAIL"}, r_png

        # 2. Unmatched glob must FAIL explicitly
        r_none = check_files([os.path.join(tdir, "*.nope")], min_dpi=300)
        assert len(r_none) == 1 and r_none[0][1] == "FAIL", r_none

        # 3. JPEG disallowed, valid PDF passes, corrupt PDF MUST FAIL (bugfix)
        r_jpg = check_files([bad_jpg], min_dpi=300)
        assert r_jpg[0][1] == "FAIL", r_jpg
        r_pdf_ok = check_files([good_pdf], min_dpi=300)
        assert r_pdf_ok[0][1] == "PASS", r_pdf_ok
        r_pdf_bad = check_files([corrupt_pdf], min_dpi=300)
        assert r_pdf_bad[0][1] == "FAIL", r_pdf_bad

        # 4. Directory path expands cleanly and skips _preview.png
        r_dir = {os.path.basename(p): lvl for p, lvl, _ in check_files([tdir], min_dpi=300)}
        assert r_dir == {
            "fig_ok.png": "PASS",
            "fig_low.png": "FAIL",
            "bad.jpg": "FAIL",
            "good.pdf": "PASS",
            "corrupt.pdf": "FAIL",
        }, r_dir

        # 5. Preview-only glob warns instead of silent empty pass
        r_prev = check_files([os.path.join(tdir, "_*.png")], min_dpi=300)
        assert len(r_prev) == 1 and r_prev[0][1] == "WARN", r_prev

        # 6. Accessibility previews: grayscale & deuteranopia generation (prefixed with _ so check_files skips them)
        import numpy as np

        acc_res = generate_accessibility_previews([ok_png])
        assert len(acc_res) == 1 and acc_res[0][1] == "PASS", acc_res
        gray_p = os.path.join(tdir, "_fig_ok_grayscale.png")
        deut_p = os.path.join(tdir, "_fig_ok_deuteranopia.png")
        assert os.path.isfile(gray_p) and os.path.isfile(deut_p)
        with Image.open(gray_p) as gm:
            assert gm.size == (20, 20)
            g_arr = np.asarray(gm.convert("RGB"))
            assert np.array_equal(g_arr[:, :, 0], g_arr[:, :, 1]) and np.array_equal(g_arr[:, :, 1], g_arr[:, :, 2])
        with Image.open(deut_p) as dm:
            assert dm.size == (20, 20)
        r_dir2 = {os.path.basename(p): lvl for p, lvl, _ in check_files([tdir], min_dpi=300)}
        assert "_fig_ok_grayscale.png" not in r_dir2 and "_fig_ok_deuteranopia.png" not in r_dir2, r_dir2

        # 7. v4.4.0 Pixel-level color harmony audit: mono_slate passes, high-contrast red+green+purple fails
        mono_png = os.path.join(tdir, "fig_mono.png")
        clash_png = os.path.join(tdir, "fig_clash.png")
        m_img = np.full((60, 60, 3), 255, dtype=np.uint8)
        m_img[10:25, 10:50] = (31, 59, 92)    # #1F3B5C
        m_img[28:40, 10:50] = (103, 138, 168) # #678AA8
        m_img[42:52, 10:50] = (143, 110, 93)  # #8F6E5D restrained accent
        Image.fromarray(m_img, mode="RGB").save(mono_png, dpi=(300, 300))

        c_img = np.full((60, 60, 3), 255, dtype=np.uint8)
        c_img[5:20, 5:55] = (230, 20, 20)     # bright red
        c_img[22:38, 5:55] = (20, 210, 40)    # bright green
        c_img[40:55, 5:55] = (140, 30, 220)   # bright purple
        Image.fromarray(c_img, mode="RGB").save(clash_png, dpi=(300, 300))

        h_res = {os.path.basename(p): lvl for p, lvl, _ in check_color_harmony_images([mono_png, clash_png])}
        assert h_res == {"fig_mono.png": "PASS", "fig_clash.png": "FAIL"}, h_res

    print("[SELF-TEST] PASS 7/7")
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()
    ap = argparse.ArgumentParser(description="图表文件合规检查、同色系低饱和审计与无障碍预览生成")
    ap.add_argument("cmd", choices=["check", "access", "harmony"], help="check：文件/DPI；access：灰度/色盲预览；harmony：同色系低饱和像素审计")
    ap.add_argument("paths", nargs="+", help="图文件路径或目录（内置展开通配符）")
    ap.add_argument("--min-dpi", type=int, default=300, help="位图最低 DPI（默认 300）")
    ap.add_argument("--out-dir", default="", help="access 模式可选：输出预览图目录（默认同目录）")
    args = ap.parse_args()
    if args.cmd == "access":
        results = generate_accessibility_previews(args.paths, out_dir=args.out_dir or None)
    elif args.cmd == "harmony":
        results = check_color_harmony_images(args.paths)
    else:
        results = check_files(args.paths, min_dpi=args.min_dpi)
    failed = False
    for path, level, detail in results:
        print(f"[{level}] {path}: {detail}")
        if level == "FAIL":
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
