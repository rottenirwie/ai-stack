# FAQ

Short answers to the things people hit. Commands use `python3`; on Windows write `py -3`.

## Setup and routing

**Do I need Obsidian?** No. The notes are plain Markdown and the scripts are plain Python. Obsidian only adds the `00-Bases/` dashboards and wikilink navigation.

**Which Python versions work?** The scripts use only the standard library and, as far as the authors checked, nothing newer than Python 3.9 features. The tests were run locally on 3.13 and 3.14 (Windows) and 3.12 (Linux); other versions are untested locally. If this repo has a CI workflow, see the CI workflow for which versions it runs. This page makes no claim about CI results.

**`route_check.py` says `config/providers.json` is missing.** Copy `config/providers.example.json` to `config/providers.json` (Getting started, step 2), or point `AI_STACK_CONFIG` at a config file. A missing or malformed config always gives one error line that names `config/providers.example.json`, a non-zero exit status and no traceback.

**Why `decision-required` for `standard-review` and `critical-review`?** Reviews need a reviewer from a different model family than the author, so the router will not guess. Add `--author-family claude` (or `codex`, `gemini`, `other`). If it still says `decision-required`, fewer than two (critical) or no (standard) eligible reviewers from other families remain: check quota data, exhaustion marks and your model cards.

**Why is a provider reported `unknown` or ineligible?** It is `strict` and has no fresh `quota_used_pct` and `quota_updated_at`. Add current numbers, or switch it to `unmetered_ready` ([Customizing](customizing.md)).

**Does the router fetch my real usage?** No. There is no network access in any script. You type quota numbers into `config/providers.json` or mark a provider exhausted.

**Do the example models rank real models?** No. The model ids are placeholders (`example-*-model`) and the cards carry no benchmark or quality claims. Replace them with what you have.

**`--mark-exhausted` refuses to run.** It will not edit a file named `providers.example.json` unless you pass it explicitly with `--config`. Create `config/providers.json` first.

## Run logs

**What does `log_run.py` write, and where?** One note per run, `01-Routing/Runs/<date>-<machine>-<slug>.md`, with frontmatter (task class, role, provider, requested and executed model, effort, outcome, rework, speed, quota impact). The `<machine>` part comes from `machine_id` in the config, or `--machine`.

**What happens if I log the same slug twice?** The second call exits with status 1 and an "already exists" message, and the first note is left intact. Pass `--seq 2` to publish `<date>-<machine>-<slug>-02.md`, or `--force` to replace the existing note. It does not pick the next free number for you.

**`log_run.py` exits 1 with "Could not publish run log".** The note is published with `os.link`, which creates the final file atomically and never overwrites. Some filesystems do not support hard links: FAT and exFAT volumes (many USB drives and SD cards) and some network shares. On those, the script reports a clear one-line error and exits 1 instead of risking a half-written file. Keep the vault on a filesystem with hard links (NTFS, ext4, APFS, ...).

**Which model do I record?** The one the runtime says actually executed. If it does not say, record `unknown` (the default). Critical review needs a known executed family.

**Does it work from any folder, and with spaces in the path?** Yes. The scripts find the vault from their own location, not the current directory, and the tests cover paths with spaces and non-ASCII characters. Quote paths with spaces in your shell as usual.

## Tests and platforms

**Some tests are skipped on Windows.** The real-symlink tests need permission to create symlinks (Developer Mode or an elevated shell). Without it they skip with a reason, and equivalent logic is exercised through mocks and directory junctions. A skipped test is not a pass; enable symlinks if you want the real check. Other tests skip on POSIX or Windows only where noted in their reasons.

**Do CRLF line endings or a BOM matter?** No. Notes with CRLF and a UTF-8 byte-order mark lint exactly like LF notes, and byte caps are measured on the LF form. The repo's `.gitattributes` normalises to LF.

**How do I run the tests?** See [CONTRIBUTING.md](../CONTRIBUTING.md).

## Tools and hooks

**Does this work with Codex or Gemini?** The scripts and notes do. The hooks do not: they are Claude Code only. Codex and Gemini rely on `AGENTS.md` (Gemini through the `GEMINI.md` pointer) for the same rules, which they follow by convention and nothing enforces. See [Hooks](hooks.md).

**Are the hooks a security feature?** No. They are a backstop for honest mistakes, with documented residual bypasses, and they fail open on errors. See [Hooks](hooks.md#honest-limits).

**Do the hooks work in my Claude Code session?** The build did not exercise them inside a live session. [Hooks](hooks.md#verify-the-hooks-yourself) has a harmless test.

**How do I put the vault rules in front of every session?** Paste the short text in `04-Playbooks/global-pointer.md` into your tool's global instruction file and replace `<vault>` with the vault's path. Children read only `04-Playbooks/child-rules.md` and their brief.

**Can I use another folder name for the scripts?** Keep `04-Playbooks/scripts/` inside the vault root: the scripts default to the folder two levels above themselves as the vault. Use `--vault` to point them at a vault elsewhere.
