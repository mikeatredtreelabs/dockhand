# 0035: Splitting a large spec into small ones

## Context

The software factory builds one small spec per pull request: the build agent has 40 turns and 30 minutes, and a person must be able to review the result in one sitting. Larger work (a new agent, a console page with its API) has so far been done interactively, or split into specs by hand. Phase 6's complete software factory adds the step in between: planning, where a large spec becomes several small ones.

Constraints:

- **No API key** (decision 0003): planning runs on the owner's subscription, like the rest of the factory.
- **Nothing is built without the owner's approval.** Today that approval is the owner adding `ready-to-build` to a spec they have read; planning must not get around it.
- **The planner reads text the owner wrote, and possibly others edited** (prompt injection), so it must not be able to do anything harmful.

## Options

1. **Keep splitting by hand.** No new moving parts, but it's the slowest step for large work.
2. **Claude posts a proposed split as a comment; a second owner label creates the issues.** One more step, and a cleaner issue list when a split is wrong.
3. **Claude creates the small spec issues directly; the owner labels the ones to build.** (Chosen.) A bad split costs closing a few issues, and nothing is built until each small spec gets its own `ready-to-build` label.
4. **Linking:** GitHub sub-issues (a built-in parent–child link with a progress bar) or a checklist comment on the large spec. (The checklist was chosen.)

## Choice

Options 3 and 4b (the owner's choices). `.github/workflows/decompose-spec.yml`:

- **Trigger:** the owner adds the `decompose` label to a spec issue. Anyone else's label does nothing. The workflow takes the label off afterwards, so the owner can add it again after editing the spec.
- **What Claude does:** reads `AGENTS.md`, the spec, and any code or docs it needs; splits the spec into 2 to 6 small specs in build order, each one pull request that leaves the project working; creates each as an issue labelled `spec`, with the Spec form's sections and "Part K of N of #PARENT"; then comments a checklist on the large spec (`- [ ] #N title`, in build order). GitHub ticks each line when that issue closes. If the spec is unclear, or too small to split, it comments why and creates nothing.
- **What it can do:** read files, view issues, create issues, comment on issues. Nothing else: the tool list is exact and strict (`--permission-mode default`), the workflow token can read the code but not write it and has no pull request access, the checkout keeps no token, and there are 25 turns and 20 minutes.
- **No build without the owner.** The small specs are created with the workflow's own token, so even if the planner were talked into adding `ready-to-build`, the label would not come from the owner, and `build-from-spec.yml` starts only for the owner's label (GitHub also never starts workflows from that token's actions).
- `tests/test_decompose_workflow.py` fails if a later change widens the planner's tools or permissions, or removes the owner check from the build workflow.

## Consequences

- Large work can go through the factory: one large spec, a label, then the owner reads and approves each small spec.
- The owner still reads every small spec before it's built; planning saves writing, not reviewing.
- The checklist is a comment, so it isn't updated if the owner later closes a small spec without building it or adds another one; the owner edits it by hand then.
- A future kanban board (see "Future ideas" in `AGENTS.md`) could show the same issues by state.
