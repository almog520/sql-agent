# Lesson 10: Run-to-run variance (is 93% real?)

## The concept

The same agent, on the same questions, can get a different score on every run. Three reasons:
- **Sampling:** the model picks each word with some randomness, so it may write a different
  query each time.
- **Long chains amplify it:** one different early step (exploring `dim_product` instead of
  the join key) leads to a different query, and a different result.
- **The provider varies too:** 503/504 errors and slow replies cause timeouts, and timeouts
  count as failures.

So a single run is **one sample**, not *the* score. Before you say "my change improved
accuracy from 79% to 93%", ask: how much does the score move when I change *nothing*?

## The numbers in our case

v2 has 14 cases, so **one case = 7.1 points**. Going from 79% to 93% is 11 → 13 cases. That's
only 2 cases, and our one miss (`unans_marketing`) had passed in earlier runs. Without
repeats, we can't tell an improvement of 14 points from a lucky run.

## Example: what a repeat report shows

```
sql-agent eval --cases v2 --repeat 3

| Mean accuracy | 90.5% (std 3.4) |
| Range         | 85.7% – 92.9%   |
| Each run      | 92.9%, 85.7%, 92.9% |
| Always pass / flaky / always fail | 12 / 2 / 0 |

| Case            | Passed | Failures   |
| unans_marketing | 2/3    | 1× timeout |
| ship_cost_pct   | 2/3    | 1× wrong answer |
```

(Illustrative numbers. The real ones go in the README once the run is done.)

Three groups mean three different actions:
- **Always fail:** a real weakness. Fix it, like we did with fan-out.
- **Flaky:** sometimes right. Read the traces of both outcomes to see where they split.
- **Failure type:** a timeout is an infrastructure problem; a wrong answer is a reasoning
  problem. Mixing them into one number hides which one you have.

## Rules of thumb

- A change smaller than the run-to-run range is **not** an improvement yet.
- Report the **mean and the range** (or each run), not the best run.
- On a small test set, think in cases: "13/14 vs 11/14" is clearer than "93% vs 79%".
- To shrink the noise: more runs, more cases, or temperature 0. A lower temperature reduces
  sampling noise, but not provider timeouts.

## Interview soundbite

"After iteration 2, my agent scored 93% in a single run. With only 14 cases, one case is 7
points, so I added a `--repeat` option: it reports the mean, the range, and which cases are
flaky, and it separates timeouts from wrong answers. Then I claimed only the improvement
that held up across runs."

## Quiz

1. v2 has 14 cases. How many points does one case move the score, and why does that matter?
2. A case passes in 2 of 3 runs. Is it fixed? What would you look at next?
3. Why separate "timeout" from "wrong answer" in the report?

<details><summary>Answers</summary>

1. About 7.1 points (100 / 14). A single flaky case can look like a big improvement or drop,
   so one run can't support a claim of a few points.
2. No, it's flaky. Compare the traces of a passing run and a failing run, and find the
   step where they split (which query it explored, or whether it timed out).
3. They have different causes and fixes: a timeout comes from the provider or the time
   budget (infrastructure), and a wrong answer comes from the agent's reasoning (prompt,
   tools, checks).

</details>
