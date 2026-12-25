# mcp-scope-splitter

## The problem

An MCP server that can add a to-do often ships in the same bundle as one that can
read and delete every to-do. Whoever connects it gets all of that access, even
when all they wanted was quick capture.

The fix is to split tools by permission: a **write-only** capture server that is
reasonable to expose more widely, and a **full** server that stays on your own
machine. This tool reads a server's tool list and proposes that split.

It only analyses JSON. It does not generate, run or enforce a server, and makes
no network calls.

![Audit view showing tool counts, warnings and the write-only and full split](docs/screenshot-audit.png)

## Usage

Python 3.10+, standard library only.

```sh
python3 mcp_scope_splitter.py examples/todo-tools.json
python3 mcp_scope_splitter.py examples/todo-tools.json --json
python3 mcp_scope_splitter.py examples/todo-tools.json --fail-on full-access
```

| Exit code | Meaning |
|-----------|---------|
| 0 | Audit completed |
| 1 | Bad input or bad command line |
| 2 | `--fail-on full-access` was given and read is mixed with write or destructive |

For CI, note that **unknown tools do not trigger exit 2**. Check
`counts.unknown` in the `--json` output if unknowns should fail your build.

### Web page

Open `index.html` in a browser (a `file://` path works), paste your JSON and click
**Audit**. It applies the same rules as the CLI.

![Write-only server proposal listing only write tools](docs/screenshot-write-only.png)

## Input format

A JSON list of tools, or an MCP `tools/list` result, `{"tools": [...]}` (the full
JSON-RPC response with `result.tools` also works).

```json
{"tools": [
  {"name": "create_todo",
   "description": "Create a new to-do.",
   "annotations": {"readOnlyHint": false, "destructiveHint": false},
   "inputSchema": {"type": "object"}}
]}
```

`name` is required and unique. `description`, `annotations` and `inputSchema` are
optional. `inputSchema`, `idempotentHint` and `openWorldHint` do not affect the
classification. If the result has `nextCursor`, you get a warning: merge all
pages before trusting the audit.

## Classification rules

Every tool is `read`, `write`, `destructive` or `unknown`.

**Annotations win**, checked in this order:

1. `destructiveHint: true` is destructive, even if `readOnlyHint: true` contradicts it.
2. `readOnlyHint: true` is read.
3. `destructiveHint: false` with `readOnlyHint: false` is write.
4. `destructiveHint: false` alone: verbs decide, but destructive is downgraded to write.
5. `readOnlyHint: false` alone: verbs may say write or destructive; anything else
   is unknown, because MCP treats an unstated `destructiveHint` as true.

**Otherwise, verbs.** Names are split on punctuation and camelCase.

| Class | Verbs |
|-------|-------|
| read | get, list, search, read, query, fetch |
| write | create, add, update, edit, move, schedule, complete, send |
| destructive | delete, remove, drop, purge |

- A destructive verb anywhere in the name wins.
- Names that could point both ways (`get_or_create`, `schedule_get`, `list_add`,
  `todo_list_create`) are unknown.
- With no verb in the name, the first word of the description decides.
- A description that starts with, or joins on with "and", "or" or "then", a
  conflicting verb escalates to destructive or unknown.

**Proposals.** The write-only server holds `write` tools only: no read, no
destructive, no unknown. The full server holds every tool.

## Limits

- **This is a heuristic.** It reads names and descriptions, never the code. A tool
  called `create_report` that returns your whole database is classified `write`.
- **Annotations are claims made by the server.** They override verbs here, but a
  wrong or malicious server can lie. Review tools from servers you do not trust.
- **Unknown is not safe.** Unknown tools are left out of the write-only proposal
  and need a human decision.
- **Write-only is about tools, not responses.** A create or update tool may echo
  existing data back. Check what yours return.
- English verbs only. A proposed split is not access control: enforce it with
  separate servers and separate credentials.

## Demo data

Everything in `examples/` and the text prefilled in `index.html` is **made-up demo
data** for an imaginary to-do server. `examples/write-only-tools.json` is the
write-only half of `examples/todo-tools.json`.

## Tests

```sh
python3 -m unittest -v
```

If Node.js is installed, one test also checks that the web page and the CLI
classify the same set of tools identically; otherwise it is skipped.

## License

MIT, see [LICENSE](LICENSE).
