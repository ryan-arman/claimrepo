# Mount a pack as files with mcpfs

> These steps follow the mcpfs documentation. They have not been tested against a real mount yet.

[mcpfs](https://github.com/openai/mcpfs) (an OpenAI developer demo, Linux only) presents any MCP server as a read-only filesystem, so agents that work through a shell can use a pack with ordinary tools: `cat` a context view, or run a claimrepo tool as a command. Nothing claimrepo-specific is needed. Install claimrepo so the `claimrepo` command is on `PATH` (`pip install git+https://github.com/ryan-arman/claimrepo.git`), build mcpfs, then mount the server over stdio:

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
