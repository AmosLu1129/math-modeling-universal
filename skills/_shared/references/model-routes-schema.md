# S4a 模型设计方案总览契约（`work/model_routes.json` → `work/model_overview.html`）

本规范服务于阶段 4a（方案发散、合理性评估与人工停顿选型）。由 Agent 编写结构化 `work/model_routes.json`，再调用确定性脚本 `_shared/scripts/build_model_overview.py` 校验并渲染为离线单文件交互式 HTML：

```bash
python _shared/scripts/build_model_overview.py \
  --input work/model_routes.json \
  --out work/model_overview.html \
  --refs work/references.csv
```

> 首次需要快速获取完整合法 JSON 模板时，可运行：`python _shared/scripts/build_model_overview.py --emit-sample work/model_routes.json`。

## 1. JSON 顶层结构

| 字段 | 必填 | 说明 |
|---|---|---|
| `meta` | 是 | 赛题元信息：`problem_title`、`competition`、`mode`、`problem_openness`（`open \| semi_open \| closed`）、`time_budget_hours`、`core_contradiction`（一句话核心矛盾）、`data_summary`、`sub_questions`（含 `id / title / expected_deliverable / problem_tag`） |
| `award_benchmarks` | 开放/半开放题必填 | 往届类似题 O/F 奖或 COMAP 评委点评列表：每条含 `year_problem`、`award_level`、`evidence_type`（仅允许 `verified_paper` 或 `paradigm_synthesis`）、`source_url`（`verified_paper` 时必填）、`winning_hook`、`judge_pitfalls`、`transfer_to_current` |
| `literature_synthesis` | 建议 | S3 文献到路线的映射：`cite_key`（若 `references.csv` 存在须真实命中）、`core_method`、`used_in_routes`、`adaptation`、`rejected_reason` |
| `routes` | 是 | 候选建模路线数组：开放/半开放题 **≥ 3 条**（建议 3–4 条），封闭题 **≥ 2 条** |
| `agent_recommendation` | 建议 | `default_route_id`、`summary`、`open_questions`（需要用户拍板的 2–3 个核心权衡） |

## 2. 单条 `routes[i]` 字段与硬门禁

- **定位字段**：`id`（如 `R1`）、`name`、`tier`（`conservative | balanced | innovative | hybrid`）、`tagline`、`recommended`（bool）、`paradigm_tags`（≥ 2 个核心范式标签，非混搭路线两两 Jaccard 须 `< 0.80`）。
- **坐标与成本**：`innovation_score`（`1.0–5.0`）、`stability_score`（`1.0–5.0`）、`estimated_hours`、`o_award_hook`、`collision_risk`（`low | medium | high`）。
  - **正交发散硬门禁（≥3 条路线时）**：`max(innovation) - min(innovation) >= 1.5` 且 `max(stability) - min(stability) >= 1.0`，防止给出“换汤不换药的伪选项”。
- **实证与兜底**：`data_dependency`、`observable_proxy`（`innovation_score >= 4.0` 或任一维度 `RISK` 时必填）、`falsification_test`（必填）、`fallback_plan`（必填）。
- **6 维合理性评估 `rationality_audit`**：必须完整包含以下 6 个键，每键为 `{"score": 1..5, "status": "PASS|WARN|RISK", "rationale": "..."}`：
  1. `deliverable_fit`（题面与答案形态匹配）
  2. `data_identifiability`（数据可得性与参数可辨识）
  3. `first_principles`（第一性原理与数理自洽）
  4. `solver_stability`（求解稳定性与时间预算）
  5. `falsifiability`（可证伪性与 S6 验证路径）
  6. `differentiation`（评委区分度与防撞车）
- **逐小问设计 `sub_question_plan`**：必须覆盖 `meta.sub_questions` 全部 `id`，每项含 `qid`、`baseline`、`main_model`、`signature_upgrade`、`key_equations_html`（纯 Unicode/可读数学表达式，离线零依赖）、`outputs`。
- **耦合边 `coupling_edges`**：`[{"from": "Q1", "to": "Q2", "label": "..."}]`，用于自动生成 SVG 跨问耦合架构图。
- **评委挑刺与防御 `judge_critiques`**：`[{"weakness": "...", "defense": "..."}]`（高创新或含 `RISK` 路线至少 2 条）。
- **文献引用 `literature_refs`**：引用 S3 `references.csv` 中的 `cite_key` 列表。

## 3. S4a 硬停顿与用户回传协议

1. `build_model_overview.py` 退出码为 `0` 后，立即把 `work/run_manifest.yaml` 中 `S4_model_design` 置为 `WAITING_HUMAN`，注册 BLOCKING 审批 `S4a_route_selection`（`status: pending`），并把 `work/model_overview.html` 路径交给用户。
2. **禁止在用户确认前编写 `work/model_doc.md` 或任何求解代码**。
3. 用户在浏览器审核后可选择整套路线、按小问混搭路线或要求重新发散，通过页面底部按钮复制 `[S4a_ROUTE_DECISION]` 文本或导出 `route_decision.json` 回传。
4. Agent 收到确认后，更新 `run_manifest.yaml`（`decisions.model_route` 与 `S4a_route_selection = confirmed`），再进入 S4b 编写 `work/model_doc.md`（开头显式写明「已锁定路线：`R2` / `HYBRID(...)`」）。
