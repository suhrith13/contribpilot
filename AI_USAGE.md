# AI usage

## Tools used

- **Claude** for design discussion, writing most of the first draft of the code, tests and docs, and reviewing it.
- **Gemini (free tier)** inside the product, as the model behind the Planner, Coder, Reviewer and Follow-up agents.
- **Local models** (`bge-small-en-v1.5`, `ms-marco-MiniLM-L-6-v2`) for code search, not generative AI.

## Things the AI got wrong, and how they were fixed

1. **A tool argument collided with the helper's own parameter.** The MCP helper was `call_tool(name, **arguments)`,
   and the `find_symbol` tool also takes a `name` argument, so the call crashed with
   "got multiple values for argument 'name'". The graph test caught it. Fix: the helper's parameter is now `tool_name`.

2. **Follow-up changes would have updated the public PR before approval.** The first version pushed review fixes
   straight to the PR branch, so maintainers would have seen unapproved code. Fix: follow-up work goes to a private
   `-next` branch, and `publish` moves the PR branch to it only after Gate 2. A test checks that `promote_branch`
   is not called before approval.

3. **Keyword search missed obvious matches and gave different results on each run.** It used Postgres's `simple`
   text config, so "retry" did not match "retrying", and ties in the ranking were ordered randomly, which made eval
   scores change between runs. Fix: the `english` config (stemming), with chunk id as a tie-breaker.
   Keyword hit@5 went from 0.7 to 0.8, and results are now repeatable (see EVAL_REPORT.md).

Smaller ones, also fixed:

- MCP tool errors came back as a generic "Error executing tool". Tools are now wrapped so the real message comes through.
- Resuming a LangGraph node re-runs it from the start, so dispatching tests and waiting for them had to become two nodes.
- With an empty `TICK_SECRET`, an empty header matched it. Empty secrets now reject everything, and the JWT key
  must be at least 32 characters.
- The default model alias `gemini-flash-latest` didn't exist for free-tier keys (404). The live evals caught it;
  I listed the models my key can use and set `gemini-2.5-flash` explicitly.
- `gemini-3.7-flash` returned 503 (overloaded) on the free tier, so I switched to `gemini-2.5-flash`.
- 3 of 12 live tasks failed because the Coder added test files the Planner hadn't listed; the plan guardrail
  blocked them as intended.
- My first push was rejected because I had edited a file on GitHub; fixed with `git pull --rebase`.
- Render couldn't reach MongoDB until I allowed `0.0.0.0/0` in Atlas network access.
