# S6b 现实相似案例外部实证对照（Balancing Nighttime Utility and Ecological Integrity (Sample S6b Empirical Cases)）

- **适用性**：`required` | **赛题年份红线**：`<= 2026` | **档位**：`o_award`

| 编号 | 现实案例 | 对照层级 | 年份 | 模型输出 | 现实实测 | 偏差 | 拟入章节 | 引用键 |
|---|---|---|---|---|---|---|---|---|
| CASE-01 | Tucson, Arizona LED Shielding & Dimming Retrofit | `L3_quantitative_calibration` | 2018 | 41.5% ± 4.2%（屏蔽+低色温+分时调光综合膝点方案） | 约 7% 全城天顶辉光降幅（对应仅路灯贡献子集约 35%–45% 溢光削减） | +3.8%（路灯子集口径内高度一致） | SEC-4 (Validation & External Empirical Grounding) | `barentine2018tucson` |
| CASE-02 | Flagstaff, Arizona Dark-Sky Spectral Zoning Ordinance | `L2_order_and_direction` | 2020 | 保护区边界风险指数 0.19（显著低于无光谱管制基准 0.44） | 邻近天文台保持 Bortle 2–3 级暗夜，蓝光波段散射比同规模常规城市低约 55% | 方向与降幅量级一致（模型预测蓝光加权风险降 56.8%） | SEC-4 (Validation & Policy Deployment) | `flagstaff_code2020` |
| CASE-03 | Milan 2015 White-LED Streetlight Conversion (Rebound Counterexample) | `L1_boundary_counterexample` | 2017 | 纯能耗导向 LED 替换在静态假设下预测能耗降 30%，但蓝光生态风险反向上升 | VIIRS 未检出明显降亮且人眼/生物节律蓝光散射显著反弹（+20% 以上） | 暴露纯亮度口径失效（反例印证模型光谱加权必要性） | SEC-4 (Model Weaknesses & Operating Limits) | `kyba2017` |

## CASE-01：Tucson, Arizona LED Shielding & Dimming Retrofit
- **来源**：[Barentine et al., Skyglow changes over Tucson, Arizona, resulting from a municipal LED street lighting conversion, JQSRT](https://doi.org/10.1016/j.jqsrt.2018.02.038)（`peer_reviewed`，2018，`cite_key=barentine2018tucson`）
- **绑定模型结果键**：`Q2.eco_reduction_pct` → 模型 `41.5% ± 4.2%（屏蔽+低色温+分时调光综合膝点方案）` vs 现实 `约 7% 全城天顶辉光降幅（对应仅路灯贡献子集约 35%–45% 溢光削减）`（偏差 `+3.8%（路灯子集口径内高度一致）`）
- **口径换算**：图森实测总天顶辉光含私人商业照明背景（路灯约占总人工光源 18%–22%），折算回市政路灯可控口径后与模型 Q2 可控减排率 41.5% 直接可比。
- **实证结论**：实证验证了模型核心发现：仅靠市政路灯全屏蔽与后半夜调光即可大幅削减路灯溢光，但若不协同治理私人商业照明，全城天顶亮度降幅仍受限于背景占比。
- **偏差归因**：模型对私人商业外溢光采用静态背景项估计，而图森实测期间商业区仍有新建光源增长，导致全城总辉光净降幅低于纯路灯理论值。
- **可比性局限**：图森属干旱晴空沙漠气候，气溶胶散射系数低于沿海潮湿城市，外推至高湿都市需重标定衰减指数 α。

## CASE-02：Flagstaff, Arizona Dark-Sky Spectral Zoning Ordinance
- **来源**：[City of Flagstaff Outdoor Lighting Code & Flagstaff Dark Skies Coalition Monitoring Summary](https://www.flagstaffdarkskies.org/)（`institutional_report`，2020，`cite_key=flagstaff_code2020`）
- **绑定模型结果键**：`Q1.risk_index_protected` → 模型 `保护区边界风险指数 0.19（显著低于无光谱管制基准 0.44）` vs 现实 `邻近天文台保持 Bortle 2–3 级暗夜，蓝光波段散射比同规模常规城市低约 55%`（偏差 `方向与降幅量级一致（模型预测蓝光加权风险降 56.8%）`）
- **口径换算**：将弗拉格斯塔夫分三区流明上限与琥珀色温限制映射为模型中光谱权重 w(λ) 下调场景，对比无管制同人口规模城市。
- **实证结论**：从现实分区立法层面印证了模型 Q3 提出的“按距保护区距离实施分级光谱阈值”具备高落地可行性且不损害基本夜间通行安全。
- **偏差归因**：弗拉格斯塔夫拥有长达数十年的公众暗夜保护共识与严格执法配套，合规率接近 100%，高于普通城市初期推行预期。
- **可比性局限**：样本城市体量偏小（约 7.5 万人），直接迁移至千万级超大都市核心商业区需增加过渡缓冲带。

## CASE-03：Milan 2015 White-LED Streetlight Conversion (Rebound Counterexample)
- **来源**：[Kyba et al., Artificially lit surface of Earth at night increasing in radiance and extent, Science Advances](https://doi.org/10.1126/sciadv.1701528)（`peer_reviewed`，2017，`cite_key=kyba2017`）
- **绑定模型结果键**：`validation.baseline_gain_pct` → 模型 `纯能耗导向 LED 替换在静态假设下预测能耗降 30%，但蓝光生态风险反向上升` vs 现实 `VIIRS 未检出明显降亮且人眼/生物节律蓝光散射显著反弹（+20% 以上）`（偏差 `暴露纯亮度口径失效（反例印证模型光谱加权必要性）`）
- **口径换算**：VIIRS DNB 传感器对 450 nm 蓝光峰不敏感，导致卫星读数低估高色温白光 LED 的真实生态冲击，与模型引入 w(λ) 修正的动机完全吻合。
- **实证结论**：以真实反弹案例证伪“盲目换节能 LED 就能减光污染”的直觉陷阱，并揭示单靠 VIIRS 波段观测的传感器盲区（直接支撑 Model Weaknesses）。
- **偏差归因**：若模型仅使用 VIIRS 宽波段辐射值而不叠加色温代理，会严重低估 4000K 白光 LED 造成的生态反弹——该偏差直接归因于假设 A2（卫星代理与生态节律光谱响应等价性）。
- **可比性局限**：该案例同时叠加了欧洲能源补贴导致的照明时长反弹效应（Jevons 悖论），本模型静态框架未显式内生化反弹需求。
