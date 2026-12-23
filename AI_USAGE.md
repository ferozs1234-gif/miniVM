# AI models and spend

All work was done in one chat in Kiro (the Kiro Crew dashboard), on
2026-12-23 between 18:29 and about 20:10 IST. The figures below count only
that chat. Kiro usage from other tasks that day is left out.

## Models

| Tool | Model setting | What it means |
|---|---|---|
| Kiro (Kiro Crew dashboard, KAS harness) | `auto` | Kiro's server picks the model for each request. The underlying model names are not shown to the user. |

No other AI tools or models were used. No subagents were started.

## Spend

The source is Kiro Crew's own usage log (`~/.kiro/crew/usage/tokens/2026-12-23.jsonl`),
filtered to this chat (`chat-1-1798030268`).

| Kiro session | Time (IST) | Credits | Peak context (tokens) |
|---|---|---|---|
| `sess_2f4cada4-7c2a-402e-abc5-157320711b44` | 18:29–18:56 | 10.55 | 133,744 |
| `sess_b3df10d3-be4e-47a1-8459-cf8d5846f47e` | 19:02–20:10 | 23.92 at 19:59, plus the final packaging turns | 201,508 |
| **Total** | | **about 34.5 credits** | |

The chat was split into two sessions when its context was compacted.

Kiro Crew also ran small background jobs in the same window: memory
consolidation, chat titles and tips, about 1.5 credits. They are not counted
above.

## Tokens

The harness logs credits, not token counts: the input and output token fields
for the `auto` model are 0 in the usage log. The session files
(`usage_summary` entries in `messages.jsonl`) give a model call count and a
context size per turn, so the count can be estimated:

| Measure | Value |
|---|---|
| Prompt turns | 14 |
| Model calls | 87 |
| Credits (the same records) | 34.47 |
| Input tokens, upper bound | about 6.8 million (each call × the turn's final context, at 4 characters per token) |
| Input tokens, likely | about 3–5 million, most of them cached reads of the same growing context |
| Output tokens | not reported; the code and replies written come to well under 100k |

These figures cover the chat up to the start of the packaging turn. That turn
adds a few more model calls.
