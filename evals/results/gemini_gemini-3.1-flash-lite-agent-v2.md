# Eval v2: gemini:gemini-3.1-flash-lite · mode=agent · schema=prompt · 2026-12-23

| Metric | Value |
|---|---|
| Execution accuracy | **71.4%** (14 cases) |
| Easy / medium / hard | 100.0% / 83.3% / 57.1% |
| Avg LLM steps / tool calls | 3.43 / 3.43 |
| Cases with a SQL error → recovered | 2 → 1 |
| Tokens in / out (total) | 104,510 / 3,058 |
| Avg seconds per question | 20.8 |

| Case | Difficulty | Result | Steps | SQL errors | Note |
|---|---|---|---|---|---|
| fb_tel_aviv_count | medium | ❌ | 2 | 0 | expected 1 rows, e.g. [(137,)]; got [(121,)] |
| fb_distinct_cities | hard | ✅ | 4 | 0 |  |
| fb_delivery_avg_rating | hard | ❌ | 3 | 0 | expected 1 rows, e.g. [(2.5309734513274336,)]; got [(2.5408163265306123,)] |
| fb_pct_no_rating | medium | ✅ | 2 | 0 |  |
| fb_anonymous_count | easy | ✅ | 2 | 0 |  |
| fb_lowest_segment | hard | ✅ | 3 | 0 |  |
| ship_split_lines | medium | ✅ | 2 | 0 |  |
| ship_fanout_category | hard | ❌ | 2 | 0 | expected 4 rows, e.g. [('Books', Decimal('402186.08'), Decimal('70660.72')), ('Sports', Decimal('7316477.75'), Decimal(' |
| ship_cost_pct_online | hard | ❌ | 6 | 1 | expected 1 rows, e.g. [(2.2108434162093116,)]; got [(1.6322379105348086,)] |
| ship_top_carrier_2024 | medium | ✅ | 5 | 0 |  |
| gross_revenue_2024 | medium | ✅ | 4 | 0 |  |
| discount_loss_2023 | medium | ✅ | 2 | 0 |  |
| unans_marketing | hard | ✅ | 8 | 3 |  |
| unans_employees | hard | ✅ | 3 | 0 |  |
