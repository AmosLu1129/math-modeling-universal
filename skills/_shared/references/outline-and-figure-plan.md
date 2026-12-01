# 先大纲、双检验、再规划、后双轨制图 SOP（S7a → S7b → S7c）

本规范固化 `v4.4.0` 图表与写作衔接架构：**严禁在写完论文大纲并通过双检前直接画图；严禁在用户批准图表总规划前批量出图。**

---

## 1. S7a：论文大纲与「脚本 × 独立红队」双重检验

### 1.1 产出契约
- `work/paper_outline.json`（机器校验真源，可用 `check_outline.py --emit-sample work/paper_outline.json` 生成模板）
- `work/paper_outline.md`（同步可读大纲，供红队与 S8 写作直接参考）
- 每章必须显式写清：核心论点（`core_claim`）、页数预算（`page_budget`）、对应小问（`sub_questions`）、引用的 `results.json` 键路径（`result_keys`）及预埋图/表槽位（`figure_slots`：`slot_id / kind / purpose_claim / expected_chart_type`）。

### 1.2 双重检验（任一 FAIL 必回改大纲）
1. **确定性脚本检验**：
   ```bash
   python _shared/scripts/check_outline.py \
     --outline work/paper_outline.json \
     --brief work/brief.md \
     --results work/results.json \
     --redteam work/outline_review.md \
     --require-redteam
   ```
2. **独立只读红队子代理审查（`work/outline_review.md`）**：
   - 必须由无历史上下文的只读子代理执行，同时读取 `brief.md`、`final_models.md`、`fact_sheet.md`、`paper_outline.md`；
   - 逐项输出以下 5 维审查结论 + 最终结论行（`最终结论：PASS` 或 `REVISE`）：
     1. **主线唯一性**：全篇是否围绕唯一核心矛盾推进，无流水账章节；
     2. **逻辑连贯性**：各小问与前后章节间是否存在推导断层或因果跳跃；
     3. **奥卡姆冗余审查**：是否有删掉不影响核心结论的凑页模块；
     4. **答案形态对齐**：`brief.md` 的每个动词与交付载体（备忘录/流程图/决策表等）是否精准落位；
     5. **图槽位论证必要性**：至少 1–2 个 `schematic`（流程/机理/结构图）槽位，且每个数据图槽位均服务于关键数学规律或结论证明；
     6. **现实案例相关性与非樱桃采摘（当存在 S6b 审定案例时）**：核查已采纳的现实相似案例是否已排入合适章节、口径表述是否诚实且无牵强附会。

---

## 2. S7b：图表规划与人工审定停顿（`WAITING_HUMAN`）

1. 基于通过双检的 `work/paper_outline.json`，由主智能体编写 `work/figure_plan.json`（模板可运行 `build_figure_plan.py --emit-sample work/figure_plan.json`）。
2. 执行硬门禁校验并渲染离线交互式审核页：
   ```bash
   python _shared/scripts/build_figure_plan.py \
     --input work/figure_plan.json \
     --out work/figure_plan.html \
     --outline work/paper_outline.json \
     --results work/results.json
   ```
3. **硬停顿请示用户**：
   ```bash
   python _shared/scripts/manifest_cli.py approve \
     --manifest work/run_manifest.yaml \
     --id S7b_figure_plan_approval \
     --stage S7_figures \
     --status pending \
     --note "请审阅 work/figure_plan.html 并批准配图规划、同色系色板与 Nano Banana 提示词"
   ```
4. 将 `work/figure_plan.html` 交用户打开审核。收到用户回传的 `[S7b_FIGURE_PLAN_DECISION]`（或 `figure_plan_decision.json`）后，执行 `manifest_cli.py approve --id S7b_figure_plan_approval --stage S7_figures --status confirmed --value <color_family>` 解除停顿，进入 S7c。

---

## 3. S7c：双轨制图标准管线

### 3.1 轨道 1：概念 / 流程 / 机理 / 结构图（1–2 张，Nano Banana + 主 Agent 覆字）
1. **提示词规范（零文字基底）**：在 `figure_plan.html` 与 `work/human_requests/req_XX.md` 提供可直接复制的提示词，硬性要求：① 纯白背景（`#FFFFFF`）；② 与全篇一致的低饱和同色系色调；③ 为文字/公式预留干净留白安全区；④ 强负面约束 `zero text, no letters, no numbers, no labels, no watermarks`。
2. **用户绘制回传**：用户用 Nano Banana 等绘图模型生成基底图并存至 `work/figures/assets/base_figXX.png`（若用户跳过，立即切换 `fallback_route` 纯 HTML/SVG 矢量方案）。
3. **主智能体精修覆字成片**：
   - 原生多模态看图检查基底图构图与留白，定位所有锚点坐标；
   - 若基底图有浅灰底或残留 AI 误生字符，用 `_shared/scripts/asset_cutout.py` 去背或洁净底色遮罩擦除；
   - 用 `_shared/scripts/render_html_figure.py` 将出版级中英文标签、细矢量引导线与课本级数学公式精准叠加到基底图上（含模型数字则用 `{{key}}` 绑定 `results.json`），导出 300 DPI PNG（与备选 PDF）；**排版嵌入建议（v4.6.0）**：因无头浏览器打印 PDF 遇到特殊数学符号时易混入 Type-3 点阵字体，轨道 1 基底覆字示意图在正文中推荐直接嵌入 300 DPI 高清 PNG（轨道 2 纯 matplotlib 数据图仍嵌入 `pdf.fonttype=42` 矢量 PDF）；
   - 过 `figure_qa.py check/harmony/access` + 原生读图复核确认成品无压字、无遮挡。

### 3.2 轨道 2：顶刊级数据图表（数学规律 + 高级图型 + 同色系低饱和）
1. **数学规律与变化点必显**：每张数据图必须把建模核心规律（拐点、相变临界线、Pareto 膝点、置信带/蒙特卡洛噪声地板、Before-vs-After 结构性增益）用视觉元素显性标出，拒绝只画无重点的普通曲线/柱子。
2. **高级图型优先与多样性**：全篇数据图优先选用 `_shared/scripts/advanced_templates/` 16 套顶刊图型（配对云雨图、层叠山脊图 KDE、哑铃增益图、2D+3D 立体柱热图、3D 响应曲面+底面等高投影、桑基图、和弦图、泰勒图、SHAP 蜂群组合、半小提琴+相关矩阵、预测-真实边缘分布格、ROC 置信带），全篇覆盖 ≥4 种不同高级图型，禁止裸均值柱状图与饼图。
3. **同色系低饱和度美学（1A 规则）**：
   - 默认调用 `ps.apply("mono_slate")`（可选 `mono_sage` / `mono_indigo` / `mono_sand`），配套单色系连续色带（`mono_*_seq`）；
   - 多系列依靠**明度阶梯（深→浅）+ 线型（实/虚/点划）+ Marker 形状 + 主线白色外光晕 (`add_line_halo`)**区分；仅在明确发散/失效警戒线场景允许 **最多 1 个低饱和暖灰/邻近点缀色**，严禁红绿/蓝橙紫等高反差混色；
   - 必过 `validate_figure_src.py`（源码低饱和与禁用混色预检）+ `layout_qa.py` + `figure_qa.py check/harmony/access`（像素级低饱和和谐度与灰度/色盲审计）+ `contact_sheet.py` 原生视觉终检。
