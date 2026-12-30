# AGENTS.md

Instructions for AI agents (and humans) working in this repository. Read this
before changing anything.

## What this repository is

An **experimental personal fork** of
[danielcamilo1/decky-optiscaler](https://github.com/danielcamilo1/decky-optiscaler),
used to tinker with **OptiScaler nightly builds** from
[optiscaler/OptiScaler-nightly](https://github.com/optiscaler/OptiScaler-nightly)
on a Steam Deck. It is **not intended for real use** and has no users to keep
compatible with. Nothing from it is reported upstream, either to the plugin
author or to the OptiScaler project.

What the fork adds on top of upstream:

- the bundled OptiScaler is a nightly (10.x), not the pinned 0.9.4 release, and
  `scripts/bundle_nightly.py` swaps in any nightly;
- the plugin speaks OptiScaler 10's INI (`ffx` backends, `Fsr4GpuSupport`,
  `Fsr4Model`);
- Steam Deck FSR 4 presets use models inside the bundled upscaler (**FSR 4
  Lite**, **FSR 4 RDNA2**); the community 4.1.1b download is retired;
- a Quick Access **OptiScaler menu** button opens OptiScaler's own overlay;
- live editing from the panel through a new ASI on OptiScaler 10's plugin API,
  built and tested against each bundled nightly (see below);
- the panel offers **Update OptiScaler in this game** when a game holds another
  OptiScaler than the bundled one;
- fixes and ideas ported from upstream one commit at a time (never rebased),
  tracked in `docs/upstream-review.md`;
- what each OptiScaler nightly adds is reviewed weekly, tracked in
  `docs/optiscaler-review.md`;
- `.github/workflows/nightly.yml` builds, tests and releases, started weekly by a
  Claude scheduled task that also fixes what a new nightly breaks; the 10 newest
  releases are kept.

## Live editing (keep it on the plugin API)

Some panel edits apply in the running game; the rest when it restarts. The
live ones go through `asi/live.cpp`, an ASI OptiScaler loads from
`OptiScaler/plugins/` in the game (`[Plugins] LoadAsiPlugins=true`, which the
installer sets).

- OptiScaler 10 calls `OptiPluginInit` in every ASI and hands it its plugin API
  (`asi/plugin_sdk/optiscaler_plugin.h`, append-only, version-checked with
  `OPTI_API_HAS`). The ASI finds OptiScaler's module through it and asks for
  upscaler re-creation with `ReInitUpscalers` (API 2+).
- The API does not expose OptiScaler's settings, so the ASI writes `Config`
  directly, at offsets from `asi/generated/config_mirror.h`, which
  `scripts/generate_asi_layout.py` generates from `asi/optiscaler_ref/Config.h`.
  That header must be the bundled dll's own: the dll names its commit in its
  startup banner (`OptiScaler v10.0.0-dev (1e568bb3) (...)`) and
  `scripts/sync_optiscaler_headers.py` fetches `Config.h`/`Config.cpp` (and the
  enum headers, below) at that commit. `bundle_nightly.py` runs it, so bundling a nightly keeps them in step.
- The ASI validates `Config` (file name, path, defaults) before writing anything
  and otherwise reports `failed` and stays inert.
- Live keys are `optiscaler.live.LIVE_FIELDS`: settings OptiScaler re-reads per
  frame, plus what OptiScaler's own overlay changes by writing the value and
  rebuilding the upscaler on the same backend (`ReInitUpscaler` in
  `menu_common.cpp`): the FFX upscaler version, the FSR 4 model and the init
  flags, and the other backends' models (XeSS's network model, DLSS's render
  preset) (write, then `ReInitUpscalers`). `ReInitUpscalers` keeps the current
  backend, so it cannot switch to another one. "auto" for those is `unset`
  (the overlay's "Auto").
  `py_modules/optiscaler/live.py` sends them as `set`/`unset`/`reinit` commands through
  `decky_optiscaler_live.cmd`/`.status`; the panel claims an edit took effect
  only when the ASI is `ready` and the key was sent. A command is for the
  session it was sent to: the ASI ignores one written before the game started
  (the file outlives the game, and replaying it overrode the ini OptiScaler had
  just loaded), and `live._send` carries an unapplied command into the next only
  while it is seconds old (`PENDING_MAX_AGE_MS`).
- A Steam Deck FSR 4 preset (`set_fsr4_build`) goes live the way OptiScaler's
  menu switches the model ("FSR4 Model": write `Fsr4Model`, rebuild on the same
  backend; OptiScaler's support check reads it at every rebuild,
  `fsr4/FSR4Models.cpp`): the model and FSR version are pushed like any live
  key, and what else differs from the running game is reported as waiting for
  the next launch (`OptiScalerService._push_preset`). `Fsr4GpuSupport` (read
  once, when OptiScaler identifies the GPU) only waits when it would matter:
  with a model named it decides nothing but whether that model may run
  (`FSR4Models::CanGpuRun`: INT8 Lite always, the RDNA2 model whenever the
  support is not None), so Lite (support 4) and RDNA2 (3) switch live.
- Another upscaler backend (XeSS, DLSS, FSR 2.2) is never live: a rebuild keeps
  the backend the running feature has (`MenuCommon::ReInitUpscaler` takes
  `feature->GetUpscalerType()`, not `Config`), and only OptiScaler's menu starts
  another one, through `State`. The Quick Access restart button names the
  upscaler that waits and points at the OptiScaler menu.
- OptiScaler's own menu (`asi/optiscaler_ref/menu_common.cpp`, synced at the
  dll's commit) is the reference for each live key: the panel does what the
  menu does when it changes that setting, or the key is not live.
  `scripts/selftest.py` (`check_live_fields_match_optiscalers_menu`) finds every
  place the menu writes each `LIVE_FIELDS` member and fails if the menu also
  does something the plugin cannot (a State flag, a backend switch). Its
  `benign` list holds only side effects shown harmless in OptiScaler's own
  consumer code, with the file named. Frame generation **on** is one the
  plugin cannot write: the menu pairs it with State's `fgChanged`, which
  (re)activates a generator fed by the game, so the Quick Access panel closes
  itself and presses OptiScaler's own FG key (`[Menu] FGShortcutKey`, the value
  the game holds) instead, only when the running game has FG off
  (`service.press_live_keys`). Off is the write alone, as OptiScaler's key does
  it. `[OptiFG] HUDFix` is not live for the same reason. The FPS overlay
  button writes `ShowFps`/`FpsOverlayType`, exactly what OptiScaler's FPS and
  FPS-cycle keys write, through OptiScaler's own type names (`fpsType[]`).
- Not live, on purpose: switching to another upscaler backend or FFX frame
  generator. Those need OptiScaler's `State` internals. The panel records them
  for the next launch; OptiScaler's own overlay (the **OptiScaler menu** button)
  switches them live.
- The other direction is read-only: the ASI writes every Config field as
  OptiScaler loaded it (`decky_optiscaler_live.loaded`) and as it is now
  (`.values`, rewritten when one moves). `py_modules/optiscaler/running.py`
  turns them back into ini values, so the panel shows a running game's real
  settings, including what was changed in OptiScaler's menu and not saved
  (marked, with **Keep them in OptiScaler.ini**). Backend and FG switching
  stay in OptiScaler's menu; the panel shows the outcome. Enum tokens ("ffx",
  "XeFG") come from `OptiTypes.h/.cpp` and `State.h`, synced at the dll's
  commit and parsed as text for their enum tables only.

**Do not** read or write OptiScaler's `State` in memory, or anything else not
reachable through the plugin API or the generated `Config` layout (`State.h`
is synced only for its enum tables, as text). Upstream's 0.9.x ASI
did (hash-table internals, flag runs found by memory pattern) and broke on the
first nightly that moved them. A new live setting goes into `LIVE_FIELDS` only
if OptiScaler genuinely re-reads it while running, or if `ReInitUpscalers`
makes it re-read; anything else would look applied and do nothing.

`scripts/test_live_asi.py` holds this, in the real bundled OptiScaler under Wine
(no game, no GPU): the installer's own install, the ASI loading and attaching,
every Config member with a literal default in `Config.h` read back at its
offset, INI sentinel values read back, the running-settings snapshot matching
the ini for every key as loaded (nothing marked as changed in-game) and
following every live change, every live setting applied through
`live.apply_changes` and read back, bad commands refused, and a deliberately
broken layout ending in `failed` with nothing written. CI runs it on every push
and before every release. What it cannot check is that a change shows in a
rendered frame: `OptiScaler.log` on the Deck is the source of truth for that.

## Exclusive with upstream's plugin (do not "fix" this either)

Decky OptiScaler Nightly and upstream's Decky OptiScaler can both be installed,
but **never manage the same game**, like Decky Framegen and Decky OptiScaler.
Moving a game from one to the other means removing OptiScaler with the first.

- Everything this fork writes has its own name: plugin name, manifest
  `.decky-optiscaler-nightly.json` with id `decky-optiscaler-nightly`, backup
  folder, launch-options record, install staging folder, frontend route,
  storage keys and library context-menu entry (`constants.py`, `navigation.ts`,
  `GameDetail.tsx`, `libraryContextMenu.tsx`).
- `installer.detect` marks OptiScaler it did not install as `foreign` (upstream's
  manifest names the owner; a proxy with no manifest of ours is "another tool or
  by hand"). Install, uninstall and every service call that writes to a game
  folder refuse such folders (`require_not_foreign`, `OptiScalerService._foreign`),
  and the UI shows the owner instead of controls.
- No adoption, no migration of upstream's settings or installs. Do not add any.
  `scripts/test_install.py` (ExclusiveWithOtherInstallsTests) holds this.

## Taking from upstream (port, never rebase)

The fork **no longer rebases on or merges upstream** `main`. Upstream moved to
0.9.5 with a live control that reads OptiScaler's internals through a
PDB-calibrated layout, and rewrote most of the files the fork changes; replaying
the fork on that would resolve nearly every conflict to "keep the fork's side".
Upstream is a source of ideas and fixes. Each useful one is **ported as its own
fork commit**, written against the fork's code and under the rules of this file:

- Port the fix or the idea, not the diff. Check the problem exists here first
  (reproduce it, or read the fork's code path), then fix it the fork's way and
  add a test that fails without the fix.
- The commit message starts `Port: ` and names the upstream commit, plus the
  finding id when there is one (`upstream 886d5f0, audit CD-03`).
- Never take: anything reading or writing OptiScaler's `State` or internals
  outside the plugin API and the generated `Config` layout (upstream's ASI, its
  PDB layouts, backend or FFX FG switching through State); committed archives in
  `bin/`; community FSR 4 downloads or the 4.1.1b preset (the fork's Steam Deck
  presets are FSR 4 Lite / RDNA2 from the bundled upscaler); upstream's pinned
  OptiScaler version, payload lists and reference INI; upstream's names (a file,
  folder, route or key a port adds gets a `-nightly` name, see "Exclusive with
  upstream's plugin").
- A port that writes INI keys uses keys that exist in OptiScaler 10 (the schema
  generated from the bundled nightly's INI is the reference) and the `ffx` /
  `ffx_12` backend ids.
- History is never rewritten for this: plain commits, plain `git push`.

**Where the review stands: `docs/upstream-review.md`.** Its `reviewed:` line is
the last upstream commit read; everything up to it has been looked at. It holds
only what is still open and the rules that keep things from being looked at
twice, one line each, under limits (`upstream_review.py check`, in selftest),
so it does not grow with time: a port deletes its item in its own commit, and a
review commit's message lists what was not applicable or not taken, and why.
The record of what was done is the history (`git log --grep "<finding id>"`).

```bash
python3 scripts/upstream_review.py new      # fetches upstream; commits after the marker, oldest first
python3 scripts/upstream_review.py queue    # open items
python3 scripts/upstream_review.py mark SHA # after reading up to SHA and sorting what it holds
python3 scripts/upstream_review.py check    # the record parses and keeps to its limits
```

`mark` only moves forward along `upstream/main`. If upstream ever rewrites its
history so the marker is no longer on it, `new` stops and says so: review from
the merge base by hand, then set the marker again.

A week's upstream commits are dealt with in that week's run, however many
findings they hold (one audit commit held 15): every finding is sorted when it
is read, as ported now, not applicable, or (rarely, see "What the task decides
itself") escalated to the owner, and everything to port is ported in that same
run. Small steps stay where they matter: one finding, one `Port:` commit, its
own test that fails without the fix, so a bad port is reverted alone. Only
escalations, and a port that failed its checks or validation, stay in the queue.

## Following OptiScaler (what a nightly adds)

A nightly can add what the plugin should follow or use without failing a
single check: OptiScaler 10's own `OptiScaler/` folder, Dynamic MFG, OptiSharpen
and XeFG's real multiplier limit all arrived that way and were found only by
reading its changelog by hand. So each release run also prints what changed in
OptiScaler since the last review, and the weekly task reviews it.

- `scripts/optiscaler_review.py delta` (nightly.yml, step "What OptiScaler
  changed"; in the log between `=== OptiScaler review delta ===` and its end
  line, and in the run summary) lists, from the marker commit to the nightly's:
  ini keys added, removed or changed (`OptiScaler.ini` at both commits), Config
  members added or removed (`Config.h`), Config members OptiScaler's menu starts
  or stops writing (`menu_common.cpp`, marking the panel's live ones), what the
  archive holds that `bundle_nightly.arrange` does not know (`tmp/archive-report.json`),
  OptiScaler's commits with the areas of this plugin they touch, and a diff of
  its v10 changelog (the `nightly` release of optiscaler/OptiScaler). It is
  mechanical, so nothing in that scope slips past. Commits and changelog need
  GitHub's API, which the workflow has and Claude's sessions do not.
- `docs/optiscaler-review.md` holds the marker (`reviewed: <commit> nightly-YYYYMMDD`),
  the open items and standing rules, nothing else: one line each, at most 12
  open items and 12 rules, under 7 KB (`optiscaler_review.py check`, in
  selftest). A resolved item is deleted in the commit that resolves it, whose
  message is its record (`git log --grep "OptiScaler review"`); the limits
  keep the file short, not the work: what a week brings beyond them is named in
  the review commit and implemented in the same run. A rule says what is never queued, so
  the same kind of thing is not looked at twice; fold rules rather than add.
  `docs/optiscaler-changelog.md` is the changelog as last reviewed, replaced by
  `mark`, so it never grows beyond OptiScaler's own text.
- The task queues what needs this plugin to change (a live candidate, checked
  against OptiScaler's consumer code and its menu as "Live editing" says, a
  layout or path change, a runtime limit the panel should know, a setting that
  matters on a Deck) and then decides and implements it itself in the same run,
  as one `OptiScaler follow: <id>` commit each (a test
  that fails without it, the checks it touches), deleting its line in that
  commit. Only what "What the task decides itself" escalates waits for the
  owner. What breaks a check is not an item; it is the release step's
  autofix. Then `optiscaler_review.py mark --from-log <saved log>` moves the
  marker and stores the changelog, as one commit `OptiScaler review: <old>..<new>`
  whose body lists everything the delta held that was not queued, and why.

`CLAUDE.md` only imports this file. Upstream's `.gitignore` excludes `CLAUDE.md`,
so it is tracked here with `git add -f`.

## Installing is transactional

`installer.install` routes every write through `_Journal`: whatever a path held
is moved into `.decky-optiscaler-nightly-install/` with an undo record first, a
failure rolls everything back, and an install killed half way is rolled back by
the next install or uninstall (`recover_interrupted`). Any new write in
`_install` must go through the journal too; `scripts/test_install.py` fails
every write in turn and will catch one that does not. Uninstall only removes
this plugin's own installs (its manifest lists them); anything else is foreign
and refused (see "Exclusive with upstream's plugin").

An update keeps one step back: when it replaces this plugin's own earlier
install, the files the journal set aside that the update actually changed
(never the ini, never a byte-identical DLL) move into
`.decky-optiscaler-nightly-previous/` at commit (`_keep_previous`). An update
that changed nothing keeps the restore point it had. `restore_previous` (the
game page's **Go back to OptiScaler <version>**, game closed) puts them back
through a journal of its own, removes what the update added, puts a game file
the update had uncovered aside again, and uses the restore point up; uninstall
removes it. `scripts/test_install.py` (PreviousInstallTests) fails every write
of the way back in turn.

Installs follow OptiScaler 10's own layout: the proxy and `OptiScaler.ini` in
the game folder, everything else in `OptiScaler/` (dllmain.cpp: MainDllPath is
`OptiScaler` next to its dll, the dll's folder when that is missing; ASIs load
from its `plugins/`). So a game's own `libxess.dll` or FidelityFX DLLs stay
untouched, and only the proxy displaces anything. `py_modules/optiscaler/layout.py`
is OptiScaler's rule, and every path to OptiScaler's files goes through it (the
upscaler the FSR 4 presets check, the in-game plugin, OptiPatcher). The
folders in `OptiScaler/` are the manifest's `containers`: created by the
install, removed only once empty (the player's own ASIs go in
`OptiScaler/plugins` too). An install from before that layout (manifest
without `layout`, DLLs and `D3D12_OptiScaler/`, `Licenses/` in the game folder,
the ASIs in `plugins/`) moves on update: its files are retired payload, the
game's own originals come back from the backup, this plugin's ASIs move, the
player's in `plugins/` stay (another ASI loader may read that folder; the
diagnostics list them). Going back across the move needs `OptiScaler/` empty
of anything this plugin did not put there, or OptiScaler would look in it.
`scripts/test_install.py` (OptiScalerFolderTests, `flat_install` rebuilds such
an install) fails every write of the move and of the way back.

Which folder of a game gets OptiScaler: the folder of the executable a running
game renders from (`steam.running_exe_dir`: the one .exe under the game that a
process mapping D3D/Vulkan DLLs has in `/proc/<pid>/maps`; two such folders is
no answer), remembered per game, beats the scored guess (`find_exe_dirs`) until
the player installs somewhere else by hand. It never moves an install: one
beside another executable is reported (`installed_elsewhere`).
`scripts/test_install.py` (RunningExeFolderTests) holds this.

## The OptiScaler archive is not committed

`bin/` holds no OptiScaler archive and no built ASI in git (`bin/.gitignore`);
about 70 MB per nightly would only grow history. Both workflows download the newest nightly and
bundle it before testing: `build.yml` on every push, so a nightly that breaks
the plugin fails CI, and `nightly.yml` before it packages a release. Locally,
bundle one before running the checks:

```bash
python3 scripts/bundle_nightly.py --latest   # or a downloaded .7z path (keep its dated name)
python3 scripts/generate_schema.py
bash asi/build.sh                            # zig, or x86_64-w64-mingw32-g++
```

`bundle_nightly.py` keeps OptiScaler 10's layout (`arrange`: its dll and ini at
the top, the DLLs in `OptiScaler/`, the licences moved in there, the setup
scripts, Streamline fetcher, "extract here" marker and empty folders left out),
repacks the archive into `bin/`, and rewrites every pinned value: version,
archive name and SHA-256, payload file and folder lists as paths in the game
folder (retiring what a previous bundle shipped, or shipped elsewhere), the bundled FidelityFX
upscaler hash, and the plugin version (the nightly's date, `2026.11.23`); and it syncs
`asi/optiscaler_ref/` (`Config.{h,cpp}`, `OptiTypes.{h,cpp}`, `State.h`) to the
commit the dll was built from. Do not
hand-edit those values.

The committed constants, reference INI, generated schema, OptiScaler headers and
ASI layout are a snapshot of the nightly the code was last written against. CI rewrites them in its working
tree and never commits them. Commit them yourself only when the fork's code
depends on a newer nightly's INI (new keys in the panel, say). `package.py`
refuses to build without exactly the pinned archive and the built ASI in `bin/`.

## Checks

Run all of these before pushing; CI runs the same set, against the newest
nightly. Bundle one and build the ASI first (see above); selftest fails without
the archive. `test_live_asi.py` needs Wine (`apt install wine`) and mingw-w64
(`apt install g++-mingw-w64-x86-64`).

```bash
npx tsc --noEmit
pnpm build
python3 scripts/test_fsr4.py
python3 scripts/test_install.py   # a failed or interrupted install leaves the folder as it was
python3 scripts/test_update.py    # the in-plugin updater
python3 scripts/test_bundle.py    # the nightly download retries GitHub's transient failures
python3 scripts/selftest.py
python3 scripts/test_live_asi.py  # live editing inside the bundled OptiScaler, under Wine
HARNESS=run.tsx node testharness/build-and-run.mjs          # "React errors/warnings: 0", no line ending ": false"
HARNESS=all-options.tsx node testharness/build-and-run.mjs  # "real React errors: 0"; exits non-zero on a failed check
HARNESS=live-fields.tsx node testharness/build-and-run.mjs  # exits non-zero on failure
HARNESS=backend.tsx node testharness/build-and-run.mjs      # the panel against the real backend; exits non-zero
python3 scripts/package.py
```

`backend.tsx` is the one to extend for anything the Quick Access panel shows
or changes. It runs the real `OptiScalerService` (`scripts/harness_backend.py`)
on a temporary game folder, with a simulated running game that loads the ini,
applies the panel's commands as the in-game plugin does, and changes values by
itself, the way OptiScaler's menu, its keys and its own runtime adjustments do.
Every case requires the control to show the pick after a refresh of the
running values, the ini to hold it, and the game to hold it if it is live.
Hand-written fakes (`live-fields.tsx`, `run.tsx`) only behave as their author
assumed the backend does; three panel bugs got past them because none served a
running game that differs from the ini. A new control gets cases there under
each such drift, and is checked to fail with the bug put back.

None of these run OptiScaler in a game (`test_live_asi.py` runs it in a stand-in
host). Whether it renders under Proton, which FSR 4 model it creates, whether a
live change shows on screen and whether the menu key reaches the game can only
be checked on a Deck: `OptiScaler.log` in the game folder is the source of truth.

## Automatic fixes (and the weekly release)

GitHub has no schedule for this repo. A weekly Claude scheduled task (Mondays
07:23 Vilnius, after OptiScaler-nightly's 04:00 UTC build) is what releases:

1. It starts "Bundle OptiScaler nightly" (`nightly.yml`, newest nightly) through
   the API and waits for it. Released, or nothing new: done, silently.
2. If the run failed for a non-transient reason, it reproduces the failure
   against the nightly that run bundled (its log and summary name it), fixes
   the root cause under the rules of this file, runs every check above, and
   pushes the fix to `main` as a commit starting `autofix: `.
3. It starts `nightly.yml` again **pinned to the same nightly** (`nightly`
   input). That run re-runs every check on exactly the build the fix was made
   for and releases it; a newer nightly published meanwhile waits for the next
   run. If that run fails too, it reverts its commit and reports.
4. Only once the release is settled (released, nothing new, or the fix and its
   pinned run done; not after a failure it reported), the OptiScaler step
   ("Following OptiScaler"): it reads the delta in that release run's log,
   queues what the plugin should follow, and marks the review in one commit
   `OptiScaler review: <old>..<new>`. Then the upstream step
   ("Taking from upstream"): `upstream_review.py new`; each new upstream
   commit is read and every finding in it sorted: to port, not applicable
   (listed in the review commit's message with the reason, never in the file),
   or escalated (queued, reported). `mark` moves the marker, as one commit
   `Upstream review: <old>..<new>`.
5. Then **the week's changes**: every open OptiScaler item (`OptiScaler
   follow:`) and upstream port (`Port:`), those left from earlier runs first,
   with no limit on how many. Each is checked against the fork's code first
   (one that does not apply is deleted from the queue with the reason in the
   commit), gets a short spec with pass/fail acceptance criteria, is fixed the
   fork's way with a test that fails without it, run against the checks it
   touches, and committed alone, deleting its queue line in the same commit.
   Once they are in, every check runs once and the batch is validated (below);
   a change that fails either is fixed or dropped (its item reopened with why)
   and the rest are pushed together, so `build.yml` runs once. Many changes may
   go in several batches, each checked and validated before its push. If that
   run fails, the task reverts the batch, reopens its items and reports.
   Features, UI changes and live-field changes are decided by the task (see
   below); only escalations are left unported and reported.
6. When those changes are green in `build.yml`, it starts `nightly.yml` once
   more, pinned to the nightly steps 1-3 settled on, so they are released in the same
   run (`main` has commits since the last release). Review commits alone do not
   start one.

One agent orchestrates: it owns the plan, every decision, edit, commit and push,
and implements one change at a time (parallel writers would conflict over shared
files and generated snapshots). Read-only subagents help with the reading only
when a week brings a lot of it. Before an autofix or the week's code changes are
pushed, a fresh subagent that did not write them validates them against their
specs and this file, with evidence, and confirms that each new test fails
without its change. A quiet week needs neither.

A failure of `test_live_asi.py` is maintained like any other (usually
`generate_asi_layout.py` meeting a new kind of Config member or a new way
`Config.cpp` reads a key, which the generator then has to learn), under the
"Live editing" rules: never by reaching into `State`, never by weakening the
layout checks. A failure of the check against OptiScaler's own menu is fixed
the conservative way: the setting leaves `LIVE_FIELDS` and waits for a restart
(or, where OptiScaler has a shortcut key for it, the panel presses that key as
frame generation on does); never by adding to `benign` or touching `State`. It never
force-pushes or touches tags and releases itself, makes at most one autofix
commit a run (a guard against pushing one failed fix after another), and stops
with a report instead of pushing when an autofix did not help or the fix needs
escalating. A transient failure (GitHub 5xx, DNS, apt mirrors) gets one retry of
the same run at once and another 30 minutes later; if the week's nightly still
cannot be released, it reports. It messages only when a human is needed.

### What the task decides itself

The task decides and implements, without asking: live candidates that pass
the menu check, taking a setting out of live editing, runtime limits and
option lists the panel should follow, Deck-relevant settings in the panel,
small UI changes and features, and upstream ports and ideas that fit these
rules. Each with its reasoning in the commit message (the record), one change
per commit, a test that fails without it.

It escalates (queues with " <why>. Reported <date>, awaiting a decision." and
messages the owner) only what is really breaking or conceptual:

- where files go in a game folder or what an install writes there (OptiScaler
  changing its layout or where it looks for files, `layout.py`, migrations of
  existing installs);
- OptiScaler's plugin API breaking or the ASI no longer able to attach, so
  live editing as designed stops working;
- anything that would change or bend a rule of this file (State access,
  "Exclusive with upstream's plugin", porting instead of rebasing, what is
  never taken) or the release and update mechanism (names, asset, URL, store);
- removing a whole feature or panel section, or a new subsystem (a new page,
  a new kind of in-game control), rather than a change within one.

## Releases

`nightly.yml` runs only when started: by the Claude task (above) or by hand
from the Actions tab. It bundles the newest nightly, or the one in its
`nightly` input (`nightly-YYYYMMDD`, `bundle_nightly.py --tag`), and publishes
when that nightly has no release yet (no `v<its date>-*` tag), when
`main` has commits since the last release, or with "Release the current build".
A run with nothing to release downloads nothing; a failed run creates no tag.
A run that finds `main` moved on before it releases (a push mid-run) does not
release the outdated commit: it starts a fresh run on `main`, pinned to the same
nightly, and stops. GitHub
would refuse the tag anyway when the push changed a workflow file, since that
needs the `workflows` permission `GITHUB_TOKEN` cannot have.
After each publish, releases beyond the newest 10 (`KEEP_RELEASES`) are deleted
with their tags; upstream's own `v0.0.x` tags are not touched.
Each published build is its own full release (not a prerelease), versioned by
the nightly it bundles and the run that built it: `<YYYY.M.D of the nightly>-<run
number>`, tagged `v2026.11.23-42` (`bundle_nightly.plugin_version` writes the
date into `package.json`, the workflow appends the run number, which makes a
fork-only change on the same nightly a new version, which the updater needs;
releases before were `v0.0.7-nightly.<date>.<run>`, upstream's base, and the
release checks still count them). The asset is `decky-optiscaler-nightly.zip`,
so the Deck installs from a stable URL:

```
https://github.com/olexandrger/decky-optiscaler-nightly/releases/latest/download/decky-optiscaler-nightly.zip
```

Installed plugins update themselves: `py_modules/optiscaler/update.py` reads
the latest release (cached six hours; Settings → **Check for updates** skips
the cache), and the **Update to …** button (Quick Access panel and Settings) hands
the zip and its SHA-256 (GitHub's asset digest, or the `.sha256` sidecar the
workflow uploads) to Decky's own installer (`utilities/install_plugin`), which
asks, verifies and replaces the plugin. Keep the asset name, the plugin name
in `plugin.json` ("Decky OptiScaler Nightly", which is also `PLUGIN_NAME` in
`UpdateBanner.tsx`; a test holds them together) and `UPDATE_REPO` in step. The
name differs from upstream's on purpose so the fork is a separate Decky plugin
(see "Exclusive with upstream's plugin"). Do not switch to a custom Decky
store: Decky has one store at a time, and that would cut every other plugin
off from official updates.

Release notes come from `scripts/release_notes.py`: what is inside (with a link
to the OptiScaler nightly's own release, which lists its changes), this fork's
commits since the previous `v*-nightly.*` tag, and the test counts. OptiScaler's
commit list is deliberately not repeated in the notes. Run the workflow by hand with
"Release the current build" to publish without waiting for a newer nightly.
