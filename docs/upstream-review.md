# Upstream review

What this fork takes from upstream
([danielcamilo1/decky-optiscaler](https://github.com/danielcamilo1/decky-optiscaler),
`main`). The fork ports fixes and ideas one commit each and never rebases
(AGENTS.md, "Taking from upstream"). `scripts/upstream_review.py` reads and
updates this file.

reviewed: 727d558722f9a945967b78f989488eec340e9d24

Every upstream commit up to and including `reviewed` has been read. A review
sorts each finding when it is read: ported in the same weekly run (one `Port:`
commit each), not applicable, or (rarely) escalated to the owner. So this file holds only
what is still open, and the rules that keep things from being looked at twice:
one line each, at most 30 open items and 12 rules (`upstream_review.py check`,
run by selftest). The limits keep this file short, not the work: a run ports
everything the week brought (AGENTS.md). Nothing done is kept here: a port deletes its item in its
own commit, whose message names the finding (`git log --grep "<id>"`), and the
review commit's message lists what was not applicable or not taken, and why.
The ports and reviews before this format are in the history
(`git log --grep "^Port:\|^Upstream review"`).

## Open

Oldest first. Each line: `- [ ] <id> (<upstream commit>): <what upstream found or did>`.
An escalation (AGENTS.md "What the task decides itself") says why it needs the
owner and, once reported, "Reported <date>, awaiting a decision."; a port that
failed says so with its date. Every other item is one an
interrupted run left open, and goes first in the next one.


## Rules

What is never taken (AGENTS.md "Taking from upstream" has why), so it is not queued:

- Anything reading or writing OptiScaler's State or internals outside the plugin API and the generated Config layout (upstream's 0.9.5 live control and its PDB layouts, backend or FFX FG switching through State).
- OptiScaler builds, archives committed to bin/, upstream's pinned OptiScaler version, payload lists and reference ini.
- Community FSR 4 downloads (4.1.1b, 4.1.2 Lite Exact): the fork's Deck presets use the bundled upscaler's Lite and RDNA2 models.
- Upstream's own repository metadata, docs and release notes; upstream's names (a port adds `-nightly` names).
- Hand-written per-game tables (the install folder comes from the running game's renderer instead, running-exe-folder). Decided 2026-11-18.
- Findings whose details upstream keeps private (security audits without the fix described): nothing to port from.
