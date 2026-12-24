# Eval v1: gemini:gemini-3.1-flash-lite · mode=agent · schema=prompt · 2026-12-24

| Metric | Value |
|---|---|
| Execution accuracy | **100.0%** (25 cases) |
| Easy / medium / hard | 100.0% / 100.0% / 100.0% |
| Avg LLM steps / tool calls | 2.48 / 2.48 |
| Cases with a SQL error → recovered | 0 → 0 |
| Answers sent back for unsupported numbers / still unsupported | 3 / 0 |
| Tokens in / out (total) | 142,683 / 6,600 |
| Avg seconds per question | 41.2 |

| Case | Difficulty | Result | Steps | SQL errors | Note |
|---|---|---|---|---|---|
| customers_count | easy | ✅ | 2 | 0 |  |
| electronics_products | easy | ✅ | 2 | 0 |  |
| revenue_2024 | easy | ✅ | 2 | 0 |  |
| online_lines | easy | ✅ | 6 | 0 |  |
| customers_per_segment | easy | ✅ | 2 | 0 |  |
| returns_per_reason | easy | ✅ | 2 | 0 |  |
| revenue_by_category_2023 | medium | ✅ | 2 | 0 |  |
| top_customer_country | medium | ✅ | 2 | 0 |  |
| monthly_revenue_2024 | medium | ✅ | 2 | 0 |  |
| top5_products_qty | medium | ✅ | 2 | 0 |  |
| avg_discount_channel | medium | ✅ | 2 | 0 |  |
| profit_by_region_2024 | medium | ✅ | 2 | 0 |  |
| top_store_q4_2024 | medium | ✅ | 2 | 0 |  |
| weekend_share_2024 | medium | ✅ | 3 | 0 |  |
| customers_with_returns | medium | ✅ | 2 | 0 |  |
| refund_pct_by_category | hard | ✅ | 2 | 0 |  |
| yoy_growth_by_category | hard | ✅ | 2 | 0 |  |
| top3_israel_customers | hard | ✅ | 3 | 0 |  |
| books_lapsed_customers | hard | ✅ | 3 | 0 |  |
| avg_rev_per_customer_segment | hard | ✅ | 2 | 0 |  |
| best_electronics_month_2024 | hard | ✅ | 2 | 0 |  |
| enterprise_share_2024 | hard | ✅ | 3 | 0 |  |
| cumulative_revenue_2023 | hard | ✅ | 2 | 0 |  |
| cross_country_buyers | hard | ✅ | 3 | 0 |  |
| most_returned_subcategory | hard | ✅ | 5 | 0 |  |
