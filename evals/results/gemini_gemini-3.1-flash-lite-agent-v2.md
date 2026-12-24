# Eval v2: gemini:gemini-3.1-flash-lite · mode=agent · schema=prompt · 2026-12-24

| Metric | Value |
|---|---|
| Execution accuracy | **92.9%** (14 cases) |
| Easy / medium / hard | 100.0% / 100.0% / 85.7% |
| Avg LLM steps / tool calls | 4.14 / 4.14 |
| Cases with a SQL error → recovered | 3 → 2 |
| Answers sent back for unsupported numbers / still unsupported | 2 / 0 |
| Tokens in / out (total) | 144,437 / 4,559 |
| Avg seconds per question | 54.36 |

| Case | Difficulty | Result | Steps | SQL errors | Note |
|---|---|---|---|---|---|
| fb_tel_aviv_count | medium | ✅ | 6 | 0 |  |
| fb_distinct_cities | hard | ✅ | 4 | 0 |  |
| fb_delivery_avg_rating | hard | ✅ | 5 | 0 |  |
| fb_pct_no_rating | medium | ✅ | 2 | 0 |  |
| fb_anonymous_count | easy | ✅ | 2 | 0 |  |
| fb_lowest_segment | hard | ✅ | 3 | 0 |  |
| ship_split_lines | medium | ✅ | 2 | 0 |  |
| ship_fanout_category | hard | ✅ | 5 | 0 |  |
| ship_cost_pct_online | hard | ✅ | 8 | 1 |  |
| ship_top_carrier_2024 | medium | ✅ | 2 | 0 |  |
| gross_revenue_2024 | medium | ✅ | 3 | 0 |  |
| discount_loss_2023 | medium | ✅ | 2 | 0 |  |
| unans_marketing | hard | ❌ | 8 | 4 | should abstain (no such data); got  |
| unans_employees | hard | ✅ | 6 | 3 |  |
