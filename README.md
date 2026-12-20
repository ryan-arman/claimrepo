# claimrepo

**Give your AI agents facts they can stand behind, and secrets they can't spill.**

Agents repeat whatever they find. A guess in an old note sounds as sure as a lab result, and a confidential deal sits one search away from a customer chat.

claimrepo is a small knowledge base where every claim carries its evidence, its confidence, and who may see it. Agents read it over [MCP](https://modelcontextprotocol.io). The records are Markdown files in your Git repo.

## See the difference

Say you sell a bike light called Glowpost. Your notes contain a bench test, a forum post, and a retail deal nobody should know about yet. Here is what an agent gets from claimrepo when asked about each:

| Someone asks | A customer-facing agent gets | Your internal agent gets |
|---|---|---|
| "Can I use it underwater?" | "Withstands heavy rain. **It is not rated for use underwater.**" Confidence 0.9 | The same claim, **plus the spray test behind it** |
| "Is it the brightest you can buy?" | No such claim. It was never cleared for customers | The claim, at **confidence 0.4**, resting on a forum post "without measurements" |
| "Is Tessamark going to stock it?" | **Nothing.** Not the deal, not even the retailer's name | Nothing either, unless you cleared that agent for confidential records |

Both agents read the same files. The difference is the clearance you start each server with, `--max-audience`, and the agent cannot raise it.

Here is the internal agent's second answer, trimmed from real `get_grounded_context` output:

```json
{
  "id": "claim.glowpost.brightest",
  "text": "Glowpost is the brightest light in its price range.",
  "confidence": 0.4,
  "epistemic_status": "interpreted",
  "supported_by": [
    {
      "title": "Forum comparison",
      "summary": "Fictional forum post comparing lights by eye, without measurements."
    }
  ]
}
```

With that in front of it, an agent has what it needs to say "we think so, but nobody has measured it" instead of putting it in the ad.

## Where it helps

- **Support and sales agents** answer from approved claims, including what the product does *not* do, while prices under negotiation and unannounced deals stay out of reach.
- **Writing agents** can check each statement in a proposal, report or launch post against its evidence, and flag the ones that have none.
- **Coding agents** can look up *why* a decision was made before undoing it. Decisions are records too, with a rationale.
- **Several agents on one project** read the same facts, each with its own clearance, instead of keeping separate copies that drift apart.

## Try it in a minute

Requires Python 3.11 or later. There are no other dependencies.

```bash
pip install claimrepo
git clone https://github.com/ryan-arman/claimrepo.git && cd claimrepo

claimrepo build examples/product --audience public --output /tmp/customer
claimrepo build examples/product --audience confidential --output /tmp/internal

cat /tmp/customer/model-context.md                 # 5 records
diff /tmp/customer/model-context.md /tmp/internal/model-context.md
```

The diff is everything your customers' agent will never see.

## Connect your agent

claimrepo runs as a local MCP server. For Claude Code:

```bash
claude mcp add glowpost -- claimrepo serve-mcp "$PWD/examples/product" \
  --default-audience public --max-audience public
```

Many other MCP clients use a config like this:

```json
{
  "mcpServers": {
    "glowpost": {
      "command": "claimrepo",
      "args": ["serve-mcp", "/absolute/path/to/examples/product",
               "--default-audience", "public", "--max-audience", "public"]
    }
  }
}
```

Now ask: *"Is Glowpost waterproof? Check glowpost before you answer."* Then change both flags to `private`, reconnect, and ask whether it's the brightest light in its class.

Agents get tools to search, fetch a record, and pull context with its evidence. They cannot change your records unless you let them.

## Let agents suggest, and decide yourself

Start the server with `--allow-suggest`, and agents can propose a correction together with the evidence for it. Nothing changes until you accept. The example pack has one waiting:

```bash
claimrepo review examples/product
```

```text
1 of 1  2026-12-19-claim.glowpost.brightest
  from       lab-notes-agent (agent), 2026-12-19
  reason     The lab report from 10 March measured seven lights, and Glowpost came second. ...
  add        evidence.lux-test
    ...
  change     claim.glowpost.brightest
    confidence
      now    0.4
      new    0.95
    claim_text
      now    Glowpost is the brightest light in its price range.
      new    Glowpost ranked second in brightness among seven similarly priced lights.

[a]ccept, [r]eject, [s]kip or [q]uit?
```

- **Agents keep getting the old facts** until you accept, and are told the change is waiting.
- **Accepting records both of you:** `edited_by` (or `created_by`) names the agent, and `reviewed_by` names you. A later edit removes `reviewed_by`, because you haven't seen that version.
- **Agents can suggest changes to public records**, or suggest making a record public. The review marks these `PUBLIC`.
- **If the record changed in the meantime**, accepting is refused, so an old suggestion can't undo newer work.

Each suggestion is a Markdown file in `suggestions/`, so you can also commit it and discuss it in a pull request. Use `claimrepo accept` and `claimrepo reject` in scripts. An agent that can run commands on your computer can run those too, so give it the server, not the files.

## When two facts disagree

List one record in the other's `contradicts`, by hand or through an agent's suggestion:

```yaml
contradicts:
  - claim.glowpost.brightest
```

From then on, an agent that fetches *either* record sees `conflicts_with` and the other side, instead of confidently repeating one of them. To settle it, add or edit the right record so that its `supersedes` lists the wrong one. The warning goes away, and the old record says what replaced it. An agent only hears about conflicts with records it is cleared to see.

claimrepo doesn't look for contradictions by itself. An agent or a person has to notice one.

## Let trusted agents write directly

With `--allow-write`, agents add and correct records without waiting for you:

```bash
claude mcp add glowpost-team -- claimrepo serve-mcp "$PWD/examples/product" \
  --default-audience private --max-audience private --allow-write
```

We told a live agent (Codex) that the lab had measured Glowpost against six rivals and it came second. It added the lab report as evidence, then corrected the claim from the example above:

| | Before | After |
|---|---|---|
| Claim | "Glowpost is the brightest light in its price range." | "Glowpost ranked second in brightness among seven similarly priced lights tested with a lux meter." |
| Confidence | 0.4 | 0.95 |
| Evidence | A forum post | The lab report |
| Last edited by | | Agent, Codex |

It also closed the open task to measure brightness. The edits are ordinary file changes, so you review them with `git diff` and undo them with Git.

### Who wrote what

Every record written through claimrepo says who created it (`created_by`) and who last changed it (`edited_by`). This is from a live Codex edit:

```json
"edited_by": {
  "kind": "agent",
  "id": "codex-mcp-client",
  "harness": "codex-mcp-client",
  "harness_version": "0.179.0-alpha.5.1",
  "model": "gpt-6.3-astra",
  "model_source": "harness"
}
```

`model_source` says how far to trust the model name: `configured` by you with `--agent-model`, sent by the `harness`, or `self_reported` by the agent, which can be wrong. If nobody supplies it, it is left out. A session ID is kept when the harness sends one, and `--agent-id` gives an agent a name of your choosing.

People get the same treatment from the command line:

```bash
claimrepo update examples/product claim.glowpost.rain '{"confidence": 0.85}' --author "Sam Example"
```

```json
"edited_by": {"kind": "human", "name": "Sam Example"}
```

You can add `--author-email` or `--author-id`. Without any of them, claimrepo uses your Git name. **Public views show only `human` or `agent`**, never the name, email, model or session.

These are labels, not proof: anyone who can edit the files or run the command can write any name. Use Git history when you need to be sure.

### What agents can't do

Even with writing on, agents can't do these things directly:

- change or publish a public record, unless you also pass `--allow-public-write`;
- make any record more visible;
- change or link to a record they aren't cleared to see;
- call a claim "observed" without linking evidence;
- add or edit tools, procedures and skills, rewrite status history, or delete records;
- set or change who a record says it was written or reviewed by, apart from reporting their own model.

With `--allow-suggest`, they can suggest the first two. The other limits apply to suggestions as well.

claimrepo checks the form of a claim, not whether it is true. An agent that reads untrusted text can be talked into recording something false, so review its changes before you rely on them.

## Look through it yourself

```bash
claimrepo view examples/product
```

![The fictional Glowpost pack in the viewer: one suggested change waiting, above four claims](https://raw.githubusercontent.com/ryan-arman/claimrepo/main/docs/view.png)

This opens one read-only page with search, the evidence behind each claim, and what needs attention: suggested changes, conflicts, reviews that are due, low confidence, and missing evidence. It shows private records by default; `--audience public` shows what your customers' agent sees, without suggestions. The page is a single file that loads nothing from the internet. It contains the records themselves, so don't share a private one.

## Write your own

A pack is a folder with a `claimrepo.yaml` and some records:

```bash
mkdir -p my-pack/knowledge
cat > my-pack/claimrepo.yaml <<'EOF'
format_version: 2
pack_id: pack.mine
title: My pack
EOF
cat > my-pack/knowledge/claim.api.uptime.md <<'EOF'
---
id: claim.api.uptime
type: claim
title: API uptime
visibility: public
confidence: 0.95
epistemic_status: observed
supported_by:
  - evidence.uptime-report
created: 2026-01-10
updated: 2026-01-10
---

The API was up 99.95% of the time last quarter.
EOF
cat > my-pack/knowledge/evidence.uptime-report.md <<'EOF'
---
id: evidence.uptime-report
type: evidence
title: Quarterly uptime report
visibility: private
epistemic_status: observed
created: 2026-01-10
updated: 2026-01-10
---
EOF
claimrepo validate my-pack
```

Each record is one file, named after its id. Edit it in any text editor, and review changes on GitHub like any other Markdown. Links can also be written as `"[[evidence.uptime-report]]"`.

`validate` catches broken links, missing fields and typos, so it fits in CI. The fields at the top use a small part of YAML; anything outside it is an error that names the file, never a guess. Put other notes outside `knowledge/` and `work/`.

**Have a JSON pack from version 0.2?** It still works. To switch, commit it, then run `claimrepo convert my-pack`.

There are record types for decisions, constraints, tasks, people, projects, tools and more. See the [schema](https://github.com/ryan-arman/claimrepo/blob/main/src/claimrepo/schemas/object.schema.json) and two fictional packs: [`product`](https://github.com/ryan-arman/claimrepo/tree/main/examples/product), used above, and [`acme`](https://github.com/ryan-arman/claimrepo/tree/main/examples/acme), which adds tools and skills.

## How is this different from RAG or agent memory?

| | Retrieval and memory tools | claimrepo |
|---|---|---|
| Stores | Whatever you feed it | Claims you chose to stand behind |
| Returns | Text that looks similar | Records with confidence and evidence |
| Access | Varies by tool | Set on every record, capped per server |
| Same input, same output | Depends on models and indexes | Always |
| Effort | Low: point it at your documents | Higher: someone writes the records |

They work well together. Use retrieval to dig through everything, and claimrepo for the things an agent must not get wrong.

**It's probably not for you if** you want to search a large pile of documents, or want memory that fills itself in. claimrepo suits the claims that matter enough to write down.

## What the visibility filter does

Every record is `public`, `private` or `confidential`. For a given audience, claimrepo:

- leaves out every record above that level, and cuts links to it;
- also withholds a record that only hidden records mention. The retailer Tessamark is labeled public by mistake in the example, and it still doesn't leak. `build` lists these under `withheld`.

**It has limits.** It trusts your labels, doesn't read free text, and doesn't catch a group of public records that link only to each other. Review a build before you publish it. The audience cap applies to agents that reach the pack through the server, so don't also give them the files.

## More

- [Server options](#server-options) below
- [Bringing in what your agents already remember](https://github.com/ryan-arman/claimrepo/blob/main/docs/importing-memories.md)
- [Mounting a pack as files with mcpfs](https://github.com/ryan-arman/claimrepo/blob/main/docs/mcpfs.md)
- [Why the format looks like this](https://github.com/ryan-arman/claimrepo/blob/main/docs/adr/0001-minimum-semantic-representation.md)

### Server options

- `--max-audience` is the most a caller can ever see; `--default-audience` is what they get without asking. Both default to `private`.
- `--allow-suggest` lets agents suggest changes, which wait in `suggestions/` for `claimrepo review`. It is off by default and works with or without `--allow-write`.
- `--allow-write` lets agents add and change private and confidential records. `--allow-public-write` adds public ones. Both are off by default.
- `--locations FILE` maps source names to local folders, so agents can read the instructions attached to a tool, procedure or skill.
- `--allow-runner` lets agents run a capability. It is off by default, and only read-only file search on macOS (`mdfind`) is supported.

The server notices edited records and uses them from the next call, with no restart. If an edit leaves the pack invalid, it keeps using the last valid version and says so in its error log.

## Status

Early. The format and commands may still change. [Issues and ideas](https://github.com/ryan-arman/claimrepo/issues) are welcome.

MIT licensed. See [LICENSE](https://github.com/ryan-arman/claimrepo/blob/main/LICENSE).
