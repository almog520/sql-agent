# Lesson 1 — Tool use and the agent loop

## The idea

An LLM only produces text. It cannot run SQL. **Tool use** (also called *function calling*)
lets it *ask* your program to run a function:

1. You describe tools to the model: a name, a description, and a JSON schema for the arguments.
2. The model answers either with normal text, or with a **tool call**:
   `run_sql({"sql": "SELECT COUNT(*) FROM dim_customer"})`.
3. **Your code** runs the function and sends the result back as a **tool result**.

An **agent** is this in a loop: the model sees each result and decides the next step, until it
calls `final_answer` (or a step budget runs out). The model chooses *what* to do; your code
decides *whether it's allowed* and *executes* it.

## Example from this repo

Question: *"How many customers are in Israel?"*

```
step 1  LLM  → run_sql("SELECT COUNT(*) FROM dim_customer WHERE country = 'israel'")
        code → "count_star()\n0\n(1 row)"                # 0? suspicious
step 2  LLM  → run_sql("SELECT DISTINCT country FROM dim_customer")
        code → "France, Germany, Israel, UK, USA"            # ah, capital I
step 3  LLM  → final_answer(sql="... WHERE country = 'Israel'", answer="There are 120 customers.")
        code → validates + runs the SQL → "Accepted." → loop ends
```

Where it lives:
- `src/sql_agent/tools.py` → `TOOL_SPECS` (the descriptions the model reads) and `ToolExecutor`.
- `src/sql_agent/agent.py` → `SQLAgent.ask()` (the loop, ~40 lines).

The loop in pseudo-code — this is the whole trick:

```python
history = [question]
for step in range(max_steps):
    turn = llm.chat(system_prompt, history, tools)
    history.append(turn)
    if not turn.tool_calls:  # model answered in text → stop
        break
    results = [run_tool(call) for call in turn.tool_calls]
    history.append(results)  # model will see them next step
    if final_answer_accepted:
        break
```

Notice: the LLM is **stateless**. Every call sends the *whole* history again. That's why long
loops cost more tokens with each step, and why there's a `max_steps` budget.

## Interview soundbite

> "The model never touches the database. It emits structured tool calls; my code validates and
> executes them and feeds results back. The loop has a step budget, and every tool error is
> returned to the model as data so it can recover."

## Quiz

1. In the agent loop, who actually executes the SQL — the LLM provider or your program?
2. Why does each step of the loop get more expensive (more input tokens) than the previous one?
3. What two things stop the loop in this project?

<details><summary>Answers</summary>

1. Your program (`ToolExecutor`). The model only returns a request: tool name + JSON arguments.
2. The model is stateless: each request re-sends the full history (question, all previous tool
   calls and all their results), and the history grows every step.
3. An accepted `final_answer` call (or a plain text reply with no tool call), and the
   `max_steps` budget. (A refusal or API error also ends it.)
</details>
