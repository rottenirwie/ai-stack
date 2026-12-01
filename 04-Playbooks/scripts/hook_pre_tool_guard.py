"""Claude Code PreToolUse safety hook blocking secret access and git history rewrites.

A backstop for honest mistakes, NOT a security boundary: it catches an agent (or a person)
accidentally reading credential files or rewriting git history, and it makes no attempt to stop
someone who is deliberately working around it (see ACCEPTED RESIDUAL BYPASSES below). Claude Code
only: other tools do not call this hook. Wire it as a PreToolUse hook (see
``examples/claude-settings.example.json``).

Protocol: the hook event JSON arrives on stdin; exit 2 blocks (the reason goes to stderr and is
shown to the model), exit 0 allows. It never blocks ordinary vault edits or ordinary git commands
and fails open (exit 0) on malformed stdin or any internal error so it cannot break the host.

Design (quote-aware, token based): a shell command is lexed into segments (split on unquoted
``; && || | & newline ( ) {``), each segment into words with quotes removed and redirect targets
(``<f``, ``>f``, ``<<<``) separated. An unquoted ``$(...)`` or backtick substitution and an
ANSI-C ``$'...'`` string stay inside their word, so the surrounding command keeps its options and
operands; the inner command is analysed on its own. Per segment the command word is resolved
(leading ``FOO=bar`` assignments and wrappers such as ``env``/``sudo``/``time``/``xargs`` skipped,
path and ``.exe`` stripped; wrapper option values are path-checked and ``env -S`` is analysed) and
then:

* ``bash|sh|zsh|dash|ksh|fish [options] -c '...'`` (including ``-o pipefail``, ``-lc``, ``--rcfile f``),
  ``su -c '...'``, ``script -c '...'`` and ``eval ...`` are analysed recursively (depth limit
  ``_MAX_DEPTH``), as are ``$(...)``/backtick substitutions, unquoted-heredoc bodies and heredoc or
  piped text fed to a shell (``bash -``, ``bash -s``, ``echo -e '...' | bash``, ``printf '...' | sh``).
  The body of a heredoc with a QUOTED delimiter (``<<'EOF'``, ``<<"EOF"``, ``<<\\EOF``) is literal
  text: it is never lexed, so commit messages may mention backticks, ``$(``, quotes and secret names
  (a heredoc whose delimiter line never appears is malformed and its text is analysed as commands).
* ``powershell|pwsh [options] <script>`` (the script may be positional, ``-Command``, ``/c`` or
  ``-`` for stdin), ``cmd /c ...`` and ``iex``/``Invoke-Expression`` scripts are analysed the same
  way; the script text is analysed, not re-scanned as plain words. The ``PowerShell`` tool and every
  PowerShell script are lexed as PowerShell: the backslash is a path separator (never an escape),
  the backtick is the escape character and ``,`` separates words. Quoted literals and parenthesised
  arguments (``[IO.File]::ReadAllText('.env')``, ``Get-Content ('.env')``) are tested as paths, and a
  PowerShell ``-Name:value`` parameter value is tested as a path. Windows paths are normalised
  (backslashes are separators), so ``type "C:\\My Dir\\.env"`` is blocked like its POSIX twin, as is
  ``copy %USERPROFILE%\\.ssh\\* D:\\bk``.
* ``git`` is parsed (global options skipped) and force-push, ``reset --hard``, ``rebase``,
  ``pull --rebase``/``-r`` (also via ``-c pull.rebase=true``), ``commit --amend`` and
  ``filter-branch``/``filter-repo`` are blocked on real option TOKENS only, so
  ``git commit -m "mentions --amend"`` is allowed. ``-F/--file/-t/--template`` operands are files
  and are path-checked; ``-m/--message`` operands are prose.
* Every argument/redirect target is tested as a path (``is_sensitive_path``, glob aware).
  Prose is not a path: values of ``-m/--message``, ``gh`` titles/bodies, the pattern argument of
  ``rg``/``grep``/``git grep``/``git log -S``, ``jq``/``sed``/``awk`` programs, grep/rg exclusion
  options, git config keys and interpreter ``-c``/``-e`` code are skipped. A token containing
  whitespace is only tested by its BASENAME after the last ``/`` or ``\\`` (so
  ``"/My Dir/.env"`` is blocked while ``"document .env policy"`` is allowed). Quoted string
  literals inside interpreter code (``python -c "open('.env')"``) are tested when their whole
  content is a sensitive name or path.
* Interpreter code that arrives on STDIN is checked like ``-c``/``-e`` code: for ``python``/``py``/
  ``node``/``ruby``/``perl``/``php`` with no ``-c``/``-e`` and no script file (``python3 - <<'EOF'``,
  ``python3 <<< "..."``, ``echo "..." | python3``), the quoted literals in the heredoc, here-string or
  piped text are tested. Heredocs fed to anything else (``cat > f <<EOF``, commit messages) stay prose.
* Patch headers are checked in patch/diff tool inputs or in literal input to patch commands.
* Copying, moving, archiving or uploading a credential DIRECTORY is blocked: a source operand that is
  exactly ``.ssh``/``.aws``/``.gnupg``/``.claude``/``.codex``/``.gemini`` (``~/.ssh``, ``$HOME/.ssh``,
  ``%USERPROFILE%\\.ssh``, quoted, with a trailing ``/`` or ``/*``) for ``cp mv rsync scp rclone tar
  zip 7z gzip xcopy robocopy Copy-Item Compress-Archive aws gsutil`` and similar. The match is by
  directory NAME, so a project-local ``.claude`` folder is blocked too (copy the files you need by
  name). Also blocked: ``tar -C DIR`` when ARCHIVING (extracting INTO a credential directory, as in
  ``tar -xzf a.tgz -C ~/.claude``, is allowed), PowerShell ``-Path:DIR``, ``host:.ssh``, ``.aws/sso/cache``
  and ``.aws/cli/cache``, hidden-file patterns such as ``~/.*`` or ``~/.ss*``, and ``~/.codex/*.json``
  style wildcards (``~/.ssh/*.pub`` is a public key and stays allowed). Listing (``ls ~/.ssh``), reading
  a named non-secret file inside (``cp ~/.ssh/config x``) and copying INTO a credential directory (the
  final operand of ``cp``/``mv``/``rsync``/``scp``) are allowed. ``--exclude``/``-x`` patterns of
  ``tar``/``rsync``/``zip``/``git clean``, ``robocopy /XD /XF`` and ``Copy-Item -Exclude`` name what to
  leave out and are prose.
* Recursive searches (``rg``/``grep -r``/Grep tool) whose directory operand is exactly a credential
  directory (``~/.ssh``, ``~/.aws``, ``~/.gnupg``, ``~/.claude``, ``~/.codex``, ``~/.gemini``, also
  ``~/.codex/*`` and the ``.aws/sso/cache`` and ``.aws/cli/cache`` token caches) are blocked unless
  restricted to non-secret file types (``*.md``, ``*.toml`` ...); a negated glob (``!*.md``) is not a
  restriction. ``find <credential dir>`` is blocked when it runs ``-exec``/``-ok`` or pipes its output (only the
  search roots in front of the first predicate count; ``-name '*.md'`` restricts it to non-secret files), as
  is a piped ``Get-ChildItem <credential dir> -Recurse``.

So "blocks credential directories" means: known secret FILES inside them, recursive searches of them
and copies/archives of them are blocked; reading other files inside them (``~/.ssh/config``,
``~/.codex/config.toml``) and listing them is not.

Cost control: analysis has a hard monotonic deadline (``_BUDGET_SECONDS``), a maximum analysed
length (``_MAX_COMMAND_CHARS``) and nesting caps. The top-level segment checks always run first;
on exhaustion the unanalysed remainder (deeper nesting, text past the cap) fails open. Trade-off:
the budget is wall-clock time, so on a machine that stalls a single call for longer than the budget
(1.5 s, normally spent in milliseconds) a violation hidden in nested code (``bash -c``, ``$(...)``)
can be missed, while violations in the top-level command are always caught. That is the deliberate
price of never hanging the host; a larger budget only moves the cliff.

ACCEPTED RESIDUAL BYPASSES (not solved on purpose; this is a backstop against honest mistakes,
NOT a security boundary): string concatenation (``'.e'+'nv'``), variable indirection
(``f=.env; cat $f``), ``eval "$var"``, base64/encoding tricks (including PowerShell
``-EncodedCommand``), interpreter code that builds a path dynamically or reads it from a file
(also when that code arrives on stdin), PowerShell .NET calls whose path is built at run time,
git aliases, shell
functions, secrets nested deeper than ``_MAX_DEPTH`` or beyond ``_MAX_COMMAND_CHARS`` or past the
time budget, credential stores that are not listed (``~/.kube``, ``~/.docker``, ``~/.config/gh``
...), and ``~/.codex/*`` style wildcard operands of ordinary readers such as ``cat`` (a wildcard
source operand of a copy/archive command IS blocked). Known residual FALSE POSITIVES: a quoted
literal such as ``"auth.json"`` inside interpreter code or a ``.key`` filename passed as a plain
argument, prose that contains ``dir/.env`` inside a quoted argument of a command that is not
listed as prose-taking, and ``.env*`` matching names such as ``.environment.yml``.
``.*rc``-style hidden-file globs are allowed only while they keep fewer than 3 literal characters
after ``.*`` (``.*netrc`` is blocked), and a hidden-file name needs a literal ``.`` in the glob
(``*git*``, ``*env*`` and ``*rc`` are allowed, ``*.env*`` and ``.env*`` are blocked).
"""

from __future__ import annotations

import collections
import fnmatch
import json
import re
import sys
import time


_SENSITIVE_BASENAMES = {
    "auth.json",
    ".credentials.json",
    "credentials.json",
    "oauth_creds.json",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    ".npmrc",
    ".netrc",
    "_netrc",
    ".git-credentials",
    ".pypirc",
    "secring.gpg",
    ".claude.json",
}
_SSH_KEYS = ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
_SAFE_ENV_PREFIXES = (".env.example", ".env.sample", ".env.template", ".env.dist")
_GLOB_NAMES = sorted(_SENSITIVE_BASENAMES) + [".env", ".envrc"]
_GLOB_CHARS = "*?["

# Cost control.
_BUDGET_SECONDS = 1.5
_MAX_COMMAND_CHARS = 200_000
_MAX_DEPTH = 32
_MAX_BRACES = 64
_MAX_EXPAND_CHARS = 4096
_MAX_GLOB_NAME = 128
_MAX_PATCH_CHARS = 1_000_000
_DEADLINE = 0.0


class _BudgetExceeded(Exception):
    """Raised inside nested analysis (depth > 0) once the time budget is spent."""


def _tick(depth: int) -> None:
    if depth > 0 and _DEADLINE and time.monotonic() > _DEADLINE:
        raise _BudgetExceeded()


_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
_WINDOWS_SHELLS = {"powershell", "pwsh", "cmd"}
# Launchers whose ``-c``/``--command`` operand is a shell command line.
_COMMAND_LAUNCHERS = {"su", "script"}
_SHELL_VALUE_OPTS = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}
_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!"}
# wrapper -> options that consume the following word as their value
_WRAPPERS = {
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "command": set(),
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-T", "-U", "--user", "--group", "--host",
             "--prompt", "--close-from", "--chdir", "--chroot", "--role", "--type", "--other-user"},
    "time": {"-f", "-o", "--format", "--output"},
    "nohup": set(),
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    # ``-l`` / ``--max-lines`` (like ``-i`` / ``-e``) take an OPTIONAL attached value, so they never
    # consume the following word, which is the wrapped command.
    "xargs": {"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a", "--arg-file", "--delimiter", "--max-args",
              "--max-procs", "--max-chars", "--eof"},
}

_GIT_GLOBAL_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix",
                          "--config-env", "--attr-source"}
_GIT_LOG_SPEC = {"prose_short": "SG", "prose_long": ("--grep", "--author", "--committer", "--since",
                                                      "--until", "--after", "--before", "--format",
                                                      "--pretty", "--date")}
_GIT_MESSAGE_SPEC = {"prose_short": "m", "value_short": "F", "prose_long": ("--message",),
                     "value_long": ("--file",)}
_GIT_SPECS = {
    # -C/-c are commit-ish (prose); -F/--file and -t/--template name files that git READS.
    "commit": {"prose_short": "mCc", "value_short": "Ft",
               "prose_long": ("--message", "--reuse-message", "--reedit-message", "--author", "--date",
                              "--trailer", "--fixup", "--squash", "--cleanup"),
               "value_long": ("--file", "--template")},
    "tag": _GIT_MESSAGE_SPEC,
    "merge": _GIT_MESSAGE_SPEC,
    "stash": {"prose_short": "m", "prose_long": ("--message",)},
    "notes": {"prose_short": "mCc", "value_short": "F", "prose_long": ("--message", "--reuse-message"),
              "value_long": ("--file",)},
    "revert": {"prose_short": "m"},
    "cherry-pick": {"prose_short": "m"},
    "push": {"prose_short": "o", "prose_long": ("--push-option", "--receive-pack", "--exec", "--repo")},
    "log": _GIT_LOG_SPEC,
    "diff": _GIT_LOG_SPEC,
    "show": _GIT_LOG_SPEC,
    "rev-list": _GIT_LOG_SPEC,
    "shortlog": _GIT_LOG_SPEC,
    "whatchanged": _GIT_LOG_SPEC,
    "grep": {"prose_short": "e", "value_short": "ABCmf", "prose_long": ("--regexp",),
             "value_long": ("--file", "--max-depth", "--context", "--after-context", "--before-context"),
             "pattern_first": True, "pattern_opts": ("-e", "-f", "--regexp", "--file")},
    "config": {"value_short": "f", "value_long": ("--file",)},
    "clean": {"prose_short": "e", "prose_long": ("--exclude",)},
}
_GREP_SPEC = {
    "prose_short": "e", "value_short": "ABCmdDf",
    "prose_long": ("--regexp", "--exclude", "--exclude-dir"),
    "value_long": ("--file", "--include", "--exclude-from", "--max-count",
                   "--label", "--after-context", "--before-context", "--context", "--binary-files",
                   "--devices", "--directories"),
    "restrict_long": ("--include",),
    "pattern_first": True, "pattern_opts": ("-e", "-f", "--regexp", "--file"),
}
_RG_SPEC = {
    "prose_short": "e", "value_short": "ABCmgtTjMrdEf", "prose_long": ("--regexp",),
    "value_long": ("--file", "--glob", "--iglob", "--type", "--type-not", "--type-add", "--max-depth",
                   "--max-count", "--replace", "--context", "--after-context", "--before-context",
                   "--threads", "--sort", "--sortr", "--engine", "--encoding", "--max-filesize",
                   "--max-columns", "--color", "--colors", "--path-separator", "--pre", "--pre-glob",
                   "--ignore-file"),
    "restrict_short": "gt", "restrict_long": ("--glob", "--iglob", "--type"),
    "pattern_first": True, "pattern_opts": ("-e", "-f", "--regexp", "--file"),
}
_AG_SPEC = {"prose_short": "", "value_short": "ABCmGgpd", "pattern_first": True}
_AWK_SPEC = {"prose_short": "e", "value_short": "Ffv", "pattern_first": True, "pattern_opts": ("-e", "-f")}
_SED_SPEC = {"prose_short": "e", "value_short": "f", "prose_long": ("--expression",),
             "value_long": ("--file",), "pattern_first": True,
             "pattern_opts": ("-e", "-f", "--expression", "--file")}
_JQ_SPEC = {"value_short": "f", "pattern_first": True, "pattern_opts": ("-f",)}
_NODE_SPEC = {"prose_short": "ep", "value_short": "r", "prose_long": ("--eval", "--print"),
              "value_long": ("--require",)}
_TARGET_DIR_SPEC = {"value_short": "t", "value_long": ("--target-directory",)}
_TAR_SPEC = {"value_short": "C", "value_long": ("--directory",), "prose_long": ("--exclude",)}
_COMMAND_SPECS = {
    "grep": _GREP_SPEC, "egrep": _GREP_SPEC, "fgrep": _GREP_SPEC, "zgrep": _GREP_SPEC,
    "rg": _RG_SPEC, "ag": _AG_SPEC, "ack": _AG_SPEC,
    "awk": _AWK_SPEC, "gawk": _AWK_SPEC, "mawk": _AWK_SPEC, "nawk": _AWK_SPEC,
    "sed": _SED_SPEC, "jq": _JQ_SPEC, "yq": _JQ_SPEC,
    "node": _NODE_SPEC, "nodejs": _NODE_SPEC,
    "ruby": {"prose_short": "e", "value_short": "rI"},
    "perl": {"prose_short": "eE"},
    "php": {"prose_short": "r"},
    # gh: titles/bodies/notes are prose; --body-file and -F name files that gh READS.
    "gh": {"prose_short": "tb", "value_short": "F",
           "prose_long": ("--title", "--body", "--notes", "--message", "--subject", "--comment"),
           "value_long": ("--body-file", "--notes-file")},
    "cp": _TARGET_DIR_SPEC, "mv": _TARGET_DIR_SPEC, "ditto": _TARGET_DIR_SPEC,
    "tar": _TAR_SPEC, "bsdtar": _TAR_SPEC,
    # Exclusion patterns name what to LEAVE OUT, so they are prose, not files that are read.
    "rsync": {"prose_short": "f", "prose_long": ("--exclude", "--filter"),
              "value_long": ("--exclude-from", "--files-from")},
    "zip": {"prose_short": "x", "prose_long": ("--exclude",)},
    "curl": {"value_short": "dFKbc",
             "value_long": ("--data", "--data-raw", "--data-binary", "--data-urlencode", "--form",
                            "--config", "--netrc-file", "--key", "--cert", "--cacert")},
}
_PYTHON_SPEC = {"prose_short": "cm", "value_short": "WX"}
# Tools whose arguments are filter programs: a dotted ``.foo.key`` word is a filter, not a key file.
_FILTER_TOOLS = {"jq", "yq", "sed", "awk", "gawk", "mawk", "nawk", "node", "nodejs", "perl", "ruby"}
_INTERPRETERS = {"node", "nodejs", "ruby", "perl", "php"}
# Commands that copy/move/upload: every operand but the last is a source (the last is the destination
# unless -t/--target-directory names it). Archivers and Windows copy tools treat every operand as a source.
_COPY_COMMANDS = {"cp", "mv", "rsync", "scp", "rclone", "ditto"}
_ARCHIVE_COMMANDS = {
    "tar", "bsdtar", "zip", "7z", "7za", "7zr", "rar", "gzip", "cpio", "pax", "jar",
    "xcopy", "robocopy", "copy", "move", "copy-item", "move-item", "compress-archive",
    "aws", "gsutil", "azcopy",
}
_SEARCH_TOOLS = {"grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack"}
_ALWAYS_RECURSIVE = {"rg", "ag", "ack"}

_CRED_DIR_NAMES = {".claude", ".codex", ".gemini", ".ssh", ".aws", ".gnupg"}
_PATCH_TOOLS = {"apply_patch", "patch", "diff"}
_SAFE_SEARCH_SUFFIXES = (".md", ".toml", ".txt", ".yaml", ".yml", ".py", ".sh", ".rules", ".pub", ".mdx")
_SAFE_SEARCH_TYPES = {"md", "markdown", "toml", "txt", "yaml", "yml", "py", "python", "sh"}

_PLAIN_RE = re.compile(r"[^ \t\r\f\v\n\\'\"<>&;|()`#$]+")
_PS_PLAIN_RE = re.compile(r"[^ \t\r\f\v\n\\'\"<>&;|()`#$,]+")
_DQ_PLAIN_RE = re.compile(r'[^\\"$`]+')
_P_PLAIN_RE = re.compile(r"[^\\'\"$`()<#\n]+")
_D_PLAIN_RE = re.compile(r'[^\\"$`]+')
_PAREN_RE = re.compile(r"[()]")
_SUBST_RE = re.compile(r"\\.|\$\(|`", re.DOTALL)
_HEREDOC_LINE_RE = re.compile(
    r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^']*)'|\"([^\"]*)\"|\\?([^\s'\"<>;&|()\\]+))")
_POWERSHELL_PARAM = re.compile(r"-[A-Za-z]{2,}:.")
# Greedy captures only (no lazy quantifier followed by a trailing-space class): the lazy form
# backtracked quadratically on long runs of spaces and a regex cannot be interrupted by the
# deadline. Callers strip() each group, so trailing blanks are harmless.
_PATCH_RES = (
    re.compile(r"^\*\*\* (?:Update|Add|Delete) File:[ \t]*([^\n]+)$", re.MULTILINE),
    re.compile(r"^\*\*\* Move to:[ \t]*([^\n]+)$", re.MULTILINE),
    re.compile(r"^(?:---|\+\+\+)[ \t]+(?:[ab]/)?([^\t\n]+)(?:\t[^\n]*)?$", re.MULTILINE),
    re.compile(r"^diff --git a/([^\n]+) b/([^\n]+)$", re.MULTILINE),
)


def _configure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Path / glob classification
# ---------------------------------------------------------------------------

def _cred_reason(name: str) -> str:
    return f"access to sensitive credential/auth file {name!r} is prohibited"


def _env_reason(name: str) -> str:
    return f"access to environment secret file {name!r} is prohibited"


def _key_reason(name: str) -> str:
    return f"access to private key/certificate file {name!r} is prohibited"


def _segment_reason(text: str) -> str:
    return f"access to sensitive credential path {text!r} is prohibited"


def _dir_reason(text: str) -> str:
    return (f"recursive search of credential directory {text!r} is prohibited; "
            "restrict it to non-secret files such as *.md")


def _plain_reason(low: list):
    """Return (kind, reason) for a non-glob path (lower-cased segments), else None."""
    name = low[-1]
    if name in _SENSITIVE_BASENAMES:
        return "cred", _cred_reason(name)
    if name.startswith(".env") and not name.startswith(_SAFE_ENV_PREFIXES):
        return "env", _env_reason(name)
    if name.endswith(_SENSITIVE_SUFFIXES):
        return "key", _key_reason(name)
    seen_ssh = False  # one linear pass: a path may repeat ``.ssh`` tens of thousands of times
    for k, part in enumerate(low):
        if seen_ssh and part.startswith("id_") and not part.endswith(".pub"):
            return "seg", _segment_reason(".ssh/" + part)
        if part == ".ssh":
            seen_ssh = True
        elif part == ".aws" and low[k + 1:k + 2] == ["credentials"]:
            return "seg", _segment_reason(".aws/credentials")
        elif part == ".aws" and low[k + 1:k + 3] in (["sso", "cache"], ["cli", "cache"]) and len(low) > k + 3:
            return "seg", _segment_reason(".aws/" + low[k + 1] + "/cache")
    return None


# A wildcard such as ``*.env.ts`` names source or documentation files, not an environment secret.
_CODE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".md", ".mdx", ".go", ".rs", ".rb",
                  ".java", ".cs", ".cpp", ".c", ".h", ".hpp", ".html", ".css", ".scss", ".vue", ".svelte")
_GLOB_CLASS_RE = re.compile(r"\[[^\]]+\]")
# A trailing extension wildcard (``.json``, ``.js*``, ``json*``) does not count as literal text.
_GLOB_EXT_RE = re.compile(r"(?:\.json|\.jso|\.js|json|jso|js)(?=[*?]*$)")


def _glob_reason(low: list):
    """Reason for a wildcard basename that can only be meant to hit a secret name."""
    name = low[-1]
    if len(name) > _MAX_GLOB_NAME:
        return None
    flat = _GLOB_CLASS_RE.sub("", name)  # ``[a-z]`` and ``[!.]`` stand for one unknown character
    counted = _GLOB_EXT_RE.sub("", flat, count=1)
    literals = sum(1 for ch in counted if ch not in "*?[]")
    broad_hidden = flat.startswith(".*") and sum(1 for ch in flat[2:] if ch not in "*?[]") < 3
    if not broad_hidden and literals >= 2:
        for cand in _GLOB_NAMES:
            # A hidden-file name needs a literal ``.`` in the pattern (``*git*``, ``*env*`` and ``*rc``
            # are not about secrets) unless the pattern spells out a long, specific suffix.
            if cand.startswith((".", "_")) and "." not in name and literals < 4:
                continue
            if fnmatch.fnmatchcase(cand, name):
                return _env_reason(cand) if cand.startswith(".env") else _cred_reason(cand)
    if (".env." in name and not name[name.index(".env."):].startswith(_SAFE_ENV_PREFIXES)
            and not (not name.startswith(".env.") and name.endswith(_CODE_SUFFIXES))):
        return _env_reason(name)  # ``*.env.local``, ``**/*.env.*`` (``*.env.ts`` is a source file)
    if len(low) >= 2:
        parent = low[-2]
        if parent == ".ssh" and any(fnmatch.fnmatchcase(k, name) for k in _SSH_KEYS):
            return _segment_reason(".ssh/" + name)
        if parent == ".aws" and fnmatch.fnmatchcase("credentials", name):
            return _segment_reason(".aws/" + name)
    return None


def _expand_once(token: str):
    start = token.find("{")
    while start != -1:
        if start > 0 and token[start - 1] == "$":
            start = token.find("{", start + 1)
            continue
        depth = 0
        commas = []
        end = -1
        for pos in range(start, len(token)):
            ch = token[pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = pos
                    break
            elif ch == "," and depth == 1:
                commas.append(pos)
        if end != -1 and commas:
            pieces = []
            last = start + 1
            for pos in commas + [end]:
                pieces.append(token[last:pos])
                last = pos + 1
            return [token[:start] + piece + token[end + 1:] for piece in pieces]
        start = token.find("{", start + 1)
    return None


def _expand_braces(token: str, limit: int = 32) -> list:
    # Pathological brace nesting is not expanded (fail open on the expansion only).
    if len(token) > _MAX_EXPAND_CHARS or token.count("{") > _MAX_BRACES:
        return [token]
    out = [token]
    for _ in range(4):
        changed = False
        nxt = []
        for item in out:
            parts = _expand_once(item)
            if parts is None:
                nxt.append(item)
            else:
                nxt.extend(parts)
                changed = True
        out = nxt[:limit]
        if not changed:
            break
    return out


def _single_path_reason(text: str, mode: str):
    text = text.replace("\\", "/")
    parts = [p for p in text.split("/") if p and p != "."]
    if not parts:
        return None
    low = [p.casefold() for p in parts]
    hit = _plain_reason(low)
    if hit and hit[0] == "key" and "/" not in text:
        # ``.foo.key`` is a jq/sed/awk filter; ``trailer.sign.key`` is a git config key.
        if mode == "config" or (mode == "filter" and text.startswith(".") and low[-1].endswith(".key")):
            hit = None
    if hit:
        return hit[1]
    if any(ch in low[-1] for ch in _GLOB_CHARS):
        return _glob_reason(low)
    return None


def _path_reason(raw: str, mode: str = ""):
    cleaned = raw.strip().strip("'\"")
    if not cleaned:
        return None
    for cand in _expand_braces(cleaned):
        reason = _single_path_reason(cand, mode)
        if reason:
            return reason
    return None


def is_sensitive_path(raw_path: str) -> str | None:
    """Return a reason string if ``raw_path`` targets a secret/credential file, else None."""
    if not isinstance(raw_path, str):
        return None
    return _path_reason(raw_path)


def _text_path_reason(text: str, mode: str = ""):
    """Path test for one word. Whitespace words are prose unless they contain a separator, in which
    case only the BASENAME after the last ``/`` or ``\\`` is tested, together with the contiguous
    whitespace-free directory names in front of it (``/My Docs/.aws/sso/cache/x.json``)."""
    if not any(ch.isspace() for ch in text):
        return _path_reason(text, mode)
    if "/" in text or "\\" in text:
        parts = [piece.strip() for piece in re.split(r"[\\/]", text.rstrip("/\\ \t"))]
        base = parts[-1]
        if base:
            reason = _path_reason(base, mode)
            if reason:
                return reason
            tail = []
            for piece in reversed(parts):
                if not piece or any(ch.isspace() for ch in piece):
                    break
                tail.append(piece)
            if len(tail) >= 2:
                tail.reverse()
                return _path_reason("/".join(tail), mode)
    return None


def _shell_token_reason(token: str, mode: str = "", role: str = ""):
    """Reason if one shell word (quotes already removed) names a secret path."""
    text = token.strip()
    if not text:
        return None
    if any(ch.isspace() for ch in text):
        return _text_path_reason(text, mode)
    if text[0] == "!" and len(text) > 1 and role == "restriction":
        return None  # negated exclusion glob such as rg -g '!.env'
    cands = [text]
    if "=" in text and not text.startswith("="):
        cands.append(text.split("=", 1)[1])
    if ":" in text:
        cands.extend(piece for piece in text.split(":") if piece)
    for cand in cands:
        cand = cand.lstrip("@")
        if cand:
            reason = _path_reason(cand, mode)
            if reason:
                return reason
    return None


def _iter_literals(code: str):
    """Yield the content of every ``'...'``, ``"..."`` and JavaScript `...` literal on a single line.

    A backslash pairs with the next character, so an escaped quote does not end a literal, and
    Windows paths such as ``'C:\\a b\\.env'`` are seen whole. Linear: once a quote character has
    failed to find its closing partner on a line, later quotes of that kind on the same line are
    plain text (a regular expression retried each of them and went quadratic).
    """
    n = len(code)
    dead = {}  # quote character -> end of the line on which a literal failed to close
    i = 0
    while i < n:
        quote = code[i]
        if quote not in "'\"`" or dead.get(quote, -1) > i:
            i += 1
            continue
        j = i + 1
        while j < n:
            ch = code[j]
            if ch == quote:
                break
            if ch == "\n":
                j = n
                break
            if ch == "\\":
                if j + 1 >= n or code[j + 1] == "\n":
                    j = n
                    break
                j += 2
            else:
                j += 1
        if j >= n:
            line_end = code.find("\n", i)
            dead[quote] = n if line_end < 0 else line_end
            i += 1
            continue
        yield code[i + 1:j]
        i = j + 1


def _literal_reason(code: str):
    """Reason if a QUOTED string literal in interpreter code is exactly a sensitive name/path."""
    for content in _iter_literals(code):
        if content and (reason := _text_path_reason(content)):
            return reason
    return None


_CRED_CACHE_DIRS = {(".aws", "sso", "cache"), (".aws", "cli", "cache")}
_TARGET_DIR_COMMANDS = {"cp", "mv", "ditto"}
_COPY_GLOB_TAILS = ("*", ".*", "*.*", "**")


def _path_parts(text: str) -> list:
    return [p for p in text.strip().strip("'\"").replace("\\", "/").split("/") if p and p != "."]


def _dotglob_hits_credential_dir(name: str) -> bool:
    """``.*`` / ``.ss*`` style hidden-file globs that select a credential directory."""
    if not name.startswith(".") or len(name) > _MAX_GLOB_NAME or not any(ch in name for ch in _GLOB_CHARS):
        return False
    return any(fnmatch.fnmatchcase(cred, name.casefold()) for cred in _CRED_DIR_NAMES)


def _tar_extracts(toks) -> bool:
    """True when the ``tar`` invocation extracts (``-x``, ``--extract``, ``--get``, ``xzf``) and does not create."""
    letters = ""
    for k, (tok, role) in enumerate(toks):
        if role == "opt":
            if tok in ("--extract", "--get"):
                letters += "x"
            elif tok in ("--create", "--append", "--update", "--list"):
                letters += "c"
            elif not tok.startswith("--") and tok.startswith("-"):
                letters += tok[1:]
        elif k == 0 and role == "pos" and tok.isalpha():
            letters += tok  # the old-style bundle ``tar xzf archive.tgz``
    return "x" in letters and not any(ch in letters for ch in "cru")


def _copy_dir_reason(base: str, toks):
    """Reason if a copy/move/archive/upload command names a credential directory as a SOURCE operand."""
    if base not in _COPY_COMMANDS and base not in _ARCHIVE_COMMANDS:
        return None
    operands = [tok for tok, role in toks if role == "pos"]
    target_named = base in _TARGET_DIR_COMMANDS and any(role == "value" for _, role in toks)
    if base in _COPY_COMMANDS and len(operands) >= 2 and not target_named:
        operands = operands[:-1]  # the final operand is the destination
    if base in ("tar", "bsdtar") and not _tar_extracts(toks):
        # ``-C DIR`` / ``--directory=DIR`` names the directory that is archived. When EXTRACTING it is
        # the destination (``tar -xzf plugin.tgz -C ~/.claude``), which is allowed like ``cp x ~/.claude``.
        operands += [tok for tok, role in toks if role == "value"]
    for tok, role in toks:
        if role == "opt":  # PowerShell ``-Path:~\.ssh`` / ``-LiteralPath:~\.ssh``
            name, sep, value = tok.partition(":")
            if sep and value and name.casefold() in ("-path", "-literalpath"):
                operands.append(value)
    for operand in operands:
        for piece in _expand_braces(operand.strip()):
            piece = piece.strip("'\"")
            head, sep, rest = piece.partition(":")
            if sep and len(head) > 1 and "/" not in head and "\\" not in head:
                piece = rest  # ``host:.ssh``, ``remote:.aws`` (a one-letter head is a drive)
            parts = _path_parts(piece)
            if parts and _dotglob_hits_credential_dir(parts[-1]):
                return ("copying or archiving a hidden-file pattern that selects a credential directory "
                        "is prohibited; name specific non-secret files instead")
            if (len(parts) > 1 and any(ch in parts[-1] for ch in _GLOB_CHARS)
                    and not _restricted_to_safe_files(parts[-1])):
                parts.pop()  # ~/.ssh/*, ~/.codex/*.json and ~/.codex/** name the directory's content
            low = [p.casefold() for p in parts]
            if low and low[-1] in _CRED_DIR_NAMES:
                return (f"copying or archiving credential directory {low[-1]!r} is prohibited; "
                        "name specific non-secret files instead")
            if tuple(low[-3:]) in _CRED_CACHE_DIRS:
                return (f"copying or archiving credential directory {'/'.join(low[-3:])!r} is prohibited; "
                        "name specific non-secret files instead")
    return None


def _cred_dir_reason(text: str):
    """Reason if ``text`` is exactly a credential directory (not a file or subdirectory inside it)."""
    parts = _path_parts(text)
    if len(parts) > 1 and parts[-1] in _COPY_GLOB_TAILS:
        parts.pop()  # ``~/.codex/*`` names the directory's whole content
    if not parts:
        return None
    low = tuple(p.casefold() for p in parts)
    if low[-1] in _CRED_DIR_NAMES:
        return _dir_reason(low[-1])
    if low[-3:] in _CRED_CACHE_DIRS:
        return _dir_reason("/".join(low[-3:]))
    return None


def _restricted_to_safe_files(value: str) -> bool:
    for piece in _expand_braces(value.strip()):
        piece = piece.strip()
        if not piece or piece.startswith("!"):
            return False  # an empty or negated glob selects everything BUT the safe files
        base = piece.replace("\\", "/").rsplit("/", 1)[-1].casefold()
        if not (base.endswith(_SAFE_SEARCH_SUFFIXES) or base in _SAFE_SEARCH_TYPES):
            return False
    return True


def _patch_reason(text: str):
    """Reason if patch/diff text targets a sensitive path (apply_patch or unified diff headers)."""
    if "***" not in text and "---" not in text and "+++" not in text and "diff --git" not in text:
        return None
    text = text[:_MAX_PATCH_CHARS].replace("\r\n", "\n")
    # Inside an ``apply_patch`` envelope only the ``***`` headers name files; a body line such as
    # ``--- auth.json`` is a deleted text line, not a unified-diff header.
    regexes = _PATCH_RES[:2] if "*** Begin Patch" in text else _PATCH_RES
    for regex in regexes:
        for match in regex.finditer(text):
            for group in match.groups():
                if group and (reason := _text_path_reason(group.strip().strip("\"'"))):
                    return reason
    return None


# ---------------------------------------------------------------------------
# Shell lexer
# ---------------------------------------------------------------------------

def _backtick_end(cmd: str, start: int) -> int:
    """Index of the closing backtick (honouring ``\\```), or len(cmd) when unterminated."""
    pos = start
    while True:
        found = cmd.find("`", pos)
        if found < 0:
            return len(cmd)
        k = found - 1
        slashes = 0
        while k >= start and cmd[k] == "\\":
            slashes += 1
            k -= 1
        if slashes % 2 == 0:
            return found
        pos = found + 1


def _heredoc_op(cmd: str, i: int):
    """Parse ``<<[-]DELIM`` at ``cmd[i]``. Returns (delim, strip_tabs, quoted, end) or None."""
    n = len(cmd)
    j = i + 2
    strip = False
    if j < n and cmd[j] == "-":
        strip = True
        j += 1
    while j < n and cmd[j] in " \t":
        j += 1
    out = []
    quoted = False
    while j < n:
        ch = cmd[j]
        if ch in " \t\r\n;&|()<>":
            break
        if ch in "'\"":
            end = cmd.find(ch, j + 1)
            if end < 0:
                end = n
            out.append(cmd[j + 1:end])
            quoted = True
            j = end + 1
        elif ch == "\\":
            quoted = True
            if j + 1 < n:
                out.append(cmd[j + 1])
            j += 2
        else:
            out.append(ch)
            j += 1
    delim = "".join(out)
    if not delim:
        return None
    return delim, strip, quoted, j


def _read_heredoc(cmd: str, pos: int, delim: str, strip: bool):
    """Read a heredoc body starting at ``pos``.

    Returns (body, position after the delimiter line, whether the delimiter line was found).
    """
    n = len(cmd)
    start = pos
    while pos < n:
        nl = cmd.find("\n", pos)
        line = cmd[pos:] if nl < 0 else cmd[pos:nl]
        nxt = n if nl < 0 else nl + 1
        if line.endswith("\r"):
            line = line[:-1]
        if (line.lstrip("\t") if strip else line) == delim:
            return cmd[start:pos].rstrip("\n"), nxt, True
        pos = nxt
    return cmd[start:].rstrip("\n"), n, False


def _simple_paren_end(cmd: str, start: int) -> int:
    """Linear fallback: matching ``)`` by counting parentheses only (ignores quoting)."""
    depth = 1
    for match in _PAREN_RE.finditer(cmd, start):
        if match.group() == "(":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return match.start()
    return len(cmd)


def _subst_end(cmd: str, start: int, depth: int = 0) -> int:
    """Index of the ``)`` closing a ``$(`` whose content starts at ``start`` (len(cmd) if unterminated).

    Iterative and quote/heredoc aware: single quotes, double quotes, nested ``$(``/``(``, backticks,
    comments and heredoc bodies (which are skipped whole) are understood. Nesting beyond
    ``_MAX_DEPTH`` falls back to plain parenthesis counting (linear).
    """
    n = len(cmd)
    stack = ["P"]
    pending = collections.deque()
    i = start
    steps = 0
    while i < n:
        steps += 1
        if not steps & 255:
            _tick(depth)
        if len(stack) > _MAX_DEPTH:
            return _simple_paren_end(cmd, start)
        top = stack[-1]
        if top == "D":
            match = _D_PLAIN_RE.match(cmd, i)
            if match:
                i = match.end()
                continue
            c = cmd[i]
            if c == "\\":
                i += 2
            elif c == '"':
                stack.pop()
                i += 1
            elif c == "$" and cmd.startswith("(", i + 1):
                stack.append("P")
                i += 2
            elif c == "`":
                i = _backtick_end(cmd, i + 1) + 1
            else:
                i += 1
            continue
        match = _P_PLAIN_RE.match(cmd, i)
        if match:
            i = match.end()
            continue
        c = cmd[i]
        if c == "\\":
            i += 2
        elif c == "'":
            end = cmd.find("'", i + 1)
            if end < 0:
                return n
            i = end + 1
        elif c == '"':
            stack.append("D")
            i += 1
        elif c == "$":
            if cmd.startswith("(", i + 1):
                stack.append("P")
                i += 2
            else:
                i += 1
        elif c == "`":
            i = _backtick_end(cmd, i + 1) + 1
        elif c == "(":
            stack.append("P")
            i += 1
        elif c == ")":
            stack.pop()
            if not stack:
                return i
            i += 1
        elif c == "<":
            if cmd.startswith("<<<", i):
                i += 3
            elif cmd.startswith("<<", i):
                op = _heredoc_op(cmd, i)
                if op is None:
                    i += 2
                else:
                    pending.append(op[:3])
                    i = op[3]
            else:
                i += 1
        elif c == "#":
            if i == start or cmd[i - 1] in " \t\n;&|()":
                end = cmd.find("\n", i)
                i = n if end < 0 else end
            else:
                i += 1
        elif c == "\n":
            i += 1
            while pending:
                delim, strip, _quoted = pending.popleft()
                _body, i, _found = _read_heredoc(cmd, i, delim, strip)
        else:
            i += 1
    return n


def _scan_substitutions(text: str, depth: int) -> list:
    """Inner strings of the ``$(...)`` and backtick substitutions that are live in ``text``."""
    out = []
    pos = 0
    while True:
        match = _SUBST_RE.search(text, pos)
        if not match:
            break
        token = match.group()
        if token[0] == "\\":
            pos = match.end()
        elif token == "$(":
            end = _subst_end(text, match.end(), depth)
            out.append(text[match.end():end])
            pos = end + 1
        else:
            end = _backtick_end(text, match.end())
            out.append(text[match.end():end].replace("\\`", "`"))
            pos = end + 1
    return out


def _ansi_c_end(cmd: str, start: int) -> int:
    """Index of the closing ``'`` of an ANSI-C ``$'...'`` string whose content starts at ``start``."""
    n = len(cmd)
    pos = start
    while pos < n:
        ch = cmd[pos]
        if ch == "\\":
            pos += 2
        elif ch == "'":
            return pos
        else:
            pos += 1
    return n


_ANSI_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"'}


def _ansi_c_text(inner: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ANSI_ESCAPES.get(m.group(1), m.group(0)), inner, flags=re.DOTALL)


def _lex(cmd: str, depth: int = 0, powershell: bool = False):
    """Lex a command into segments, their heredocs, substitutions, and pipe receivers.

    A segment contains (word, redirect operator or False) pairs. Raises ValueError on
    unterminated quotes. Only unquoted heredocs contribute substitutions. With ``powershell`` the
    backslash is an ordinary character, the backtick is the escape character and ``,`` separates words.
    """
    segs: list = []
    cur: list = []
    buf: list = []
    subs: list = []
    bodies: dict = {}
    pipe_receivers: set = set()
    pending = collections.deque()
    have = False
    quoted = False
    redir = False
    win = False  # the current word already looks like a Windows path (``C:``, ``%VAR%``, a backslash)
    plain_re = _PS_PLAIN_RE if powershell else _PLAIN_RE
    n = len(cmd)
    i = 0
    steps = 0

    def end_segment() -> None:
        nonlocal cur, redir
        if cur:
            segs.append(cur)
        cur = []
        redir = False

    def flush() -> None:
        nonlocal buf, have, quoted, redir, win
        win = False
        if not have:
            return
        text = "".join(buf)
        was_quoted = quoted
        buf = []
        have = False
        quoted = False
        if text in ("{", "}") and not was_quoted:
            end_segment()
        else:
            cur.append((text, redir))
            redir = False

    def read_bodies(pos: int) -> int:
        while pending:
            index, delim, strip, delim_quoted = pending.popleft()
            body, pos, found = _read_heredoc(cmd, pos, delim, strip)
            if strip:
                body = re.sub(r"(?m)^\t+", "", body)
            bodies.setdefault(index, []).append(body)
            if not found and body.strip():
                # Malformed: the delimiter never appears, so every later line is swallowed as text.
                # Analyse that text as commands too rather than let it hide what follows.
                subs.append(body)
            elif not delim_quoted:
                subs.extend(_scan_substitutions(body, depth))
        return pos

    while i < n:
        steps += 1
        if not steps & 255:
            _tick(depth)
        if (powershell and not have and cmd.startswith("@", i) and cmd[i + 1:i + 2] in ("'", '"')
                and cmd[i + 2:i + 3] in ("\n", "\r")):
            # PowerShell here-string ``@'`` NEWLINE text NEWLINE ``'@`` (or ``@"`` ... ``"@``): one word.
            terminator = "\n" + cmd[i + 1] + "@"
            end = cmd.find(terminator, i + 2)
            if end < 0:
                raise ValueError("unterminated here-string")
            buf.append(cmd[i + 3:end].replace("\r", ""))
            have = True
            quoted = True
            i = end + len(terminator)
            continue
        match = plain_re.match(cmd, i)
        if match:
            chunk = match.group()
            buf.append(chunk)
            if "%" in chunk:
                win = True
            have = True
            i = match.end()
            continue
        c = cmd[i]
        if c in " \t\r\f\v":
            flush()
            i += 1
        elif c == "\n":
            flush()
            end_segment()
            i += 1
            if pending:
                i = read_bodies(i)
        elif c == "\\":
            if powershell or i + 1 >= n:
                buf.append("\\")  # PowerShell has no backslash escape: it is a path separator
                have = True
                win = True
                i += 1
                continue
            nxt = cmd[i + 1]
            if nxt == "\n":
                i += 2
            elif nxt.isalnum() or nxt in "._-":
                buf.append("\\" + nxt)  # keep Windows-style separators for the path check
                have = True
                win = True
                i += 2
            elif nxt in "*?[ \t" and (win or (buf and buf[-1].endswith(":"))):
                # ``C:\Users\x\.ssh\*`` and ``%USERPROFILE%\.ssh\ D:\bk``: a Windows path, not an escape.
                buf.append("\\")
                have = True
                win = True
                i += 1
            else:
                buf.append(nxt)
                have = True
                quoted = True
                i += 2
        elif c == "'":
            end = cmd.find("'", i + 1)
            if end < 0:
                raise ValueError("unterminated single quote")
            buf.append(cmd[i + 1:end])
            have = True
            quoted = True
            i = end + 1
        elif c == '"':
            pos = i + 1
            chunk = []
            while True:
                if pos >= n:
                    raise ValueError("unterminated double quote")
                run = _DQ_PLAIN_RE.match(cmd, pos)
                if run:
                    chunk.append(run.group())
                    pos = run.end()
                    continue
                ch = cmd[pos]
                if powershell:
                    if ch == "`":  # PowerShell escape character (`" `$ `n)
                        if pos + 1 < n:
                            nxt = cmd[pos + 1]
                            chunk.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                        pos += 2
                        continue
                    if ch == "\\":
                        chunk.append(ch)
                        pos += 1
                        continue
                    if ch == '"' and cmd.startswith('"', pos + 1):  # "" is a literal quote
                        chunk.append('"')
                        pos += 2
                        continue
                elif ch == "\\" and pos + 1 < n and cmd[pos + 1] in '$`"\\\n':
                    if cmd[pos + 1] != "\n":
                        chunk.append(cmd[pos + 1])
                    pos += 2
                    continue
                if ch == '"':
                    break
                if ch == "$" and cmd.startswith("(", pos + 1):
                    end = _subst_end(cmd, pos + 2, depth)
                    if end >= n:
                        raise ValueError("unterminated command substitution")
                    subs.append(cmd[pos + 2:end])
                    chunk.append(cmd[pos:end + 1])
                    pos = end + 1
                    continue
                if ch == "`" and not powershell:
                    end = _backtick_end(cmd, pos + 1)
                    if end < n:
                        subs.append(cmd[pos + 1:end].replace("\\`", "`"))
                        chunk.append(cmd[pos:end + 1])
                        pos = end + 1
                        continue
                chunk.append(ch)
                pos += 1
            buf.append("".join(chunk))
            have = True
            quoted = True
            i = pos + 1
        elif c == "#" and not have:
            nl = cmd.find("\n", i)
            i = n if nl < 0 else nl
        elif c in "<>" or (c == "&" and cmd.startswith(">", i + 1)):
            if c == "&":
                flush()
                end = i + 2
                if cmd.startswith(">", end):
                    end += 1
                redir = cmd[i:end]
                i = end
                continue
            if have and not quoted and "".join(buf).isdigit():
                buf = []
                have = False
            else:
                flush()
            end = i + 1
            if c == ">":
                if cmd[end:end + 1] in (">", "&", "|"):
                    end += 1
            else:
                if cmd.startswith("<<", end):
                    end += 2
                elif cmd.startswith("<", end):
                    end += 1
                    if cmd.startswith("-", end):
                        end += 1
                elif cmd[end:end + 1] in ("&", ">"):
                    end += 1
            op = cmd[i:end]
            if op in ("<<", "<<-"):
                heredoc = _heredoc_op(cmd, i)
                if heredoc is not None:
                    pending.append((len(segs), *heredoc[:3]))
                    i = heredoc[3]
                    continue
            redir = op
            i = end
        elif c in ";|&":
            flush()
            end_segment()
            i += 1
            if c == "|" and not cmd.startswith("|", i):
                pipe_receivers.add(len(segs))
            if i < n and (cmd[i] == c or (c == "|" and cmd[i] == "&")):
                i += 1
        elif c == "$":
            if cmd.startswith("(", i + 1):
                # Unquoted ``$(...)`` is part of the current word, so the command around it keeps
                # its options and operands; its inner command is analysed separately.
                end = _subst_end(cmd, i + 2, depth)
                if end >= n:
                    raise ValueError("unterminated command substitution")
                subs.append(cmd[i + 2:end])
                buf.append(cmd[i:end + 1])
                have = True
                i = end + 1
            elif not powershell and cmd.startswith('"', i + 1):
                i += 1  # locale-translated string ``$"..."``: the ``"`` branch lexes it, the ``$`` is dropped
            elif not powershell and cmd.startswith("'", i + 1):
                end = _ansi_c_end(cmd, i + 2)  # ANSI-C quoting: $'...'
                if end >= n:
                    raise ValueError("unterminated ANSI-C quote")
                buf.append(_ansi_c_text(cmd[i + 2:end]))
                have = True
                quoted = True
                i = end + 1
            else:
                buf.append("$")
                have = True
                i += 1
        elif c == "`":
            if powershell:  # escape character, not a command substitution
                if i + 1 < n and cmd[i + 1] != "\n":
                    nxt = cmd[i + 1]
                    buf.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                    have = True
                    quoted = True
                i += 2
            else:
                end = _backtick_end(cmd, i + 1)
                if end >= n:
                    raise ValueError("unterminated backtick substitution")
                subs.append(cmd[i + 1:end].replace("\\`", "`"))
                buf.append(cmd[i:end + 1])
                have = True
                i = end + 1
        elif c == ",":  # only reached in PowerShell mode, where a comma separates list elements
            flush()
            i += 1
        elif c in "()":
            flush()
            end_segment()
            i += 1
        else:
            buf.append(c)
            have = True
            i += 1
    flush()
    end_segment()
    return segs, bodies, subs, pipe_receivers


def _strip_heredoc_bodies(cmd: str) -> str:
    """Drop heredoc body lines (used only by the loose fallback tokeniser)."""
    lines = cmd.split("\n")
    out = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        out.append(line)
        idx += 1
        for match in _HEREDOC_LINE_RE.finditer(line):
            strip = bool(match.group(1))
            delim = next((g for g in match.groups()[1:] if g is not None), "")
            if not delim:
                continue
            while idx < len(lines):
                cand = lines[idx]
                idx += 1
                if cand.endswith("\r"):
                    cand = cand[:-1]
                if (cand.lstrip("\t") if strip else cand) == delim:
                    break
    return "\n".join(out)


def _fallback_lex(cmd: str):
    """Loose whitespace tokenisation used when quoting is malformed (never raises)."""
    text = _strip_heredoc_bodies(cmd)
    for ch in ";&|()`\n":
        text = text.replace(ch, "\n")
    text = text.replace("<", " ").replace(">", " ").replace("'", " ").replace('"', " ")
    segs = []
    for line in text.split("\n"):
        words = [(w, False) for w in line.split() if w not in ("{", "}")]
        if words:
            segs.append(words)
    return segs, {}, [], set()


# ---------------------------------------------------------------------------
# Argument classification
# ---------------------------------------------------------------------------

def _classify_args(args, prose_short="", prose_long=(), value_short="", value_long=(),
                   pattern_first=False, pattern_opts=(), restrict_short="", restrict_long=()):
    """Distinguish options, operands, option values, search restrictions, and prose."""
    out = []
    pattern_pending = pattern_first
    after_ddash = False
    i = 0
    n = len(args)
    while i < n:
        tok = args[i]
        i += 1
        if after_ddash or tok == "-" or not tok.startswith("-") or len(tok) < 2:
            if pattern_pending:
                out.append((tok, "prose"))
                pattern_pending = False
            else:
                out.append((tok, "pos"))
            continue
        if tok == "--":
            out.append((tok, "opt"))
            after_ddash = True
            continue
        if tok.startswith("--"):
            name, eq, val = tok.partition("=")
            if name in prose_long or name in value_long:
                role = "prose" if name in prose_long else "restriction" if name in restrict_long else "value"
                if name in pattern_opts:
                    pattern_pending = False
                if eq:
                    out.append((tok if role == "prose" else val, role))
                    if role != "prose":
                        out.append((name, "opt"))
                else:
                    out.append((tok, "opt"))
                    if i < n:
                        out.append((args[i], role))
                        i += 1
            else:
                out.append((tok, "opt"))
            continue
        out.append((tok, "opt"))
        for idx, ch in enumerate(tok[1:], 1):
            if ch in prose_short or ch in value_short:
                role = "prose" if ch in prose_short else "restriction" if ch in restrict_short else "value"
                if "-" + ch in pattern_opts:
                    pattern_pending = False
                rest = tok[idx + 1:]
                if rest:
                    out.append((rest, role))  # ``-c"code"``, ``-mjson.tool``, ``-fFILE``
                elif i < n:
                    out.append((args[i], role))
                    i += 1
                break
    return out


def _scan_tokens(toks, mode: str = ""):
    for tok, role in toks:
        if role == "prose":
            continue
        if role == "opt":
            if tok.startswith("--") and "=" in tok:
                tok = tok.split("=", 1)[1]
            elif _POWERSHELL_PARAM.match(tok):
                tok = tok.split(":", 1)[1]  # PowerShell ``-Path:C:\x\.env``
            else:
                continue
        reason = _shell_token_reason(tok, mode, role)
        if reason:
            return reason
    return None


def _search_dir_reason(base: str, toks):
    """Block recursive searches whose directory operand is a credential directory."""
    recursive = base in _ALWAYS_RECURSIVE
    includes = []
    for tok, role in toks:
        if role == "opt":
            if tok.startswith("--"):
                name = tok.split("=", 1)[0]
                if name in ("--recursive", "--dereference-recursive") or tok == "--directories=recurse":
                    recursive = True
            else:
                for ch in tok[1:]:  # ``-rn``, ``-rC2``, ``-r5``, ``-re"pattern"``
                    if ch in "rR":
                        recursive = True
                        break
                    if ch in "efABCmdD" or not ch.isalpha():
                        break  # a value-taking option letter: the rest of the word is its value
        elif role == "value" and tok == "recurse":
            recursive = True
        elif role == "restriction" and not tok.startswith("!"):
            includes.append(tok)
    if not recursive or (includes and all(_restricted_to_safe_files(value) for value in includes)):
        return None
    for tok, role in toks:
        if role == "pos" and (reason := _cred_dir_reason(tok)):
            return reason
    return None


# ---------------------------------------------------------------------------
# Git analysis
# ---------------------------------------------------------------------------

_GIT_REASON = ("destructive git history rewrite (force-push, reset --hard, rebase, pull --rebase, amend, "
               "filter) is prohibited")
_TRUTHY_REBASE = {"true", "1", "yes", "on", "interactive", "merges", "preserve", "i", "m", "p"}
_FALSY_REBASE = {"false", "0", "no", "off"}


def _is_prefix_option(token: str, full: str, minimum: int) -> bool:
    name = token.split("=", 1)[0]
    return len(name) >= minimum and full.startswith(name)


def _config_forces_rebase(configs) -> bool:
    for item in configs:
        key, eq, value = item.partition("=")
        key = key.strip().casefold()
        if key == "pull.rebase" or (key.startswith("branch.") and key.endswith(".rebase")):
            if not eq or value.strip().casefold() in _TRUTHY_REBASE:
                return True
    return False


def _git_destructive(sub: str, toks, configs=()) -> bool:
    flags = [t for t, role in toks if role == "opt" and t != "--"]
    if sub in ("filter-branch", "filter-repo"):
        return True
    if sub == "push":
        for tok in flags:
            if tok.startswith("--"):
                name = tok.split("=", 1)[0]
                if (len(name) >= 6 and "--force".startswith(name)) or name.startswith("--force-"):
                    return True
                if _is_prefix_option(tok, "--mirror", 5):
                    return True
            elif tok.startswith("-") and len(tok) > 1:
                for ch in tok[1:]:
                    if ch == "o":
                        break  # ``-o VALUE``: the rest of the word is the push option
                    if ch == "f":
                        return True
                    if not ch.isalnum():
                        break
        return any(tok.startswith("+") and len(tok) > 1 for tok, role in toks if role == "pos")
    if sub == "reset":
        return any(t.startswith("--") and _is_prefix_option(t, "--hard", 4) for t in flags)
    if sub == "rebase":
        return not any(t in ("--abort", "--quit", "--help", "-h") for t in flags)
    if sub == "pull":
        rebase_off = False
        for tok in flags:
            if tok.startswith("--"):
                if _is_prefix_option(tok, "--rebase", 5):
                    value = tok.partition("=")[2].strip().casefold()
                    if value in _FALSY_REBASE:
                        rebase_off = True  # ``--rebase=false`` is ``--no-rebase``
                    else:
                        return True
                elif _is_prefix_option(tok, "--no-rebase", 6):
                    rebase_off = True
            elif tok.startswith("-") and len(tok) > 1:
                for ch in tok[1:]:
                    if ch in "XsSj":
                        break  # a value-taking option letter: the rest of the word is its value
                    if ch == "r":
                        return True
                    if not ch.isalnum():
                        break
        return _config_forces_rebase(configs) and not rebase_off
    if sub == "commit":
        return any(t.startswith("--") and _is_prefix_option(t, "--amend", 4) for t in flags)
    return False


def _check_git(args, ctx):
    values = []
    configs = []
    i = 0
    n = len(args)
    sub = None
    while i < n:
        arg = args[i]
        if arg == "--":
            return (_scan_tokens([(item, "pos") for item in configs], "config")
                    or _scan_tokens(values + [(value, "pos") for value in args[i + 1:]]))
        if not arg.startswith("-"):
            sub = arg
            i += 1
            break
        i += 1
        if arg in _GIT_GLOBAL_VALUE_OPTS and i < n:
            if arg == "-c":
                configs.append(args[i])
            else:
                values.append((args[i], "value"))
            i += 1
        elif arg.startswith("-c") and len(arg) > 2:
            configs.append(arg[2:])
        elif arg.startswith("-C") and len(arg) > 2:
            values.append((arg[2:], "value"))
        elif arg.startswith("--") and "=" in arg:
            values.append((arg, "opt"))
    # ``git -c include.path=.env ...`` makes git READ that file: configs are keys and values, not prose.
    reason = _scan_tokens([(item, "pos") for item in configs], "config")
    if reason:
        return reason
    if sub is None:
        return _scan_tokens(values)
    ctx["stdin_patch"] = sub == "apply"
    toks = _classify_args(args[i:], **_GIT_SPECS.get(sub, {}))
    if _git_destructive(sub, toks, configs):
        return _GIT_REASON
    return _scan_tokens(values + toks, "config" if sub == "config" else "")


# ---------------------------------------------------------------------------
# Segment / command analysis
# ---------------------------------------------------------------------------

def _cmd_base(word: str) -> str:
    base = word.replace("\\", "/").rsplit("/", 1)[-1].casefold()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def _is_assignment(word: str) -> bool:
    idx = word.find("=")
    if idx <= 0:
        return False
    name = word[:idx]
    return not name[0].isdigit() and name.replace("_", "").isalnum()


def _skip_wrapper(base: str, words, i: int, depth: int = 0):
    """Skip a wrapper's own options and ``VAR=value`` words.

    Returns ``(index of the wrapped command, reason or None)``. Option values are not skipped
    blindly: ``env -S`` carries a command line and the other values (``xargs -a FILE``,
    ``time -o FILE``, ``env -C DIR``, ``env VAR=value``) are paths, so they are checked too.
    """
    value_opts = _WRAPPERS[base]
    n = len(words)
    duration_pending = base == "timeout"
    while i < n:
        word = words[i]
        if word == "--":
            return i + 1, None
        if word.startswith("-") and len(word) > 1:
            i += 1
            opt = None
            value = None
            if word.startswith("--"):
                name, eq, attached = word.partition("=")
                if name in value_opts:
                    opt = name
                    if eq:
                        value = attached
                    elif i < n:
                        value = words[i]
                        i += 1
            else:
                for idx, ch in enumerate(word[1:], 1):  # ``-Eu root``, ``-rn 1``, ``-0n1``, ``-rI {}``
                    if "-" + ch in value_opts:
                        opt = "-" + ch
                        rest = word[idx + 1:]
                        if rest:
                            value = rest
                        elif i < n:
                            value = words[i]
                            i += 1
                        break
            if value:
                if base == "env" and opt in ("-S", "--split-string"):
                    if depth < _MAX_DEPTH:
                        reason = _analyze(value, depth + 1)
                        if reason:
                            return n, reason
                else:
                    reason = _shell_token_reason(value)
                    if reason:
                        return n, reason
            continue
        if _is_assignment(word):
            reason = _shell_token_reason(word.split("=", 1)[1])
            if reason:
                return n, reason
            i += 1
            continue
        if duration_pending:
            duration_pending = False
            i += 1
            continue
        break
    return i, None


def _check_shell_invocation(args, depth: int, ctx: dict):
    c_flag = False
    s_flag = False
    long_scripts = []  # ``--command SCRIPT`` / ``--command=SCRIPT`` (fish)
    consumed = set()
    i = 0
    n = len(args)
    while i < n:
        arg = args[i]
        if arg == "--":
            i += 1
            break
        if arg in _SHELL_VALUE_OPTS:
            i += 2
            continue
        if arg.startswith("--command="):
            long_scripts.append(arg.split("=", 1)[1])
            consumed.add(i)
            i += 1
            continue
        if arg == "--command" and i + 1 < n:
            long_scripts.append(args[i + 1])
            consumed.update((i, i + 1))
            i += 2
            continue
        if arg.startswith("--"):
            i += 1
            continue
        if len(arg) > 1 and arg[0] in "-+" and arg[1:].isalpha():
            if arg[0] == "-" and "c" in arg[1:]:
                c_flag = True
            if arg[0] == "-" and "s" in arg[1:]:
                s_flag = True
            i += 2 if any(ch in "oO" for ch in arg[1:]) else 1
            continue
        break
    script = None
    if i < n and c_flag:
        script = args[i]
    elif not c_flag and not long_scripts and (i >= n or args[i] == "-" or s_flag):
        ctx["stdin_shell"] = True  # ``bash``, ``bash -``, ``bash -s arg``: the script arrives on stdin
    if script is not None:
        long_scripts.append(script)
    if depth < _MAX_DEPTH:
        for text in long_scripts:
            reason = _analyze(text, depth + 1)
            if reason:
                return reason
    if script is not None:
        consumed.add(i)
    rest = [arg for k, arg in enumerate(args) if k not in consumed]
    return _scan_tokens(_classify_args(rest, prose_short="c"))


def _check_command_launcher(args, depth: int):
    """``su [user] -c 'cmd'`` and ``script -c 'cmd' file``: ``-c``/``--command`` carries a command line."""
    script_at = -1
    script = None
    for k, arg in enumerate(args):
        if arg == "--":
            break
        if arg.startswith("--command="):
            script, script_at = arg.split("=", 1)[1], k
            break
        if arg.startswith("--"):
            if arg == "--command" and k + 1 < len(args):
                script, script_at = args[k + 1], k + 1
                break
            continue
        if arg.startswith("-") and len(arg) > 1 and arg[1:].isalpha() and arg.endswith("c"):
            if k + 1 < len(args):  # ``-c``, ``-lc``
                script, script_at = args[k + 1], k + 1
            break
        if arg.startswith("-c") and len(arg) > 2:  # ``-c'cmd'`` glued by the shell quoting
            script, script_at = arg[2:], k
            break
    if script and depth < _MAX_DEPTH:
        reason = _analyze(script, depth + 1)
        if reason:
            return reason
    others = [arg for k, arg in enumerate(args) if k != script_at]
    return _scan_tokens(_classify_args(others))


_PS_VALUE_OPTS = ("executionpolicy", "windowstyle", "workingdirectory", "inputformat", "outputformat",
                  "configurationname", "custompipename", "settingsfile", "version", "configurationfile")
_PS_VALUE_SHORT = {"ep", "w", "wd", "if", "of", "in", "o", "v", "ex"}
_PS_OPTION_RE = re.compile(r"[-/]([A-Za-z?]+)(?::(.*))?\Z", re.DOTALL)


def _ps_option_kind(name: str) -> str:
    """Classify a PowerShell launcher option (abbreviations allowed) by its lower-cased name."""
    if "command".startswith(name):
        return "command"
    if "file".startswith(name):
        return "file"
    if name == "e" or (len(name) >= 2 and "encodedcommand".startswith(name)):
        return "encoded"
    if name in _PS_VALUE_SHORT or (len(name) >= 2 and any(opt.startswith(name) for opt in _PS_VALUE_OPTS)):
        return "value"
    return "flag"  # -NoProfile, -NonInteractive, -NoLogo, -NoExit, -Sta, -Mta, -Login, ...


def _check_windows_shell(base: str, args, depth: int, ctx: dict):
    """``powershell|pwsh [options] <script>``, ``-Command``, ``-File`` and ``cmd /c <script>``.

    The script is analysed, never re-scanned as plain words (until analysed it is prose-like text);
    only the launcher's other arguments are path-checked.
    """
    if base == "cmd":
        script = None
        before = args
        for idx, arg in enumerate(args):
            # ``/c cmd`` or ``/c"cmd"`` (the shell glues the quoted script onto the switch). Git Bash
            # rewrites a lone ``/c`` into a path, so its spelling is ``//c`` (any number of slashes).
            stripped = arg.lstrip("/") if arg.startswith("/") else ""
            if stripped and stripped[0].casefold() in "ckr":
                attached = stripped[1:]
                script = " ".join(([attached] if attached else []) + list(args[idx + 1:]))
                before = args[:idx]
                break
        if script and depth < _MAX_DEPTH:
            reason = _analyze(script, depth + 1)
            if reason:
                return reason
        return _scan_tokens(_classify_args(before))
    script = None
    scan = []
    i = 0
    n = len(args)
    while i < n:
        match = _PS_OPTION_RE.match(args[i])
        if not match:
            script = " ".join(args[i:])  # a bare positional word is the default -Command
            break
        kind = _ps_option_kind(match.group(1).casefold())
        attached = match.group(2)
        i += 1
        if kind == "command":
            script = " ".join(([attached] if attached else []) + list(args[i:]))
            break
        if kind == "file":
            if attached is not None:
                scan.append(attached)
            elif i < n:
                scan.append(args[i])
                i += 1
            scan.extend(args[i:])
            break
        if kind == "encoded":
            break  # documented residual: the payload is base64
        if kind == "value":
            if attached:
                scan.append(attached)
            elif attached is None and i < n:
                scan.append(args[i])
                i += 1
    if script is not None:
        script = script.strip()
        if script == "-":
            ctx["stdin_shell"] = True
            ctx["stdin_powershell"] = True
        elif script and depth < _MAX_DEPTH:
            reason = _analyze(script, depth + 1, True)
            if reason:
                return reason
    return _scan_tokens([(item, "pos") for item in scan])


def _decode_escapes(text: str) -> str:
    return re.sub(r"\\([nrt])", lambda m: {"n": "\n", "r": "\r", "t": "\t"}[m.group(1)], text)


def _printf_text(args, depth: int = 0) -> str:
    """Best-effort text ``printf`` would print: escapes decoded and ``%s`` filled (format reused).

    The result never exceeds ``_MAX_COMMAND_CHARS``: real ``printf`` reuses the format once per group
    of arguments, so a long format and many arguments would otherwise build a text far larger than
    the command itself. Expansion stops as soon as the cap is reached (linear time, bounded memory).
    """
    args = list(args)
    if args and args[0] == "--":
        args.pop(0)
    if not args:
        return ""
    text = _decode_escapes(args[0])
    rest = args[1:]
    pieces = re.split(r"%[sb]", text)
    slots = len(pieces) - 1
    if slots == 0:
        return " ".join([text] + rest)[:_MAX_COMMAND_CHARS]
    out = []
    total = 0
    pos = 0
    while total < _MAX_COMMAND_CHARS:
        _tick(depth)
        values = rest[pos:pos + slots]
        values += [""] * (slots - len(values))
        parts = [pieces[0]]
        for value, tail in zip(values, pieces[1:]):
            parts.append(value)
            parts.append(tail)
        line = "".join(parts)
        out.append(line[:_MAX_COMMAND_CHARS - total])
        total += len(out[-1])
        pos += slots
        if pos >= len(rest):
            break
    return "".join(out)


_FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
_PS_LISTING_COMMANDS = {"get-childitem", "gci", "dir"}


def _write_output_text(args) -> str:
    """Text ``Write-Output``/``Write-Host`` emits: its own switches and colour values are skipped."""
    texts = []
    i = 0
    n = len(args)
    while i < n:
        arg = args[i]
        i += 1
        name = arg[1:].partition(":")[0].casefold() if len(arg) > 1 and arg[0] == "-" else ""
        if name and name.isalpha():
            if len(name) >= 3 and "nonewline".startswith(name):
                continue
            if "foregroundcolor".startswith(name) or "backgroundcolor".startswith(name) or (
                    len(name) >= 2 and "separator".startswith(name)):
                if ":" not in arg:
                    i += 1  # the colour or separator value
                continue
            if "inputobject".startswith(name) and len(name) >= 2 or name == "object":
                if ":" in arg:
                    texts.append(arg.partition(":")[2])
                elif i < n:
                    texts.append(args[i])
                    i += 1
                continue
        texts.append(arg)
    return " ".join(texts)[:_MAX_COMMAND_CHARS]


def _mark_exclusion_operands(base: str, toks):
    """Mark the operands of Windows copy tools' exclusion options as prose (like ``tar --exclude``).

    ``robocopy SRC DST /XD dir.. /XF file..`` (the words after the switch up to the next ``/switch``)
    and PowerShell ``Copy-Item|Move-Item -Exclude VALUE`` name what to LEAVE OUT, not what is read.
    """
    if base == "robocopy":
        out = []
        excluding = False
        for tok, role in toks:
            if role == "pos" and tok.casefold() in ("/xd", "/xf"):
                excluding = True
                out.append((tok, "opt"))
            elif role == "pos" and excluding and not tok.startswith("/"):
                out.append((tok, "prose"))
            else:
                if role == "pos" and tok.startswith("/"):
                    excluding = False
                out.append((tok, role))
        return out
    if base in ("copy-item", "move-item"):
        out = []
        pending = False
        for tok, role in toks:
            if pending and role == "pos":
                pending = False
                out.append((tok, "prose"))
                continue
            pending = False
            if role == "opt" and len(tok) >= 3 and tok[0] == "-" and tok[1:].partition(":")[0].isalpha():
                name, sep, value = tok[1:].partition(":")
                if len(name) >= 2 and "exclude".startswith(name.casefold()):
                    if sep and value:
                        out.append((tok.partition(":")[0], "opt"))
                        out.append((value, "prose"))
                        continue
                    pending = not sep
            out.append((tok, role))
        return out
    return toks


def _find_roots(args) -> list:
    """The search roots of ``find``: the operands in front of its first predicate or operator."""
    i = 0
    n = len(args)
    while i < n:
        arg = args[i]
        if arg in ("-H", "-L", "-P") or re.fullmatch(r"-O\d?", arg):
            i += 1
        elif arg == "-D":
            i += 2
        else:
            break
    roots = []
    while i < n and not args[i].startswith("-") and args[i] not in ("!", "(", ")", ","):
        roots.append(args[i])
        i += 1
    return roots


def _find_roots_reason(args):
    """``find <credential dir>`` that runs ``-exec`` or pipes its output dumps the directory.

    Only the search roots count: ``-path ./.claude -prune``, ``-name .claude`` and ``-not -path ...``
    name what to skip or match. ``-name '*.md'``-style restrictions to non-secret files are honoured
    unless the expression negates or alternates (``!``, ``-not``, ``-o``).
    """
    patterns = [args[k + 1] for k, arg in enumerate(args[:-1]) if arg in ("-name", "-iname")]
    negated = any(arg in ("!", "-not", "-o", "-or") for arg in args)
    if patterns and not negated and all(_restricted_to_safe_files(pattern) for pattern in patterns):
        return None
    for root in _find_roots(args):
        if reason := _cred_dir_reason(root):
            return reason
    return None


def _ps_listing_reason(args):
    """``Get-ChildItem <credential dir> -Recurse | ...`` feeds every file of the directory downstream."""
    recurse = False
    roots = []
    restrictions = []
    i = 0
    n = len(args)
    while i < n:
        arg = args[i]
        i += 1
        if len(arg) < 2 or arg[0] != "-" or not arg[1].isalpha():
            roots.append(arg)
            continue
        name, sep, attached = arg[1:].partition(":")
        low = name.casefold()
        if "recurse".startswith(low):
            recurse = True
            continue
        kind = ""
        if "path".startswith(low) or "literalpath".startswith(low):
            kind = "path"
        elif len(low) >= 2 and ("filter".startswith(low) or "include".startswith(low)):
            kind = "restrict"
        elif len(low) >= 2 and any(full.startswith(low) for full in ("exclude", "depth", "attributes")):
            kind = "ignore"
        if not kind:
            continue  # a switch such as -Force or -File
        value = attached if sep else args[i] if i < n else ""
        if not sep:
            i += 1
        if kind == "path":
            roots.append(value)
        elif kind == "restrict":
            restrictions.append(value)
    if not recurse or (restrictions and all(_restricted_to_safe_files(value) for value in restrictions)):
        return None
    for root in roots:
        if reason := _cred_dir_reason(root):
            return reason
    return None


def _check_segment(words, depth: int, ctx: dict, powershell: bool = False, piped_out: bool = False):
    for text, is_redirect in words:
        if is_redirect:
            reason = _shell_token_reason(text)
            if reason:
                return reason
    plain = [text for text, is_redirect in words if not is_redirect]
    n = len(plain)
    if powershell and piped_out and n == 1 and any(ch.isspace() for ch in plain[0]):
        # ``'git push --force' | iex``: a lone string literal (only quoting lets a word hold blanks)
        # is the text a piped ``iex`` or ``pwsh -Command -`` will run.
        reason = _shell_token_reason(plain[0])
        if reason:
            return reason
        ctx["stdout_text"] = plain[0]
        return None
    i = 0
    while i < n:
        word = plain[i]
        if _is_assignment(word):
            reason = _shell_token_reason(word.split("=", 1)[1])
            if reason:
                return reason
            i += 1
            continue
        if word in _KEYWORDS:
            i += 1
            continue
        base = _cmd_base(word)
        if base in _WRAPPERS:
            i, reason = _skip_wrapper(base, plain, i + 1, depth)
            if reason:
                return reason
            continue
        break
    if i >= n:
        return None
    base = _cmd_base(plain[i])
    args = plain[i + 1:]
    if base in _SHELLS:
        return _check_shell_invocation(args, depth, ctx)
    if base in _WINDOWS_SHELLS:
        return _check_windows_shell(base, args, depth, ctx)
    if base in _COMMAND_LAUNCHERS:
        return _check_command_launcher(args, depth)
    if base in ("eval", "iex", "invoke-expression"):
        if args:
            if depth < _MAX_DEPTH:
                reason = _analyze(" ".join(args), depth + 1, base != "eval")
                if reason:
                    return reason
        elif base != "eval":
            ctx["stdin_shell"] = True  # ``... | iex``: the piped text is PowerShell code
            ctx["stdin_powershell"] = True
        return None
    # The command word itself can be a path: ``.env`` left alone by ``Get-Content ('.env')`` or
    # ``[IO.File]::ReadAllText('.env')`` once the parentheses split the segment.
    reason = _shell_token_reason(plain[i])
    if reason:
        return reason
    if base == "git":
        return _check_git(args, ctx)
    if base in _PATCH_TOOLS:
        ctx["stdin_patch"] = True
        for arg in args:
            if reason := _patch_reason(arg):
                return reason
    if base == "echo":
        start = 0
        decode = False
        while start < len(args) and re.fullmatch(r"-[neE]+", args[start]):
            for ch in args[start][1:]:
                if ch == "e":
                    decode = True
                elif ch == "E":
                    decode = False
            start += 1
        text = " ".join(args[start:])
        ctx["stdout_text"] = _decode_escapes(text) if decode else text
        return None
    if base in ("write-output", "write-host"):
        ctx["stdout_text"] = _write_output_text(args)  # ``Write-Output '...' | iex`` runs the text
        return _scan_tokens(_classify_args(args))
    if base == "printf":
        ctx["stdout_text"] = _printf_text(args, depth)
        return None
    if base == "cat" and (not args or args == ["-"]):
        ctx["stdin_passthrough"] = True
    spec = _COMMAND_SPECS.get(base)
    is_python = base == "py" or base.startswith("python")
    if spec is None and is_python:
        spec = _PYTHON_SPEC
    toks = _classify_args(args, **(spec or {}))
    toks = _mark_exclusion_operands(base, toks)
    mode = "filter" if (base in _FILTER_TOOLS or is_python) else ""
    reason = _scan_tokens(toks, mode) or _copy_dir_reason(base, toks)
    if reason:
        return reason
    if base == "find" and (piped_out or any(arg in _FIND_EXEC for arg in args)):
        # ``find ~/.ssh -exec cat {} \;`` and ``find ~/.ssh | xargs cat`` dump a credential directory.
        return _find_roots_reason(args)
    if powershell and piped_out and base in _PS_LISTING_COMMANDS:
        return _ps_listing_reason(args)  # ``Get-ChildItem ~\.ssh -Recurse | Get-Content``
    if base in _INTERPRETERS or is_python:
        for tok, role in toks:
            if role == "prose":
                reason = _literal_reason(tok)
                if reason:
                    return reason
        # No -c/-e code and no script file: the code (if any) arrives on stdin.
        operands = [tok for tok, role in toks if role == "pos"]
        if not any(role == "prose" for _, role in toks) and (not operands or operands[0] == "-"):
            ctx["stdin_code"] = True
    if base in _SEARCH_TOOLS:
        return _search_dir_reason(base, toks)
    return None


def _analyze_inner(cmd: str, depth: int, powershell: bool = False):
    try:
        segs, bodies, subs, pipe_receivers = _lex(cmd, depth, powershell)
    except ValueError:
        segs, bodies, subs, pipe_receivers = _fallback_lex(cmd)
    shell_inputs = []
    stdout = []
    for index, seg in enumerate(segs):
        _tick(depth)
        ctx = {}
        reason = _check_segment(seg, depth, ctx, powershell, index + 1 in pipe_receivers)
        if reason:
            return reason
        stdin = bodies.get(index, []) + [text for text, op in seg if op == "<<<"]
        if not stdin and index in pipe_receivers:
            stdin = stdout
        if ctx.get("stdin_patch"):
            for body in stdin:
                if reason := _patch_reason(body):
                    return reason
        if ctx.get("stdin_code"):
            for body in stdin:
                if reason := _literal_reason(body):
                    return reason
        if ctx.get("stdin_shell"):
            shell_inputs.extend((text, bool(ctx.get("stdin_powershell"))) for text in stdin)
        stdout_text = ctx.get("stdout_text")
        stdout = stdin if ctx.get("stdin_passthrough") else [stdout_text] if stdout_text else []
    if depth < _MAX_DEPTH:
        for sub in subs:
            reason = _analyze(sub, depth + 1, powershell)
            if reason:
                return reason
        for body, body_powershell in shell_inputs:
            reason = _analyze(body, depth + 1, body_powershell)
            if reason:
                return reason
    return None


def _analyze(cmd: str, depth: int = 0, powershell: bool = False):
    if depth == 0:
        return _analyze_inner(cmd, 0, powershell)
    try:
        _tick(depth)
        return _analyze_inner(cmd, depth, powershell)
    except _BudgetExceeded:
        return None  # out of time: fail open for the unanalysed remainder


def check_shell_command(command: str | list, powershell: bool = False) -> str | None:
    """Return a reason string if a shell command rewrites git history or touches secrets.

    ``powershell=True`` lexes the text as PowerShell (the backslash is a path separator and the
    backtick escapes) instead of as a POSIX shell.
    """
    global _DEADLINE
    if isinstance(command, list):
        if not all(isinstance(part, str) for part in command):
            return None
        import shlex

        command = shlex.join(command)
    if not command or not isinstance(command, str):
        return None
    if len(command) > _MAX_COMMAND_CHARS:
        command = command[:_MAX_COMMAND_CHARS]
    command = command.replace("\r\n", "\n")
    _DEADLINE = time.monotonic() + _BUDGET_SECONDS
    try:
        return _analyze(command, 0, powershell)
    finally:
        _DEADLINE = 0.0


# ---------------------------------------------------------------------------
# Hook entry points
# ---------------------------------------------------------------------------

_FILE_TOOLS = {"Read", "Write", "Edit", "MultiEdit", "apply_patch", "NotebookEdit"}
_SHELL_TOOLS = {"Bash", "bash", "shell", "run_command", "Terminal"}


def _grep_tool_reason(tool_input: dict):
    """Grep tool aimed at exactly a credential directory, not restricted to non-secret files."""
    path = tool_input.get("path")
    if not isinstance(path, str):
        return None
    reason = _cred_dir_reason(path)
    if not reason:
        return None
    glob = tool_input.get("glob")
    if isinstance(glob, str) and glob.strip() and _restricted_to_safe_files(glob):
        return None
    file_type = tool_input.get("type")
    if isinstance(file_type, str) and file_type.casefold() in _SAFE_SEARCH_TYPES:
        return None
    return reason


def evaluate_event(event: dict) -> str | None:
    """Evaluate one PreToolUse event dict; return denial reason or None."""
    if not isinstance(event, dict):
        return None
    tool_name = str(event.get("tool_name") or event.get("name") or "")
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return None

    if tool_name == "Grep":
        keys = ("path", "glob")
    elif tool_name == "Glob":
        keys = ("path", "pattern")
    elif tool_name in _FILE_TOOLS or not tool_name:
        keys = ("file_path", "path", "notebook_path", "glob")
    else:
        keys = ()
    for key in keys:
        val = tool_input.get(key)
        if isinstance(val, str):
            if tool_name == "Grep" and key == "glob" and val.strip().startswith("!"):
                continue  # a negated glob EXCLUDES files (``!*.pem``); _grep_tool_reason judges it
            if reason := is_sensitive_path(val):
                return reason
    if tool_name == "Glob":
        base_dir, pattern = tool_input.get("path"), tool_input.get("pattern")
        if isinstance(base_dir, str) and isinstance(pattern, str) and base_dir.strip() and pattern.strip():
            joined = base_dir.rstrip("/\\") + "/" + pattern.lstrip("/\\")
            if reason := is_sensitive_path(joined):
                return reason
    if tool_name == "Grep":
        if reason := _grep_tool_reason(tool_input):
            return reason

    if tool_name.casefold() in _PATCH_TOOLS:
        for key in ("input", "patch", "diff", "command", "cmd"):
            value = tool_input.get(key)
            parts = value if isinstance(value, list) else [value]
            for part in parts:
                if isinstance(part, str) and (reason := _patch_reason(part)):
                    return reason

    if tool_name in _SHELL_TOOLS or "command" in tool_input or "cmd" in tool_input:
        cmd = tool_input.get("command") or tool_input.get("cmd")
        if isinstance(cmd, (str, list)):
            if reason := check_shell_command(cmd, powershell=tool_name.casefold() in ("powershell", "pwsh")):
                return reason
    return None


def main() -> int:
    try:
        _configure_streams()
        raw = sys.stdin.buffer.read().decode("utf-8-sig")  # tolerate a Windows BOM
        if not raw.strip():
            return 0
        event = json.loads(raw)
        if reason := evaluate_event(event):
            print(f"pre-tool guard blocked: {reason}", file=sys.stderr)
            return 2
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
