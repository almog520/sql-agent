# Lesson 9: A thin local UI, and why "localhost" is not automatically safe

## The concept

`sql-agent ui` is a **control panel**, not a second implementation. The page collects the
parameters, and a small local server starts the same command you would type:

```
form in the browser ──POST /api/run──► ui.py ──starts──► sql-agent eval --cases=v2 ...
        ▲                                │                      (child process)
        └────── log lines, every 1 s ────┘◄──────── its output ────────┘
```

It is like SQL Server Agent: the UI shows and starts jobs, but the job is still a script that
runs without it. This gives us three things:

- **One behavior.** The terminal, GitHub Actions and the UI all run the same command.
- **Isolation.** A run that crashes or hangs is a separate process, so you can stop it.
- **Easy tests.** Most of the UI is a function from form values to a list of arguments.

## Example: what can go wrong on localhost

While the page is open, any website in the same browser can also send requests to
`http://127.0.0.1:8501`. Here a request can spend API quota, so `ui.py` blocks three attacks:

| Attack | Example | Defense |
|---|---|---|
| Cross-site request (CSRF) | evil.com submits a hidden form to `/api/run` | Only `application/json` is accepted. A form can't send it, and the browser asks our permission first for a script (we never give it) |
| DNS rebinding | evil.com changes its DNS to 127.0.0.1 to read the replies | The `Host` header must be `127.0.0.1` or `localhost` |
| Command injection | Question: `x; rm -rf /` or `--db=other` | Arguments are a list with no shell, and `--` ends the options |

## Keep experiments apart from results

Reports used to have one file per model, mode and test set, so a quick 3-case try would
overwrite the committed 14-case result. UI runs now go to `evals/results/runs/<time>/`
(git-ignored). "Make official" copies one to `evals/results/`, and the server allows it only
when every case ran without an API error.

## Interview soundbite

"The UI is a thin layer that starts the same CLI as a child process, so there's no second code
path to test. I treated localhost as an attack surface, because any open website can reach it:
it checks the Host header, accepts only JSON, and never uses a shell."

## Quiz

1. Why does the UI start a child process instead of calling `run_eval()` directly?
2. The server listens only on 127.0.0.1. Why does it still need to check the `Host` header?
3. Why can't a 3-case run become the official report?

<details><summary>Answers</summary>

1. The behavior stays identical to the terminal, a run can be stopped at any point, and a
   crash in it doesn't take the page down.
2. The attacker's code runs inside *your* browser, which is on your computer and can reach
   127.0.0.1. With DNS rebinding, the page's own domain points there, and only the `Host`
   header shows it.
3. Its accuracy isn't comparable: 3/3 looks like 100%, but it covers a small, maybe easy, part
   of the set.

</details>
