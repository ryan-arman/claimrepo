# claimrepo

claimrepo is a deliberately small, model-independent knowledge layer. Human-editable source records are validated, resolved into a semantic graph, filtered by visibility, and compiled into deterministic Markdown and JSON views.

It is not an embedding database. Claims, evidence, provenance, uncertainty, visibility, and temporal status are explicit source data; indexes are disposable outputs.

> **Status:** early (0.1). The pack format and CLI may still change.

## Why

Most agent memory systems embed text chunks and retrieve whatever looks similar to the query. That is good for recall and poor for anything you need to be *right* about. Ask a vector store "is this product waterproof?" and you get the nearest paragraphs: maybe the test report, maybe an early marketing draft, maybe the same note twice. The agent then has to guess which snippet is authoritative and whether it may repeat it.

claimrepo takes the opposite position: the things an agent must not get wrong are written down once, as records.

- **Claims are separate from evidence.** "Withstands rain" and "rated for use underwater" are different claims, each with a confidence and an epistemic status (`observed`, `asserted`, `interpreted`), and a link to the evidence that supports it.
- **Visibility is part of the data, and it fails closed.** Every record is `public`, `private`, or `confidential`. A public build drops everything else and cuts any relationship whose target is not public, so private evidence cannot leak through a link.
- **Output is deterministic.** The same records always compile to the same JSON and Markdown, so context handed to a model can be diffed, reviewed, and cached.
- **It is small and dependency-free.** Standard-library Python, JSON-compatible YAML, and a local MCP server, so any MCP host can read a pack.

Use it alongside retrieval, not instead of it: retrieval finds raw detail, and claimrepo states what is true and who may see it.

## Examples

- [`examples/acme`](https://github.com/ryan-arman/claimrepo/tree/main/examples/acme): a tiny fictional pack showing claims, private evidence, tools, procedures, and skills.
- [`examples/product`](https://github.com/ryan-arman/claimrepo/tree/main/examples/product): a fictional bike light, showing all three visibility levels:
  - **public:** the product and its claims, including what it is *not* rated for;
  - **private:** the evidence behind those claims, and an unverified claim kept at low confidence with a review date;
  - **confidential:** a retail deal under negotiation and a unit cost ceiling.

Build each audience and compare (after [installing](#quick-start)):

```bash
for a in public private confidential; do
  claimrepo build examples/product --audience $a --output /tmp/product-$a
done
cat /tmp/product-public/model-context.md   # 5 records; claims keep their text, evidence links are cut
```

## Quick start

Requires Python 3.11 or later.

```bash
pip install claimrepo
```

To try the example packs or run the tests, work from a clone:

```bash
git clone https://github.com/ryan-arman/claimrepo.git
cd claimrepo
python3 -m venv .venv && source .venv/bin/activate
pip install .

claimrepo validate examples/acme
claimrepo build examples/acme --output /tmp/acme-build
python3 -m unittest discover -s tests
```

A knowledge pack has a `claimrepo.yaml` manifest and JSON-compatible YAML files below `knowledge/` or `work/`. JSON is valid YAML, so the bootstrap needs no third-party runtime dependency. Install a YAML parser later if block-style YAML becomes important.

To create your own pack, copy `examples/acme`, assign stable dotted IDs, record claims separately from evidence, and set `visibility` on every renderable object. Use `public`, `private`, or `confidential`. Public builds include only public objects and only relationships whose targets are also public.

**Records that would give a hidden one away are withheld.** If a record is labeled `public` but only hidden records refer to it, its presence alone is a hint, such as a retailer mentioned only in a confidential deal. `build` leaves it out and lists its ID under `withheld` in the command output.

**Still review a build before you publish it.** The filter trusts the labels you set, does not read free text, and does not catch a group of public records that link only to each other.

claimrepo can also register external artifact collections, executable tools, repeatable procedures, and agent-facing skills. A skill is structured knowledge about how to perform a task; it should identify its tools, procedures, inputs, outputs, privacy rules, and verification expectations through explicit relationships and human-readable fields.

## MCP server

Expose a knowledge pack to local MCP hosts over stdio:

```bash
claimrepo serve-mcp /path/to/pack \
  --locations /path/to/pack/config/locations.local.yaml \
  --default-audience private \
  --max-audience private
```

The server provides visibility-filtered hybrid lexical/fuzzy search, object retrieval, object listing, bounded Markdown context, structured grounded context with supporting evidence, registered instruction loading, and capability preparation. Requests cannot exceed the startup `--max-audience` ceiling. Arbitrary tools are never executed from semantic records. `run_capability` appears only when a runner is explicitly allowlisted with `--allow-runner`; the included `mdfind` adapter additionally requires a `read_only` capability that does not require confirmation.

### Mount a pack as files with mcpfs

[mcpfs](https://github.com/openai/mcpfs) (an OpenAI developer demo, Linux only) presents any MCP server as a read-only filesystem, so agents that work through a shell can use a pack with ordinary tools: `cat` a context view, or run a claimrepo tool as a command. Nothing claimrepo-specific is needed. Install claimrepo so the `claimrepo` command is on `PATH` (`pip install claimrepo`), build mcpfs, then mount the server over stdio:

```bash
mkdir -p /tmp/pack
mcpfs-fusefs mount stdio:// /tmp/pack -- \
  claimrepo serve-mcp /path/to/pack --default-audience public --max-audience public
```

In another terminal:

```bash
cat /tmp/pack/resources/claimrepo/context/public          # compiled Markdown context
/tmp/pack/tools/search_knowledge --query 'battery' --limit=3
/tmp/pack/tools/get_object --id claim.glowpost.battery-life --pretty
fusermount3 -u -- /tmp/pack
```

**Set the ceiling for whoever can read the mount.** Any process that can run the mounted tools can request any audience up to `--max-audience`, and only views within that ceiling appear under `resources/`. For a sandbox, a VM, or any agent you would not show private records to, start the server with `--max-audience public`.

The claimrepo server loads the pack when it starts, and mcpfs discovers the catalog once at mount time, so remount after editing records or changing the ceiling. Remounting restarts the server.

See [the representation ADR](https://github.com/ryan-arman/claimrepo/blob/main/docs/adr/0001-minimum-semantic-representation.md) and the [object schema](https://github.com/ryan-arman/claimrepo/blob/main/src/claimrepo/schemas/object.schema.json).

## License

MIT. See [LICENSE](https://github.com/ryan-arman/claimrepo/blob/main/LICENSE).
