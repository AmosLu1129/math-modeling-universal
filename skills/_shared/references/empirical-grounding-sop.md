# S6b 现实相似案例外部实证对照 SOP（`work/empirical_cases.json` → `work/empirical_cases.html`）

本环节隶属 `math-model-validation` 下半场，在 `S6` 模型内部验证 PASS 之后、`S7a` 论文大纲之前执行，通过真实世界公开数据与案例检验模型结果的外部实证性，并经人工筛选确认后写入论文大纲与终稿。

## 1. 适用边界（宁缺毋滥，严禁硬凑）
- **必做（`applicability: required`）**：美赛 MCM/ICM 开放题、无官方真值测试集的机理/决策/政策题、`o_award` 档。
- **可选/轻量（`optional` / `fermi_only`）**：已有完备官方测试集的封闭国赛题（仅做 1 条量级常识锚定或政策外推参考）。
- **明确跳过（`not_applicable`）**：纯抽象虚构背景题；在 `empirical_cases.json` 中写明 `not_applicable_reason` 并经脚本放行，或在 `run_manifest.yaml` 将 `S6b_empirical_grounding` 置为 `N/A`。

## 2. 三级对照层级与反樱桃采摘纪律
| 层级 | 含义 | 论文用途 |
|---|---|---|
| `L3_quantitative_calibration` | 同口径输入代入或换算后，模型预测区间与现实实测值定量对账 | 正文验证表 + S7b 哑铃/误差带对照图 |
| `L2_order_and_direction` | 验证数量级、弹性正负号、相变拐点区间或政策优先级一致 | 正文实证讨论 + 对照表 |
| `L1_boundary_counterexample` | 部分偏离预测的真实案例，将偏差明确归因至某条简化假设 `A_k` | **反樱桃采摘必需品**（`o_award` 档多案例必含），升华 Model Weaknesses 与适用边界 |

## 3. 执行与硬停顿流程
1. **联网检索真实公开来源（含图表源交叉复核）**：仅采信政府统计年鉴、WHO/World Bank/NOAA/EIA 等权威报告、同行评审期刊论文或权威核验媒体，且 **`publish_year <= 赛题年份`**（严禁赛后时间穿越与凭记忆编造数字）。若目标网页的核心基准以**图片/图表**形式发布（如 GSMArena 续航图、评测视频截图），必须通过至少 2 个独立文字/表格出处交叉核对或显式标注复核口径，严防抄反实测值与模型值。
2. **编写 `work/empirical_cases.json` 并运行校验与 HTML 渲染**：
   ```bash
   python _shared/scripts/check_empirical_cases.py \
     --input work/empirical_cases.json \
     --results work/results.json \
     --refs work/references.csv \
     --out-md work/empirical_cases.md \
     --out-html work/empirical_cases.html \
     --verify-urls
   ```
3. **S6b → S5 实证偏差校准返工闭环（v4.6.0 新增，严禁把可修偏差留进 Weaknesses）**：
   - 当 `L3_quantitative_calibration` 或 `L2_order_and_direction` 案例出现 **系统性偏差 $>20\%$**（或量级差数倍），且偏差归因指向**可被 1 项清晰物理机制/参数标定直接修复的遗漏**（例如：遗漏静态屏幕驱动 TCON 功耗、电芯内阻/待机基底标定偏高）时：
     - **禁止**仅仅把该误差写进 `Model Weaknesses` 却在摘要宣称“验证了物理模型”；
     - **必须**主动触发一次有记录的 **`M1 → M1.1 / M2` 校准迭代**（回 S5 补入该项物理机制或重新标定参数 → 重跑全链与约束核验 → 用同一组外部案例重算残差），在论文中以 **Before-vs-After 残差收敛** 作为最高分实证证据（如误差从 35% 降至 <10%）；
     - 仅将真正受限于数据不可得或结构复杂度的偏差（如 `L1` 毫秒级脉冲、厂商闭源调度算法）留给 `Model Weaknesses`。
4. **人工筛选硬停顿（`WAITING_HUMAN`）**：
   ```bash
   python _shared/scripts/manifest_cli.py approve \
     --manifest work/run_manifest.yaml \
     --id S6b_empirical_cases_approval \
     --stage S6b_empirical_grounding \
     --status pending \
     --note "请审阅 work/empirical_cases.html 并筛选要写入论文大纲与终稿的现实对照案例"
   ```
   将 `work/empirical_cases.html` 交用户逐条勾选（采纳进正文+配图 / 采纳进表 / 仅作局限讨论 / 剔除）。
4. **收到用户 `[S6b_EMPIRICAL_CASES_DECISION]` 后的闭环动作**：
   - 更新审批：`manifest_cli.py approve --id S6b_empirical_cases_approval --stage S6b_empirical_grounding --status confirmed --value "CASE-01,CASE-02,CASE-03"`（若全部剔除则 `--status waived`）；
   - **下游独立基准导出 + 文献去重同步**（绝不反向修改上游 `work/results.json`，杜绝 DAG 自标脏死循环；`fact_sheet.py`、`check_outline.py` 与 `consistency_check.py --check-fabricated` 均自动读取 `work/empirical_benchmarks.json`）：
     ```bash
     python _shared/scripts/check_empirical_cases.py \
       --input work/empirical_cases.json \
       --export-benchmarks work/empirical_benchmarks.json \
       --sync-refs work/references.csv \
       --approved-ids CASE-01,CASE-02,CASE-03
     ```
     （若用户全部剔除，追加 `--waive` 写出 `status=waived` 的空基准文件，确保 S7a 顺畅放行不死锁）；
   - 跑 `verify_references.py` 复核新增出处；
   - 进入 `S7a` 论文大纲，显式排入已采纳的 `case_id`。
