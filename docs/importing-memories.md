# Bringing in what your agents already remember

Claude Code, Codex and other agents keep their own notes. Those notes are useful, but they go stale, contradict each other, and sometimes contain passwords. Treat them as leads, not facts.

There is no importer. Start claimrepo with `--allow-suggest` on a private pack, connect the agent that has the memories, and give it this:

> Read your memory files and suggest the facts that other agents or people would need to this claimrepo pack.
>
> - Make one suggestion per claim, so each can be accepted or rejected alone. Put the memory file's path in the claim's `source_locator` and its date in `occurred`.
> - Write each claim as one sentence that can be checked. Mark it `asserted`, never `observed`: a memory shows what an agent believed, not what is true.
> - Skip how-to steps, history, and anything the code already says.
> - Never copy passwords, keys or personal contact details.
> - When two memories disagree and you cannot settle it, suggest both claims in one suggestion, with `contradicts` on one listing the other.
> - Check what you can against the real source first. If a memory is wrong, suggest the corrected claim with that evidence instead, and tell me which memory to fix.

Then run `claimrepo review` and decide on each one. Check the memories themselves for passwords too.
