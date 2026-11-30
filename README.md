# LLM Log Triage Agent (Java)

An agent that investigates a production incident across four services — ~44,000 log lines, ~6 MB — and reports a root cause with the evidence it used. Built with the Anthropic Java SDK, with token and cost telemetry on every model call.

> Scaffold and synthetic incident data were generated with Claude. Stage 2 onward — the agent loop, tool layer, structured output, telemetry and all experiments — is my own work.

## The demo

Ask one question:

> Payments started failing around 14:00. What happened?

The agent decides what to look at. Given three log tools and no hints, it searched `gateway.log`, found the connection pool saturated at `active=20/20`, and tied it to the payments errors through a single shared trace id — correlating two services without being told they were related.

Later stages went one step further. With an aggregation tool (`count_matches`), the agent compares request rates before and after the onset, sees charge traffic roughly quadruple at 13:55, and traces it to the trigger: a marketing campaign activated at 13:54:20. It does not do this every time, and measuring how often it does is what the eval stage is for.

It returns a validated structure, not prose:

```json
{
  "severity": "HIGH",
  "first_seen": "ISO timestamp or null",
  "affected_services": ["..."],
  "root_cause_guess": "string or \"unknown\"",
  "evidence": ["file:line or quoted log line"],
  "suggested_action": "string",
  "metrics": ["before → after numbers that support the claim"]
}
```

Two of the four runbook pages in the dataset are decoys, and two error codes in the logs are false leads. Every claim in `evidence` is checked back against the source logs, so a hallucinated line fails verification rather than reaching the report.

## What I measured

The point of building this in stages was to instrument each one rather than trust it. Findings so far:

| Finding                                                | Detail                                                                                                                                                  |
|--------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------|
| Hidden thinking tokens can eat the whole output budget | Produces an empty answer with `stop_reason=max_tokens` — looks like a model failure, is actually a budget accounting problem                            |
| Cost per investigation                                 | ~$0.001 for a single Haiku 5.5 call; ~$0.008 for a five-turn tool-using investigation; ~$0.022 for a full investigation (~9 turns, ~200K cumulative input tokens) |
| Tokenizer changes are not free                         | The same text costs ~30% more tokens on Haiku 5.5 than on 4.5                                                                                           |
| Prompt overhead is measurable                          | Two few-shot examples ≈ 500 tokens; the output schema ≈ 500 tokens                                                                                      |
| Agent cost is driven by accumulated tool results       | Input tokens per turn across one investigation: 2,133 → 6,406 → 17,366 → 18,268 → 20,353. The API is stateless, so every turn resends the whole history |
| Few-shot examples behave differently by source         | Examples drawn from the *same* incident get copied verbatim into the answer; examples from a *different* incident set conventions instead               |
| `temperature` is gone from the API                     | Rejected with "Extra inputs are not permitted", including on older models                                                                               |
| One run is not a result | The same code found the trigger in 1/5 runs in one batch and 8/10 in another. Claims need 15–25 runs; the stage 4 baseline is 25 runs (trigger found 64%) |
| The search tool hid the evidence | 0/5 runs found the trigger even though the model searched for it: a case-sensitive regex, and truncated results flooded by health-check lines. Changing the tool's truncation message (per-file match counts), not the prompt, raised it to 7/10 |
| Models fabricate evidence | A run cited a log line that does not exist: a real line with its timestamp changed. A schema guarantees shape, not truth; a verbatim check against the logs now gates the score |
| Models miscount | The tool returned 57 lines; the model reported 60. Counts should come from tools, not from the model reading a list |
| Cheaper per run is not cheaper per answer | Clearing old tool results cut input tokens ~37% and cost per run ~30%, but halved the pass rate: cost per correct answer rose from ~$0.037 to ~$0.050 |

## How it works

```
src/main/java/i/m/clean/coder/triage/
  LogFiles / LogUtils / LogFilesSmokeTest   Log access: list, regex search, line ranges, time windows.
                                            Evidence verification. Runs with no API key.
  ToolUtils                                 Tool schemas: list_files, search_logs, read_lines, count_matches
  IncidentSummary / IncidentSeverity        The answer as a Java record; field descriptions
    / Nullable                              generate the JSON schema
  ModelPricing / TriageUtils / Telemetry    Per-call cost from a price table; per-turn and cumulative
                                            tokens, latency and cost
  RunResult / EndedBy                       Eval scoring per run (mechanism / trigger / grounded),
                                            pass rate and cost per correct answer
  ContextStrategy / Step / ToolCall         What history is sent each turn (KeepAll, ClearOld)
  Stage1* … Stage5*                         Each stage runnable on its own, for comparison
  Day1Batch                                 Message Batches API experiment

data/logs/        gateway, payments, orders, auth — 12:00–16:00
data/runbooks/    Four pages; one holds the real fix
answers/          Ground truth, held back for the eval stage
mcp_server/       MCP server (Python, stdio) exposing the log search to Claude Code
.claude/          Claude Code settings: tool permissions + a hook that guards the ground truth
.mcp.json         Project-scope registration of the MCP server
```

Design decisions worth noting:

- **Tool errors are results, not exceptions.** Returned with `is_error` so the model can correct its own regex instead of the run dying.
- **Truncation is announced.** Tool results are capped, and the result tells the model it was cut, so it can ask for more rather than reasoning from a silent partial.
- **The loop was written by hand** before reading the SDK's tool runner, to understand `tool_use` / `tool_result` id matching rather than inherit it.
- **Structured output three ways** — prompt-only, few-shot, and schema-enforced — kept side by side so the trade-offs are measurable rather than assumed.
- **Budgets live in the loop.** A turn cap plus token and cost budgets; when one is hit, the agent is told to answer now and tools are switched off, so a run ends with a partial answer instead of nothing.
- **History is rebuilt every turn.** The conversation is kept in the agent's own list and sent through a strategy, so what the model sees each turn can be changed (and measured) without touching the loop.

## Instrumentation

Every model call reports input and output tokens, `stop_reason`, latency and computed cost; tool-using runs report this per turn. Evidence lines are verified against the logs on every answer.

The repeat-run scorer (stage 4) runs the agent N times and reports a distribution instead of one impression: pass rate, a score per criterion (found the mechanism, found the trigger, evidence verbatim), turns, tokens, cost per run and per correct answer, and how many runs a budget cut short.

Still to come: OpenTelemetry spans per model call and per tool call, using the GenAI semantic conventions, so an investigation reads as a trace rather than a console dump.

## Run it

Requires **JDK 17 exactly** (not 18+) and Maven 3.9+. The build enforces this.

```bash
export JAVA_HOME=$(/usr/libexec/java_home -v 17)
export ANTHROPIC_API_KEY=sk-ant-...        # never in code
```

Check the log helpers — no API key needed:

```bash
mvn -q compile exec:java -Dstage=i.m.clean.coder.triage.LogFilesSmokeTest
```

Run the first stage:

```bash
mvn -q compile exec:java
```

Run the eval (10 runs; optional args: model, max tokens, input-token budget, cost budget in USD):

```bash
mvn -q compile exec:java -Dstage=i.m.clean.coder.triage.Stage4Accuracy -Dexec.args="10"
```

Haiku is the default; switch models only to compare quality. If Maven can't resolve the SDK, update `anthropic.version` in `pom.xml` to the current release.

Formatting is enforced by Google Java Format via `fmt-maven-plugin` — `mvn verify` fails on unformatted files, `mvn fmt:format` fixes them.

## Use the log tools from Claude Code (MCP)

The log search is also exposed as an MCP server, so Claude Code (or any MCP client) can investigate the incident with it.

```bash
# 1. A Python environment for the server (Python 3.10+), kept inside the repo
python3 -m venv .venv
source .venv/bin/activate
pip install mcp            # mcp 2.x (MCPServer API)

# 2. Check the server starts on its own: it waits silently on stdin (Ctrl+C to stop)
.venv/bin/python mcp_server/log_triage_mcp.py
```

The server is already registered for this project in `.mcp.json`. It was added with:

```bash
claude mcp add --scope project log-triage -- .venv/bin/python mcp_server/log_triage_mcp.py
```

Start `claude` in the repo root, approve the `log-triage` server when asked, and check `/mcp` (it should show *connected* with its tools).

What is configured in `.claude/settings.json`:

- **Permissions.** `mcp__log-triage__search_logs` is allowed without a prompt. `restart_service` is a fake "dangerous" tool kept for testing; it is denied, which removes it from the tools the model is offered.
- **Ground-truth guard.** A `PreToolUse` hook blocks `Edit`, `Write` and `Bash` calls that would modify `data/logs/`, `answers/`, or the hook and settings files themselves.

Things worth knowing:

- With the stdio transport, **stdout is the protocol channel**. The server logs to stderr and to `mcp_server/audit.log`, never to stdout.
- The audit log records every call's inputs and result size (`total`, `returned`). That is how a model miscount was caught: the server returned 57 lines and the model reported 60. Counts should come from the tool, not from the model reading a list.

## Build log

Built in stages, each one instrumented and then deliberately broken to find its failure modes. Stages 1–4 are complete: the first call and token accounting, structured output three ways, the tool-use loop, and a multi-run eval with graded scoring. Stage 5 (context engineering) is in progress: clearing old tool results cuts cost, but so far it has also cut accuracy. Next is an interleaved A/B test, with telemetry for whether the agent ever saw the trigger, to separate a real effect from noise. Side experiments: the Message Batches API, Claude Code project context and hooks, and an MCP server.

- **[NOTES.md](NOTES.md)** — the experiment log. Every finding as expected / observed / why / lesson, including the measurements that turned out to be wrong and what the mistake was.
- **[STAGES.md](STAGES.md)** — the build plan: what each stage adds, and how each one gets broken on purpose.

## License

MIT
