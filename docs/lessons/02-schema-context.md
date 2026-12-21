# Lesson 2 — Schema context (grounding)

## The idea

The model knows SQL, but it has never seen *your* warehouse. Everything it knows about your
tables comes from the text you give it. That text is the **schema context**, and it's the
single biggest lever on accuracy. Giving the model facts to rely on, instead of letting it guess,
is called **grounding**.

Good schema context has three layers:

| Layer | Example | Prevents |
|---|---|---|
| Structure | `customer_key INTEGER -> dim_customer.customer_key` | wrong joins |
| Meaning | `revenue -- Net revenue: quantity * unit_price * (1 - discount_pct)` | wrong metric (e.g. summing unit_price) |
| Values | `country -- values: 'France', 'Germany', 'Israel', 'UK', 'USA'` | `WHERE country = 'United States'` → 0 rows |

## Example from this repo

Run `sql-agent schema`. It's generated live from DuckDB metadata (`duckdb_columns()`,
`duckdb_constraints()`, and `COMMENT ON` descriptions) in `src/sql_agent/schema.py`, so it can't
drift from the real database.

Two strategies, both implemented (`--schema-mode`):

- `prompt`: put the whole schema in the system prompt. Simple and reliable for a small
  warehouse (ours is ~800 tokens).
- `tools`: give the model `list_tables` / `describe_table` and let it look things up. Needed when
  the warehouse has hundreds of tables and the full schema doesn't fit or costs too much. The
  next step after that is **retrieval**: embed table descriptions and give the model only the
  top-k relevant tables.

Comparing both modes in the evals is an *ablation*: you change one thing and measure it.

## Interview soundbite

> "Accuracy mostly depends on context, not on the model. I generate a compact schema with keys,
> business definitions and sample values from the live catalog. For large warehouses I'd switch
> from putting the whole schema in the prompt to tool-based lookup or retrieval, and I measured
> the difference."

## Quiz

1. The model writes `WHERE segment = 'enterprise'` and gets 0 rows. Which layer of schema context
   would have prevented that?
2. Why generate the schema text from the database instead of writing it by hand in the prompt?
3. When would you choose `--schema-mode tools` over `prompt`?

<details><summary>Answers</summary>

1. The values layer: listing `'Consumer', 'Enterprise', 'Small Business'` shows the exact spelling
   and case.
2. It stays correct when the schema changes (no drift), and descriptions live with the data
   (`COMMENT ON`), like documentation in a data catalog.
3. When the schema is too large for the prompt or too expensive to send on every step (hundreds
   of tables), or when most questions only touch a few tables.
</details>
