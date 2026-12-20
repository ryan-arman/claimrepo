# 3. Suggestions and conflicts

**Suggestions are files outside the records.** A `status: suggested` field on a record would need every reader, old and new, to know to leave it out. A separate `suggestions/` folder cannot be served as fact by mistake, older versions ignore it, and Git already shows it.

**One suggestion can hold new records and one change.** A correction usually comes with its evidence. Accepting half of it would leave a claim without support.

**A suggestion is tied to the record as it was.** It stores a fingerprint, and accepting is refused if the record has changed at all. Merging would mean guessing.

**The agent stays the author.** Accepting adds `reviewed_by`. It does not turn the agent's words into the person's.

**A conflict is a link, not a verdict.** `contradicts` sits on one record and is reported on both. `supersedes` settles it. It does not affect which records are withheld, so flagging a public record from a private one neither hides nor reveals anything.

**claimrepo does not detect conflicts.** That needs a model, and the engine has to give the same answer every time. Agents notice conflicts and flag them.
