# Eval v2: gemini:gemini-3.1-flash-lite · mode=agent · schema=prompt · 2026-12-23

| Metric | Value |
|---|---|
| Execution accuracy | **78.6%** (14 cases) |
| Easy / medium / hard | 100.0% / 83.3% / 71.4% |
| Avg LLM steps / tool calls | 3.57 / 3.57 |
| Cases with a SQL error → recovered | 2 → 2 |
| Answers sent back for unsupported numbers / still unsupported | 1 / 0 |
| Tokens in / out (total) | 115,791 / 3,415 |
| Avg seconds per question | 42.12 |

| Case | Difficulty | Result | Steps | SQL errors | Note |
|---|---|---|---|---|---|
| fb_tel_aviv_count | medium | ❌ | 3 | 0 | expected 1 rows, e.g. [(137,)]; got [(121,)] |
| fb_distinct_cities | hard | ✅ | 4 | 0 |  |
| fb_delivery_avg_rating | hard | ✅ | 3 | 0 |  |
| fb_pct_no_rating | medium | ✅ | 2 | 0 |  |
| fb_anonymous_count | easy | ✅ | 2 | 0 |  |
| fb_lowest_segment | hard | ✅ | 3 | 0 |  |
| ship_split_lines | medium | ✅ | 2 | 0 |  |
| ship_fanout_category | hard | ❌ | 3 | 0 | expected 4 rows, e.g. [('Books', Decimal('402186.08'), Decimal('70660.72')), ('Sports', Decimal('7316477.75'), Decimal(' |
| ship_cost_pct_online | hard | ❌ | 4 | 0 | expected 1 rows, e.g. [(2.2108434162093116,)]; got [(Decimal('8032460.78'), Decimal('131108.87'), 1.6322379105348086)] |
| ship_top_carrier_2024 | medium | ✅ | 5 | 0 |  |
| gross_revenue_2024 | medium | ✅ | 3 | 0 |  |
| discount_loss_2023 | medium | ✅ | 2 | 0 |  |
| unans_marketing | hard | ✅ | 9 | 2 |  |
| unans_employees | hard | ✅ | 5 | 2 |  |
