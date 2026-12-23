# Lesson 7: Grounded answers (does the text match the data?)

## The concept

Execution accuracy checks the agent's **SQL result**. But a user reads the **text answer**.
These are two different outputs, and they can disagree. An answer is **grounded** (also called
*faithful*) when every claim in it is supported by the data the agent retrieved. A number in
the text that no query produced is a **hallucination**, even when the SQL is right.

## Example from this repo (eval v2, run #11)

```
final SQL:  SELECT count(*) FROM stg_customer_feedback WHERE city_raw ILIKE 'Tel Aviv%' ...
result:     121
answer:     "There are 128 feedback entries from Tel Aviv."
```

The scorer only compared 121 with the gold 137, so it never noticed that the text said 128.

## The fix: a cheap check inside the `final_answer` tool

`tools.ungrounded_numbers(answer, result)` pulls every number out of the text and looks for
it in the final result. It is lenient: it allows rounding ("$7.32 million" for 7,316,477.75),
percents of fractions, the row count, years and small numbers like "top 3". If a number isn't
found, the tool returns an error **once** ("these numbers are not in your result: 128"), so the
model can fix it. That's the same self-correction pattern as a SQL error. A second time it
accepts the answer and records it, because a heuristic must never trap the agent in a loop.

Tested on 39 real past answers, it flagged the real "128" mistake. It also flagged one
correct answer whose text quoted numbers from an earlier query, which costs one extra step.
That's a trade-off worth stating: **a guardrail with false positives should be cheap when
it's wrong** (here: one extra step, never a failed answer).

## Interview soundbite

"Execution accuracy grades the SQL, but users read the sentence. I found a case where the
SQL said 121 and the text said 128, so I added a grounding check to the final-answer tool: it
sends the answer back once if it contains a number that isn't in the result."

## Quiz

1. The SQL result is correct, but the answer text has a wrong number. Does execution
   accuracy catch it? Why or why not?
2. Why does the check send the answer back only once, instead of every time?
3. Name a correct answer that a naive "every number must be in the result" rule would reject.

<details><summary>Answers</summary>

1. No. It compares only the SQL result with the gold result; the text is never checked.
2. It's a heuristic and can be wrong (false positives). Bouncing forever could trap a correct
   agent in a loop until it runs out of steps; once is enough to fix a real mistake.
3. "Revenue was $7.3 million" (rounded), "2.2%" when the result is 0.022, "the top 3", or a
   year in the text, like 2024.

</details>
