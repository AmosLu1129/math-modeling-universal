---
name: math-model-validation
description: 验证数学模型的正确性、稳健性与外部实证性：上半场（S6）执行极端边界退化检验、消融/基线对比、交叉验证/残差/灵敏度（±5% 到 ±20%）与适用边界分析，产出 validation_report.md 并定稿 final_models.md；下半场（S6b）检索现实相似案例公开数据做外部实证对照（L3 定量/L2 量级/L1 边界反例），生成交互式 empirical_cases.html 并硬停顿交用户筛选确认后同步至 results.json 与 references.csv。
---

# 模型检验、灵敏度与现实案例实证对照（S6 → S6b）

## 输入输出

- **S6 内部验证**：
  - 输入：`work/results.json`、`work/model_doc.md`、`work/code/`、`work/constraint_check.md`
  - 输出：`work/validation_report.md`、`work/final_models.md`（**定稿，权威**）
- **S6b 现实相似案例外部实证对照（S6 通过后、S7a 大纲前）**：
  - 输入：`work/results.json`、`work/final_models.md`、`work/validation_report.md`、`work/references.csv`
  - 输出：`work/empirical_cases.json`、`work/empirical_cases.md`、`work/empirical_cases.html`（硬停顿审定页），审定后导出独立下游 `work/empirical_benchmarks.json`（供 `fact_sheet.py`、`check_outline.py` 与 S10 `consistency_check.py` 读取，绝不反向改写上游 `results.json`）并一键 `--sync-refs work/references.csv`

## 本环节硬门禁（不可跳过）

> 全文规则见 `_shared/references/model-first-sop.md`（§5 迭代预算、§6 能跑≠对）；复杂优化/OOD 实测案例见 `references/validation-lessons.md`。**本环节的使命是“证伪自己”，不是凑好看的图。**

1. **先查独立约束复核**：必须引用 `work/constraint_check.md`（逐条 C 编号 PASS/FAIL + 目标值独立复算偏差）。缺失或仍有 FAIL → 退回 `math-model-solver`。
2. **第一性原理、物理常识锚定与极端边界退化检验（v4.6.0 升级）**：
   - **物理/领域常识锚点审查（防数学 PASS 但常识荒谬）**：独立约束检查全 PASS 仅代表数值合规，必须追加**领域常识量级复核**（常规空载/待机时间、全新设备中低电量极端温区表现、关键物理常数如内阻/热容/效率是否符合真实硬件量级；频率缩放与任务总耗时是否混淆）。一旦出现违背常识的极端值（如新机半电低温十几秒关机、待机仅一日半），必须立即退回 S5 重新标定参数或修正子模型，严禁硬拗成“模型发现”。
   - **局部灵敏度物理边界守卫**：Tornado 扰动必须严格采用 `given_params.csv` 的 `[low, high]` 物理区间，**严禁对有界效率/概率参数机械套用 $\pm 20\%$ 越界扰动**（如 $\eta = 0.90 \times 1.2 = 1.08 > 1$），并剔除平凡线性恒等式（如 $Q_{\text{nom}} \pm 20\% \Rightarrow \pm 20\%$）。
   - **方法与统计术语诚实性守卫**：① 非贝叶斯 Monte Carlo 抽样区间必须称 **prediction / uncertainty interval**，严禁误用贝叶斯术语 `credible interval`；② 离散小网格穷举（如 168 格点）须如实称 **grid-based $\varepsilon$-constraint screening**，严禁夸称为 `exact ε-constraint optimization`；③ 经验无量纲比值须称 **dimensionless regime criteria / scaling indices**，除非严格写出量纲矩阵零空间推导否则禁用 `Buckingham Π` 名号，且所有临界阈值须交代推导依据并前后文统一；④ 勿把 `1e-12` 级代码单元测试一致性当成论文验证亮点。
   - **退化一致性检验**：令扰动/摩擦/约束收紧参数退化到极端值（0 或 $\infty$）或压回上游简化口径，检验模型是否逐项退化为已知解析解或上游 LP/闭式锚点（写 `assert` 验证）。
   - **真实世界实证锚点点对点验真（无附件/开放题 `o_award` 必做）**：若阶段 2 收集了 `work/data_clean/benchmarks/` 的具象真实测量基准（如真实机型曲线、具体遗址参数），必须在此执行模型输出 vs 实测曲线的逐点残差、MAE/RMSE 校验并给出误差物理解释，禁止仅用抽象合成情景宣称有效。
   - **基线与消融对照（支撑 Before-vs-After 视觉证明）**：若主模型在简单基线之上做了升阶，必须给出同口径消融/基线对比，并在 `results.json` / `validation_report.md` 结构化落盘净收益明细表（供阶段 7 套用 `morandi-dumbbell` 等对比图），证明升阶确实带来可验证的精度或可行性增益。
   - **量纲与符号检验**：关键输出对输入参数的响应方向（正负号、单调性）必须符合物理/经济直觉；若出现反直觉翻转或平台期，必须修正离散步长/采样缺陷或给出可信机理解释（**存在反号点时严禁在表/图题中标称“单调”**）。
   - **标准指标定义域守卫**：凡标注为“归一化/概率/占比”的指标必须严格落在 `[0, 1]`（例如归一化超体积若外扩参考点，必须除以参考框体积或显式改名并注明参考点，严禁输出超出 `[0, 1]` 的归一化指标）。
   - **同表实验口径一致性与 CRN**：同一对比表、灵敏度表或先验压力测试表内各试验组必须共享同一套计算配置（同样本量 $N$、随机模型统一使用公共随机数 CRN 隔离种子噪声、同求解预算/交叉验证划分）；若个别行因算力刻意采用不同配置，必须作为显式列标出。
   - **主观先验压力测试**：对 `model_doc.md` 中所有标注 `[合理工程估计]` 或 `[主观拍定先验]` 的参数或混合比例进行大跨度扰动测试，检验主力决策是否保持稳健。
   - **离散度相变、严格内点与跨节口径一致**：当点估计（如 MaxEnt）会人工压平离散度时，必须在「离散度比 × 相关性」平面扫描 2D 相图并标出结论翻转边界 $R^*(\rho)$；推荐超参/膝点紧贴搜索边界时必须扩界核查严格内点性；阶段 6 灵敏度表与阶段 5 主表必须基于**完全同一套后验抽样**计算并加精度断言，禁止前后口径打架。
   - **输入匹配的有效数字原则**：`results.json` 保留全精度用于计算溯源，但写入 `final_models.md` 与论文展示口径时应与输入估计精度匹配（常规统一 **2–3 位有效数字**，高不确定性结果给出区间），严禁将 $\pm 20\%$ 估算输入导出 4–5 位虚假精度，也禁止把 `1e-8` 类单元测试收敛残差包装成“模型验证亮点”。
3. **多目标小问必检前沿质量**：非支配性自检、前沿点数与目标覆盖区间、双实现超体积 HV 与参考点（确保定义域合规）、固定种子 ≥5 次重复均值±标准差、折中点选取规则可辩护性。
4. **不可行复核**：存在 `infeasibility_report.md` 时，独立复算其冲突子集是否成立，确认未通过暗改题面约束凑解。
5. **改动即回归**：若本环节修改了求解或评估代码，先重跑证明主输出不变（或发现模型缺陷时回阶段 5 全链重跑 + 重查约束）。
6. **出口自检**：`python _shared/scripts/check_formulation.py --work work/ --phase all` 退出码必须为 0：
   - `work/validation_report.md` 存在且必须同时包含**四要素**：
     ① **灵敏度与「So-What」结论**（±5/10/20% 或 Tornado/弹性表之外，必须明晰回答：谁是头号敏感参数？在其不确定区间内**核心决策/排名是否翻转**？）；
     ② **稳健性**（同口径重复模拟/噪声地板/交叉验证/主观先验压力测试）；
     ③ **适用边界与失效条件（Operating Limits）**（极端外部条件下模型何时失效）；
     ④ **独立成节的「模型自身弱点（Model Weaknesses）」**（诚实交代合成数据、未标定经验参数、简化假设等内在局限，严禁只写外部失效边界来回避模型短板）；
   - `results.json` 顶层含 `validation` 块；
   - `final_models.md` 不得残留「待环节 6 / TODO / 占位」；
   - `constraint_check.md` 判定列 FAIL 为 0。

## 常用检验维度（按题型选）

- **回归/机器学习**：R²/RMSE/MAE/MAPE、时间序列前滚/k 折 CV、残差图 + Q-Q 图 + 自相关检验、OOD 子集测试（如适用）。
- **优化/调度**：约束满足度、对偶/影子价格、LP 松弛界/解析上下界、确定性 Tornado + 随机水平/形状分离扰动 + 蒙特卡洛噪声地板（低于噪声地板的波动不宣称“敏感”）。
- **微分方程/机理**：步长收敛性、初值敏感性、合成数据反演校准、参数可辨识性与相关性热力图。

## final_models.md 定稿要求

整合全部迭代后的**权威版本**：完整带编号方程 + 全部参数数值代入 + 对应验证指标。写作环节与审查环节以此文件和 `results.json` 为唯一真源。

## S6b：现实相似案例外部实证对照（硬停顿，先于 S7a 大纲）

> 详细契约见 `_shared/references/empirical-grounding-sop.md`。美赛 MCM/ICM 开放题、无真值测试集机理/政策题与 `o_award` 档默认必做；纯抽象或强封闭真值题允许标 `applicability: not_applicable`（宁缺毋滥，**严禁编造或硬凑**）。

1. **联网检索真实公开参照案例**：仅采信权威公开统计（政府/国际组织/同行评审论文/市政白皮书/核验媒体），严格遵守 **`publish_year <= 赛题年份`**（禁时间穿越、禁凭记忆编数）。
2. **三级对照与反樱桃采摘**：按 `L3_quantitative_calibration`（定量对账）/ `L2_order_and_direction`（量级与方向）/ `L1_boundary_counterexample`（偏差反例，归因至具体假设 `A_k`）分类；`o_award` 档多案例强制包含至少 1 条 `L1` 偏差/边界对照例，严禁只报喜不报忧。
3. **脚本校验 + 生成交互式审核页**：
   ```bash
   python _shared/scripts/check_empirical_cases.py \
     --input work/empirical_cases.json \
     --results work/results.json \
     --refs work/references.csv \
     --out-md work/empirical_cases.md \
     --out-html work/empirical_cases.html \
     --verify-urls
   ```
4. **硬停顿交用户筛选（`WAITING_HUMAN`）**：
   - 执行 `manifest_cli.py approve --manifest work/run_manifest.yaml --id S6b_empirical_cases_approval --stage S6b_empirical_grounding --status pending --note "请审阅 work/empirical_cases.html 筛选要写入大纲与论文的现实案例"` 并暂停；
   - 收到用户 `[S6b_EMPIRICAL_CASES_DECISION]` 后，更新审批为 `confirmed`（或用户全剔除时为 `waived`），执行：
     `python _shared/scripts/check_empirical_cases.py --input work/empirical_cases.json --export-benchmarks work/empirical_benchmarks.json --sync-refs work/references.csv --approved-ids <IDs>`（全剔除时传 `--waive`），再跑 `verify_references.py` 校验新增引文，随后移交 S7a 论文大纲（严禁反向修改上游 `work/results.json`，避免 DAG 自标脏）。
