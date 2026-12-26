# Fresh-context review brief

Give a reader with no drafting context the run's upstream artifacts, the
draft and the repository, and this task. It reports; the author fixes.

Report only problems you checked, each in one line:

1. **False claims**: open the file behind each claim about existing code,
   tools or documents. Include claims made in prose and reasons given for a
   decision, not only the evidence table.
2. **Ignored constraints**: list every limit and exclusion the brief and the
   repository's instructions state; name each one the design breaks or never
   meets. For each new file, name the repo-wide tests and registries that
   will judge it.
3. **Silent guesses**: behaviour the brief leaves open that the design
   decides without saying so.
4. **Unrequested work**: anything no success criterion needs.
5. **Contradictions**: two statements that cannot both be true.
6. **Missing**: what an implementer would still have to invent.
7. **Deletable**: text that repeats the brief or another part of the design.
