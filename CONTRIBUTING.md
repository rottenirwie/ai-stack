# Contributing

Thanks for helping. This is a small, standard-library-only Python project plus a Markdown vault. Windows, macOS and Linux all matter.

## Run the tests

From the repo root (use `py -3` on Windows, `python3` elsewhere). There are two suites, and both must pass:

```text
python3 -m unittest discover -s 04-Playbooks/scripts/tests -v
python3 -m unittest discover -s tests -v
```

- `04-Playbooks/scripts/tests/` covers the scripts, the hooks and the docs (`test_docs.py`).
- `tests/test_skeleton.py` covers the vault notes: required files, byte caps, anchors, lint cleanliness and routing against the example config.

A few guard-hook tests assert CPU-time ceilings and run the guard under its real analysis budget, so they scale both by `AI_STACK_TEST_SLOWDOWN` (default 1, or 8 when the `CI` environment variable is set). If those tests fail only on a slow machine, rerun with a larger value, for example `AI_STACK_TEST_SLOWDOWN=8`.

Tests never touch your real config or run notes: they work in temporary directories. A few tests skip when the platform cannot do something (real symlinks on Windows without privilege, POSIX permission bits on Windows); read the skip reason rather than ignoring it. Only Python 3.13 and 3.14 have been run so far; if you can run another version, say so in your PR.

`test_docs.py` also runs every command in the docs that is tagged with an HTML comment, so a doc whose command no longer works fails the build. In a doc, put `<!-- verify -->` on the line directly above a fenced block of read-only commands (`--help`, lint, routing). Use `<!-- verify-copy -->`, or `verify-copy:win` and `verify-copy:posix` for platform-specific forms, for commands that write files: they run in a throwaway copy of the repo.

## No personal data

This repo is public-facing and generic. Do not commit:

- names, usernames, email addresses, machine names or real home-directory paths (use `/home/me`, `C:\Users\someone`, `example-project`);
- credentials, tokens, API keys, `.env` files or any auth file, even expired ones;
- run logs, transcripts or quota numbers from your real setup (`01-Routing/Runs/` stays empty in the repo, and `config/providers.json` is gitignored);
- client or project names from your private notes, or account and plan identifiers.

`test_docs.py` and `tests/test_skeleton.py` fail on a list of such strings. If a test flags something you believe is fine, change your text rather than the list.

## Adding tests

- Use `unittest` and the standard library only. No new dependencies.
- Write the failing test first, watch it fail for the right reason, then make it pass. Never weaken, skip or delete an assertion to make a check pass; if one is wrong, explain why in the PR.
- Put script tests in `04-Playbooks/scripts/tests/test_<script>.py` and vault-content tests in `tests/`. Tests import scripts by path, so they run from any current directory.
- Cover the awkward cases the project cares about: a repo path with spaces or non-ASCII characters, CRLF and a UTF-8 BOM, Windows backslash paths, missing or malformed config (one line, no traceback), and hooks that must fail open on bad input.
- Keep tests fast and offline. A test that needs the network, a real provider or a live Claude Code session does not belong here.

## Pull requests

- One focused change per PR, with its tests and any doc updates. If you change a command's flags, output or exit status, update the docs that show it; `test_docs.py` will tell you which are stale.
- State what you ran and what you did not (OS, Python version, which suites). Do not claim a check you did not run.
- Changes to the hard invariants, the guard hook or anything that touches secrets are critical: describe the failure mode you are closing, and expect a request for a second reviewer.
- Do not rewrite history on a shared branch (no force-push, squash or amend after review starts). Commit messages say what changed, why and how it was verified.
- Keep example model ids placeholders and make no benchmark, quality or adoption claims in any note or doc.
- Be kind in review. Report correctness defects with the failing path and evidence.

By contributing you agree your work is released under the MIT license in [LICENSE](LICENSE).
