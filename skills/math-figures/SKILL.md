---
name: math-figures
description: 建模论文图表制作（先大纲双检、再规划停顿、后双轨制图）：严格基于通过脚本与独立红队双检的 paper_outline 规划全篇配图（figure_plan.json → 交互式 figure_plan.html 人工审核停顿），至少配 1–2 张流程/机理/结构图（支持输出零文字提示词交用户用 Nano Banana 绘制基底再由主智能体覆字成片），数据图聚焦核心数学规律与变化点、选用顶刊级高级图型并强制同色系低饱和度配色（禁高反差混色），最后经渲染、程序美学与几何自检、原生读图闭环交付 figures/ 与三线表。
---

# 图表制作（S7b 规划审核停顿 → S7c 双轨制图）

> **主 SOP 见 `_shared/references/outline-and-figure-plan.md` 与 `references/figure-sop.md`**；历次比赛踩坑与获奖图型标配见 `references/contest-lessons.md`；视觉闭环细则见 `references/visual-check.md`。

## 前置门禁：先大纲双检，再规划停顿（禁止跳过）

1. **大纲双检未过禁止进入本环节**：进入图表规划前，必须确认 `work/paper_outline.json`、`work/paper_outline.md` 与独立红队报告 `work/outline_review.md` 已就位，且运行：
   ```bash
   python _shared/scripts/check_outline.py --outline work/paper_outline.json --brief work/brief.md --results work/results.json --redteam work/outline_review.md --require-redteam
   ```
   退出码为 `0` 后，方可由主智能体启动 S7b 图表规划。
2. **S7b 图表总规划与人工审定停顿（`WAITING_HUMAN`）**：
   - 严格按 `paper_outline.json` 预埋的图槽位编写 `work/figure_plan.json`，运行确定性校验并生成离线交互式审核页：
     ```bash
     python _shared/scripts/build_figure_plan.py --input work/figure_plan.json --out work/figure_plan.html --outline work/paper_outline.json --results work/results.json
     ```
   - 立即登记阻塞审批并暂停，将 `work/figure_plan.html` 交用户审核（可核对每张图落位、数学规律标注计划、切换同色系色板，并一键复制 Nano Banana 提示词）：
     ```bash
     python _shared/scripts/manifest_cli.py approve --manifest work/run_manifest.yaml --id S7b_figure_plan_approval --stage S7_figures --status pending --note "请审阅 work/figure_plan.html 并批准配图规划与色系"
     ```
   - **严禁在用户明确批准前批量出图**。收到 `[S7b_FIGURE_PLAN_DECISION]` 后执行 `manifest_cli.py approve --id S7b_figure_plan_approval --stage S7_figures --status confirmed --value <mono_slate|mono_sage|mono_indigo|mono_sand>` 再进入 S7c。

## 风格与同色系低饱和度美学硬规范（1A 规则）

读取 `decisions.figure_style`（**新默认主力：`mono_slate` 灰蓝石板同色系**，可选 `mono_sage` 青黛绿 / `mono_indigo` 烟靛蓝 / `mono_sand` 暖岩褐；旧项目兼容 `morandi_*`）：
- **同色系低饱和度顶刊色板（`ps.apply("mono_slate")`）**：采用同一色系 5 级明度阶梯（深→浅）+ 1 个中性铅灰参考色，自动应用 6 项顶刊微排版规则（去上右边框、柔炭灰轴、`#EAECEF` 底层细网格、`stixsans` 数学字体、无框图例、`axisbelow`）及对应单色系连续色带（`mono_slate_seq` 等）。
- **1A 克制点缀与高反差禁用**：**严格禁止红配绿、蓝配亮橙紫等高反差多色相混色与刺眼高饱和纯色**；仅在明确的正负发散零点或唯一失效/临界阈值线处，允许调用 `ps.get_restrained_accent()` 使用 **1 个低饱和暖灰/邻近点缀色**。
- **单色系清晰区分机制**：多曲线/多分组必须结合 **明度阶梯 + 线型（`ps.series_style_kwargs()` 实/虚/点划）+ Marker 形状 + 主线白色外光晕 (`ps.add_line_halo`)**，保证印刷黑白与色盲视角依然 3 秒读清主次。

| 通路项 | 默认值 | 可覆盖选项 | 说明 |
|---|---|---|---|
| `engine` | `matplotlib`（数据图）/ `nano_banana_overlay` 或 `pure_html_svg`（示意图） | `matplotlib` / `nano_banana_overlay` / `pure_html_svg` / `svg` | 示意图优先 Nano Banana 基底 + 主 Agent HTML/SVG 覆字 |
| `thresholds` | `journal` | `competition` / `journal` / `screen` | 按最终投放宽度折算字号与对比度 |
| `color_palette` | `mono_slate` | `mono_slate` / `mono_sage` / `mono_indigo` / `mono_sand` | 必过 `validate_figure_src` 与 `figure_qa harmony` |
| `export` | `("png", "svg", "pdf")` 元组 | — | 禁 JPEG；导出格式**必须写元组** |
| `print_width_mm` | `160` | 按论文实际插图宽度填 | 直接决定 `TINY` 字号折算 |

## S7c 双轨配图体系与视觉证明原则

1. **轨道 1 — 概念 / 流程 / 机理 / 结构图（全篇必配 1–2 张）**：
   - 用于讲清全文建模思路框架、物理/系统机理剖面或题目背景架构。
   - **人机协同成片流（Nano Banana 基底 + 主 Agent 覆字）**：`build_figure_plan.py` 在 S7b 会自动预建 `work/figures/assets/` 目录；Agent 在 `figure_plan.html` 与 `work/human_requests/req_XX.md` 写出**零文字纯白底、同色系低饱和**提示词 → 用户手动通过 Nano Banana 等生图模型生成基底并存至 `work/figures/assets/base_figXX.png` → 主智能体原生看图定位锚点、用 `asset_cutout.py` 或洁净遮罩清背景/杂字，再以 `render_html_figure.py` 叠加出版级矢量文字、引导线与印刷级数学公式（含数字走 `{{key}}` 动态注入）成成品。**LaTeX 插图避坑（v4.6.0）**：Windows Edge/Chrome 无头打印生成的 PDF 若含特殊数学/Unicode 符号易嵌入 Type-3 点阵字体（会触发 `paper_qa FONT-EMBED` 失败），因此**轨道 1 基底覆字示意图在 LaTeX/Typst 中优先直接插入 300 DPI PNG**，而**轨道 2 纯 matplotlib 数据图继续插入 `pdf.fonttype=42` 矢量 PDF**。若用户跳过外部生图，自动走纯 HTML/SVG 矢量 Fallback。
2. **轨道 2 — 顶刊级数据图表（数学规律显性化 + 高级图型矩阵）**：
   - **真实反映数学规律与关键变化点**：每张数据图必须用视觉元素显性突出建模核心结论（如拐点/相变临界垂直虚线与直接注释、Pareto 膝点光晕、置信区间带与蒙特卡洛噪声地板阴影、Before-vs-After 增益徽章、边缘分布/残差联动面板），拒绝平铺直叙的无重点曲线。
   - **高级图型丰富度硬要求**：全篇数据图覆盖 **≥4 种**不同顶刊高级图型，优先复用 `_shared/scripts/advanced_templates/` 16 套模板（`morandi-3d-bar-heatmap`、`morandi-3d-surface-proj`、`morandi-ridgeline`、`morandi-dumbbell`、`morandi-sankey-flow`、`paired-raincloud`、`taylor-diagram`、`prediction-marginal-grid`、`grouped-corr-split-violin`、`nature-chord-diagram`、`multiclass-shap-combo`、`cv-roc-ci` 等，统一切换为 `mono_slate` 等同色系色板），**严禁使用裸均值柱状图与饼图**。

## 输入输出

- 输入：`work/paper_outline.json`、`work/outline_review.md`、`work/results.json`、`work/final_models.md`、`work/eda_report.md`、`work/data_dictionary.md`
- 输出：`work/figure_plan.json`、`work/figure_plan.html`、`work/figures/*.png`（关键图另出 `.svg`/`.pdf`）、`work/tables/*.{csv,tex}`、`work/figures/qa_ledger.md`

## 核心工作流

### 1. 图表执行与命名纪律（S7c）
- **数据图**：`plot_style.py` 需内联或可被 `code/` 独立导入，自动探测跨平台中文字体；`svg.fonttype='none'`、`pdf.fonttype=42`。
- **样式与数学命名硬原则**：
  - **图内不写整图大标题**（多子图仅写简洁 `(a)/(b)` 面板标识），结论句交给论文 `\caption{}` / `#figure(caption: ...)`；
  - **图内标签禁代码腔**：严禁直接印刷 `V_cut`、`T_thr`、`S1_standby`、`avg_judge_z` 等裸下划线代码标识——一律使用数学下标与学术展示命名表；
  - **标注精简且直击规律**：只标核心拐点/阈值/增益与必要类别名，冗长解释与明细进正文/图注。

### 2. 自检闭环与提速纪律（每张图必过）

> **铁律：没有渲染出 PNG、未过程序几何与同色系配色审计、未用原生视觉复核的图，不算完成。**

1. **一次批量 + 两档提速**：一个 `make_figures.py` 批量出图；迭代轮设 `MATHFIG_DRAFT=1` 写到 `work/scratch/`，定稿再落 `work/figures/`；含模型数值的 HTML/SVG 示意图写 `{{key}}` 占位符并经 `render_html_figure.py --results work/results.json` 注入。
2. **静态源码预检（含同色系低饱和拦截）**：`python _shared/scripts/validate_figure_src.py <绘图脚本.py>` 无 FAIL（自动拦截 `rainbow/jet`、高饱和刺眼纯色与高反差多色相混色）。
3. **几何、配色和谐度与无障碍程序审计**：
   - matplotlib 图：`savefig` 前调用 `layout_qa.audit_figure(fig)` 与 `figure_qa.audit_figure(fig)`；机理框图追加 `mech_text_audit.py`。
   - 示意图/覆字成品：`python _shared/scripts/svg_audit.py work/figures/mech_1.svg --png work/figures/mech_1.png --dpi 300`。
   - 全量成品三连检：
     - `python _shared/scripts/figure_qa.py check "work/figures/*" --min-dpi 300`
     - **`python _shared/scripts/figure_qa.py harmony "work/figures/*"`**（像素级拦截高饱和刺眼色与 ≥3 分离色相的高反差混色）
     - `python _shared/scripts/figure_qa.py access "work/figures/*"`（灰度与色盲可分预览）
     - **`python _shared/scripts/build_figure_plan.py --input work/figure_plan.json --verify-outputs work/figures/`**（按图索骥验收每张批准规划图均已真实产出且 S7b 审批非 pending）
     - 最终投放尺寸下跑 `audit_pdf_text.py <图.pdf> --min-pt 5`。
4. **Contact Sheet 一次复核**：用 `python _shared/scripts/contact_sheet.py work/figures --panel-width 1100` 拼总览图，原生多模态读图查语义、数学规律是否一目了然、同色系美学质感与比例畸形；有问题改源头重渲。
5. **登记台账**：将结果逐图写入 `work/figures/qa_ledger.md`。

## 速查顶刊高级选图决策

| 想表达的数学规律 | 顶刊级首选图型 | 该避免 |
|---|---|---|
| 组间分布差异与均值跃迁 | 配对云雨图（Raincloud）/ 层叠山脊图（Ridgeline KDE） | 裸均值柱、普通箱线 |
| Before-vs-After 结构性增益 | 哑铃增益图（Dumbbell + 增益徽章） | 呆板分组柱状图 |
| 双参数相变 / 非线性响应与拐点 | 3D 响应曲面+底面等高投影 / 2D 瓷砖+3D 立体柱双联 | 单调平面热图无等高线 |
| 资源/预算/能量流向与杠杆 | 多级桑基图（Sankey）/ 和弦图（Chord） | 饼图、堆叠柱 |
| 多模型精度/相关/方差综合评估 | 泰勒图（Taylor）/ 预测-真实+边缘分布格 / ROC 置信带 | 纯表代替对比图 |
| 高维特征归因与相关性结构 | SHAP 柱+蜂群组合 / 半小提琴+下三角相关矩阵 | 单一柱图 |
