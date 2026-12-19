# Bringing in what your agents already remember

Claude Code, Codex and other agents keep their own notes. Those notes are useful, but they go stale, contradict each other, and sometimes contain passwords. Treat them as leads, not facts.

There is no importer. Start claimrepo with `--allow-write` on a private pack, connect the agent that has the memories, and give it this:

> Read your memory files and add the facts that other agents or people would need to this claimrepo pack.
>
> - Add one evidence record per memory file, with its path in `source_locator` and its date in `occurred`.
> - Write each claim as one sentence that can be checked. Mark it `asserted`, never `observed`: a memory shows what an agent believed, not what is true.
> - Skip how-to steps, history, and anything the code already says.
> - Never copy passwords, keys or personal contact details.
> - When two memories disagree, add both claims, and tell me.
> - Then check what you can against the real source. If a claim is wrong, add a corrected one with that evidence and list the old one under `supersedes`.

Run `claimrepo view` afterwards and read what it wrote. Check the memories themselves for passwords too.
