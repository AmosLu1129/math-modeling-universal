# Changelog — Math Modeling Universal Skills

本文件记录 `math-modeling-universal` 的全部公开版本演进，遵循语义化版本规范（`vX.Y.Z`）。

---

## [v4.6.0] - 2026-12-02

> **主题：2026 MCM 实测与严格评委视角复盘沉淀——物理常识门禁、S6b→S5 闭环校准、灵敏度物理边界与去 AI 味终审硬化**

### Added
- **物理/领域常识锚点门禁（S5 / S6）**：在 `skills/_shared/references/model-first-sop.md`（§6.13）与 `skills/math-model-validation/SKILL.md` 新增物理/量级常识核查清单（待机时长、极端温度半电表现、元件内阻与整机热容量级、限频与批处理任务耗时耦合），杜绝“数学约束全过但物理结论失真”。
- **S6b → S5 实证偏差闭环校准协议**：在 `skills/_shared/references/empirical-grounding-sop.md` 与 `skills/_shared/scripts/check_empirical_cases.py` 新增 `L2/L3` 实证偏差 `>20%` 自动提醒——当偏差可归因于可补齐的物理/结构项（如静态显示驱动功耗或元件内阻标定）时，要求回流 S5 执行 `M1 → M1.1` 校准重跑并报告修正前后的残差收敛，严禁只放进 `Model Weaknesses` 却在摘要宣称“验证了模型”；补充图表类网页基准数据的双出处交叉核对要求。
- **灵敏度物理边界守卫**：Local Tornado 严格限定按 `given_params.csv` 的 `[low, high]` 物理区间扫参（禁止对有界效率参数如 $\eta \in (0,1)$ 机械施加 $\pm 20\%$ 导致 $\eta > 1$），并排除平凡线性缩放参数占榜。
- **S7b / S7c 双轨制图实测工程优化**：
  - `skills/_shared/scripts/build_figure_plan.py` 检测到 `nano_banana_overlay` 示意图路线时自动预建 `work/figures/assets/` 接收目录。
  - `skills/math-figures/SKILL.md` 与 `skills/_shared/references/outline-and-figure-plan.md` 固化双轨嵌入规范：轨道 1 覆字机理/架构示意图在 LaTeX 中嵌入 300 DPI PNG（彻底规避无头浏览器 Print-to-PDF 产生 Type-3 位图字体），轨道 2 纯 matplotlib 数据图嵌入 `pdf.fonttype=42` 可编辑矢量 PDF。

### Changed
- **术语诚实性与去 AI 味门禁升级（`paper_qa.py` / `math-paper-writing` / `math-paper-humanize`）**：
  - `paper_qa.py` `STYLE-ADVISORY` 扩展自动检出：非贝叶斯场景误用 `credible interval`、网格穷举自称 `exact ε-constraint`、无量纲矩阵推导滥用 `Buckingham Π`、`Navigation Map for Judges` / `10/10 PASS` / `0 FAIL` / `honest residual` / `validates our physics` 等工程/自我表扬句式、超长标题（`>18` 词或 `>135` 字符）以及占位队号（`2600001` / `0000`）。
  - 摘要写作规范明确“每问保留 1–2 个常规工况核心量化结论”，避免用极端边界异常值掩盖常态收益，杜绝高密度术语堆砌。
- **`verify_install.py` 自检套件扩展**：纳入 `build_model_overview.py`、`check_empirical_cases.py`、`check_outline.py` 与 `build_figure_plan.py` 四个新增脚本的跨挂载实时自测。

---

## [v4.5.1] - 2026-12-01

> **主题：跨阶段联调红队硬化——彻底清零 `v4.3–v4.5` 架构联调中的 12 处缺陷（3 P0 + 5 P1 + 4 P2）**

### Fixed
- **根除 S6b DAG 自标脏死循环（P0-1）与 WAIVE 死锁（P0-2）**：`check_empirical_cases.py` 废除反向改写上游 `work/results.json`，改为纯单向下游导出 `--export-benchmarks work/empirical_benchmarks.json`（含 `--waive`）与 `--sync-refs work/references.csv` 去重追加；`fact_sheet.py`、`consistency_check.py --check-fabricated` 与 `check_outline.py` 统一改读 `work/empirical_benchmarks.json`。
- **修复 16 套高级图模板与 `COLOR-HARMONY` 门禁冲突（P0-3）**：5 套 `make_morandi_*.py` 模板改读 `MATHFIG_THEME`（默认 `mono_slate`）并移除多色相混用；7 套原 `FAIL` 模板（`cv_roc_ci` / `grouped_circular_heatmap` / `grouped_corr_split_violin` / `multiclass_shap_combo` / `nature_chord_diagram` / `paired_raincloud` / `taylor_diagram`）全部升级为 `mono_slate` 同色系低饱和色板（1A 规则最多 1 个克制点缀色），16/16 通过源码与像素级配色门禁。
- **补齐 5 项闭环断点（P1）**：`check_outline.py` 与 `paper_qa.py` 新增 `S4a`/`S6b`/`S7b` pending 审批硬拦截（`APPROVAL-GATE`）；`manifest_cli.py` 新增 `set-stage` 与 `approve --p1-policy/--decision`；`build_figure_plan.py` 新增 `--verify-outputs` 验收 S7c 成品图落盘；`paper_qa.py` `STYLE-ADVISORY` 补齐 `mono_slate/sage/indigo/sand` 与 `Nano Banana` 泄漏词检测。

---

## [v4.5.0] - 2026-12-01

> **主题：新增 `S6b_empirical_grounding` 外部现实案例实证对照与人工筛选停顿**

### Added
- **独立阶段 `S6b_empirical_grounding`**：在 S6 模型验证通过之后、S7a 论文大纲之前，引入真实世界外部基准对照闭环。
- **新增 `skills/_shared/scripts/check_empirical_cases.py` 与 `skills/_shared/references/empirical-grounding-sop.md`**：
  - 支持三级证据分级：`L3_quantitative_calibration`（定量校准）、`L2_order_and_direction`（量级与方向一致）、`L1_boundary_counterexample`（偏差/边界反例，`o_award` 档强制至少 1 个防樱桃采摘）。
  - 校验防时间穿越（`publish_year <= contest_year`）、URL/DOI 格式与可选活体探测、`model_result_key` 真实命中 `results.json`，纯抽象题支持 `not_applicable` 降级。
  - 自动生成可读报告 `work/empirical_cases.md` 与离线单文件交互式审定页 `work/empirical_cases.html`（逐案勾选使用方式并一键复制 `[S6b_EMPIRICAL_CASES_DECISION]`）。
- **示例演示**：新增 `examples/sample_empirical_cases.{json,md,html}`。

---

## [v4.4.0] - 2026-12-01

> **主题：先大纲双检（S7a）→ 图表规划人工停顿（S7b）→ 双轨制图与同色系低饱和顶刊视觉体系（S7c）**

### Added
- **新增阶段 `S7a_paper_outline` 与 `skills/_shared/scripts/check_outline.py`**：画图前必先输出 `work/paper_outline.{json,md}`，经确定性脚本对账（`brief.md` 小问覆盖、`results.json` 键路径、页数预算、示意图/数据图槽位）+ 独立只读红队子代理五维审查（`work/outline_review.md` `PASS`）双检通过后才可进入制图。
- **新增 `skills/_shared/scripts/build_figure_plan.py` 与 `skills/_shared/references/outline-and-figure-plan.md`**：基于大纲槽位生成 `work/figure_plan.json` 与离线交互式审定页 `work/figure_plan.html`，登记 `S7b_figure_plan_approval=pending` 硬停顿（`WAITING_HUMAN`）交用户审批图型、色系与零文字基底图提示词。
- **同色系低饱和度代码级视觉体系（1A 规则）**：
  - `plot_style.py` 新增 `mono_slate`（默认主力）/ `mono_sage` / `mono_indigo` / `mono_sand` 四套单色系低饱和主题、`get_restrained_accent()` 单点缀色与 `series_style_kwargs()`（明度+线型+标记通道冗余）。
  - `validate_figure_src.py` 新增 `COLOR-HARMONY` 静态源码多色相/高饱和拦截；`figure_qa.py` 新增 `harmony` 像素级 HSV 低饱和与色相簇审计。
- **示例演示**：新增 `examples/sample_paper_outline.json`、`examples/sample_figure_plan.{json,html}`。

---

## [v4.3.0] - 2026-12-01

> **主题：S3 往届获奖论文通道 + S4 拆分 `S4a（正交发散与 HTML 审核停顿）→ S4b（锁定后形式化）`**

### Added
- **新增 `skills/_shared/scripts/build_model_overview.py` 与 `skills/_shared/references/model-routes-schema.md`**：
  - 校验 `work/model_routes.json` 路线数量（开放/半开放题 $\ge 3$，封闭题 $\ge 2$）、创新性×稳定性坐标跨度（防伪发散）、范式 Jaccard $< 0.80$、6 维合理性矩阵、可观测代理与 Fallback 兜底、`references.csv` 真实 `cite_key` 命中以及往届获奖论文溯源标记（`verified_paper` / `paradigm_synthesis`）。
  - 自动生成零依赖单文件交互式 `work/model_overview.html`（含 2D 象限 SVG、往届 O/F 奖映射、跨问耦合架构图、按小问混搭选型与一键复制 `[S4a_ROUTE_DECISION]`）。
- **`math-literature-review` 扩展**：新增往届类似题 O/F 奖与 COMAP 评委点评检索通道。
- **S4a 审批硬门禁**：`manifest_cli.py` 与 `check_formulation.py --require-overview` 联动 `S4a_route_selection` 审批状态，未审定禁止进入 S4b 形式化。
- **示例演示**：新增 `examples/sample_model_routes.json`、`examples/sample_model_overview.html`。

---

## [v4.2.0] - 2026-11

- 保独创性的无模板自由发散沙盒、模块化分阶段缓存 `stage_cache.py`、`render_html_figure.py --results` `{{key}}` 动态数据注入、`export_paper_macros.py` `Decimal` `ROUND_HALF_UP`、`paper_qa.py` `BIB-AUDIT` + `STYLE-ADVISORY`、`pack_submission.py` 洁净室白名单打包与 4 路红队审计。

## [v4.1.0] - 2026-11

- 沉淀 2026 MCM C 深度评审防线：代数抵消参数核查、Train/Holdout 划分、非构造性 OOS 基线、2D 相变边界扫描、`render_check.py` 四边触边检测与 `paper_qa.py` 表格语法拦截。

## [v4.0.0] - 2026-11

- `math-modeling-universal` 跨 Agent 开放标准首发：11 个模块化 Skill、唯一真源 `skills/_shared/`、`scripts/mm_run.py` 启动器、一键跨平台安装器 `install.py` / `uninstall.py` / `verify_install.py`。
