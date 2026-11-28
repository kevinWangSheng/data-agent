"""Keep the file tools (Read, Glob, Grep, Write, Edit) inside the task workspace.

The SDK's allow list says which tools may run, not where they may look, so a `PreToolUse` hook
checks every path argument: resolved against the workspace, with symlinks followed, it must stay
inside the workspace, or the call is denied. Credential files inside the workspace (`.env*`, keys)
are off limits too: no tool may read or change them, and Grep may not search a directory holding
one unless its `glob` or `type` filter skips every one of them (dbt packages ship sample dotenv
files, which would otherwise close the whole project to Grep). ADR-0010 keeps the guard to these
two rules. Glob still lists them, as it shows
names, not contents.

A few files outside the workspace may be named `readable` (the run's task file, ticket 32): Read
may open exactly those paths and nothing beside them; Write, Edit, Glob and Grep get no exception.
Read and Grep may also open the files Claude Code saves an over-long tool output in, under
`~/.claude/projects/<project>/tool-results/`: they hold our own tools' output.

A few directories outside the workspace may be named `read_dirs` (the data sources' docs, ticket
148): Read, Glob and Grep may reach inside them under the same credential rules as in the
workspace; Write and Edit get no exception.
"""

import fnmatch
import json
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import cast

from claude_agent_sdk import HookCallback, HookContext, HookInput, HookJSONOutput

from data_agent.dbt_execute import PROFILES_FILE
from data_agent.verifier_v2 import yaml_lite

FILE_TOOLS = ("Read", "Glob", "Grep", "Write", "Edit")
GLOB_CHARS = frozenset("*?[{")
# File names that usually hold secrets: dotenv and direnv files, login and password files, keys.
CREDENTIAL_NAMES = (
    ".env*",
    ".netrc",
    ".pgpass",
    ".git-credentials",
    "*.pem",
    "*.key",
    "id_rsa*",
    "id_ecdsa*",
    "id_ed25519*",
)
# A dbt profile is a credential file when it writes a secret in (`holds_literal_secret`). A key is
# secret-named when it is one of `PROFILE_SECRET_NAMES` or its name (lower case) holds one of
# `PROFILE_SECRET_PARTS`, so `db_password`, `s3_secret_access_key` (dbt-duckdb's settings) and
# `aws_session_token` count; unless it ends in `PROFILE_REFERENCE_SUFFIXES`, a path or address
# to the secret (`private_key_path`, `token_uri`).
PROFILE_SECRET_NAMES = frozenset({"pass", "keyfile_json"})
PROFILE_SECRET_PARTS = (
    "password",
    "passphrase",
    "secret",
    "token",
    "private_key",
    "api_key",
    "credential",
)
PROFILE_REFERENCE_SUFFIXES = ("_path", "_file", "_uri", "_url")
# `env_var('NAME')` with no default (filters may follow): the value comes from the environment.
ENV_VAR_ONLY = re.compile(r"""^\{\{\s*env_var\(\s*(['"])[^'"]*\1\s*\)(?:\s*\|\s*\w+)*\s*\}\}$""")
# The file-name patterns ripgrep's `--type` stands for (`rg --type-list`, ripgrep 14), for the
# types a dbt project is searched with; any other type is not trusted to skip a credential file.
GREP_TYPES = {
    "sql": ("*.psql", "*.sql"),
    "yaml": ("*.yaml", "*.yml"),
    "py": ("*.py", "*.pyi"),
    "md": ("*.markdown", "*.md", "*.mdown", "*.mdwn", "*.mdx", "*.mkd", "*.mkdn"),
    "json": ("*.json", "*.sarif", "composer.lock"),
    "csv": ("*.csv",),
    "txt": ("*.txt",),
}
# A `{...}` group of a Grep glob, without nesting (ripgrep refuses nested groups).
BRACE_GROUP = re.compile(r"\{([^{}]*)\}")
# Where Claude Code saves a tool output too long to return inline, relative to the home directory.
TOOL_RESULTS = (".claude", "projects", None, "tool-results")


def inside(path: Path, workspace: Path) -> bool:
    return path == workspace or workspace in path.parents


def resolve(base: Path, raw: str) -> Path:
    path = Path(raw).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def _glob_stays_inside(base: Path, pattern: str, workspace: Path) -> bool:
    """A glob stays inside when its fixed leading part does and nothing after it climbs out."""
    parts = Path(pattern).parts
    fixed = next((i for i, part in enumerate(parts) if GLOB_CHARS & set(part)), len(parts))
    if ".." in parts[fixed:]:
        return False
    return inside(resolve(base, str(Path(*parts[:fixed]))), workspace)


def is_credential(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in CREDENTIAL_NAMES)


def _names_credential(base: Path, raw: str) -> bool:
    """`raw` names a credential file, either as given or once symlinks are followed."""
    return is_credential(Path(raw).name) or is_credential(resolve(base, raw).name)


def _files_below(directory: Path) -> list[Path]:
    """Every file below `directory`, relative to it; symlinked directories are not followed."""
    found: list[Path] = []
    for root, _, files in os.walk(directory):
        relative = Path(root).relative_to(directory)
        found.extend(relative / name for name in sorted(files))
    return found


def _is_credential_path(path: Path) -> bool:
    """`path` names a credential file, or lies in a credential-named directory."""
    return any(is_credential(part) for part in path.parts)


def credential_files(workspace: Path) -> list[Path]:
    """The credential files in `workspace`, relative to it: the names this guard keeps the file
    tools from (`is_credential`), anything in a credential-named directory (listed as the
    directory), a link to one, and a dbt profile with a secret written in (`holds_literal_secret`,
    a rule of the docker mount only). The guard stops only the file tools; the docker sandbox
    mounts the whole workspace, so a docker run refuses a workspace holding any (ADR-0010: the
    sandbox holds no credentials)."""
    found: list[Path] = []
    for root, directories, files in os.walk(workspace):
        here = Path(root)
        found += [
            here / name for name in directories if named_or_linked(here / name, is_credential)
        ]
        # Not into a credential directory (listed already), nor through a link (os.walk's own rule).
        directories[:] = [name for name in directories if not is_credential(name)]
        for name in sorted(files):
            entry = here / name
            if named_or_linked(entry, is_credential) or (
                named_or_linked(entry, is_profile_name) and holds_literal_secret(entry)
            ):
                found.append(entry)
    # Sorted: os.walk follows the file system's listing order, which differs between systems.
    return sorted(entry.relative_to(workspace) for entry in found)


def is_duckdb_name(name: str) -> bool:
    """Names commonly used for DuckDB databases and their write-ahead logs."""
    return name.lower().endswith((".duckdb", ".duckdb.wal"))


def is_profile_name(name: str) -> bool:
    return name == PROFILES_FILE


def named_or_linked(entry: Path, named: Callable[[str], bool]) -> bool:
    """`entry`'s name passes `named`, or it is a link whose target's does (under any name of its
    own). `os.path.realpath`, unlike `Path.resolve`, does not raise on a link loop."""
    return named(entry.name) or (entry.is_symlink() and named(Path(os.path.realpath(entry)).name))


def holds_literal_secret(profile: Path) -> bool:
    """A dbt profile with a secret written into it: a secret-named key (`_secret_named`, at any
    depth, also inside a list) whose value is not empty and not only `env_var('NAME')` (a
    default given to env_var is written in); a mapping under such a key is checked key by key,
    a list under it by its items. The file is parsed (as JSON, else as the YAML subset
    `yaml_lite` reads), so quoting and flow style hide no key. A stub profile, or one that reads
    its secrets from the environment, holds none. A profile that cannot be read or parsed (also:
    nested past the recursion limit) counts as holding one; so does one using anchors or tags,
    which `yaml_lite` does not read."""
    try:
        text = profile.read_text(errors="replace")
    except OSError:
        return True
    try:
        try:
            document = json.loads(text)
        except ValueError:
            document = yaml_lite.load(text)
        return _holds_secret(document)
    except (yaml_lite.YamlLiteError, RecursionError):
        return True


def _holds_secret(node: object) -> bool:
    """A secret-named key with a value written in, anywhere in a parsed profile."""
    if isinstance(node, list):
        return any(_holds_secret(item) for item in cast("list[object]", node))
    if not isinstance(node, dict):
        return False
    for key, value in cast("dict[object, object]", node).items():
        if isinstance(value, dict):
            if _holds_secret(value):
                return True
        elif isinstance(value, list):
            items = cast("list[object]", value)
            if _holds_secret(items) or (
                _secret_named(str(key))
                and any(_written_in(item) for item in items if not isinstance(item, dict | list))
            ):
                return True
        elif _secret_named(str(key)) and _written_in(value):
            return True
    return False


def _secret_named(key: str) -> bool:
    """`key` names a secret (`PROFILE_SECRET_NAMES`, `PROFILE_SECRET_PARTS`; not a path or
    address to one, `PROFILE_REFERENCE_SUFFIXES`). A key holding a backslash is taken as one:
    `yaml_lite` leaves a double-quoted key's escapes as written, and `"pass\\u0077ord"` is
    `password` to dbt."""
    name = key.lower()
    if "\\" in name or name in PROFILE_SECRET_NAMES:
        return True
    return not name.endswith(PROFILE_REFERENCE_SUFFIXES) and any(
        part in name for part in PROFILE_SECRET_PARTS
    )


def _written_in(value: object) -> bool:
    """A scalar value that is in the file: not empty, not only `env_var('NAME')`; a switch
    (`use_token: false`) is none."""
    if value is None or isinstance(value, bool):
        return False
    if not isinstance(value, str):
        return True
    return bool(value.strip()) and not ENV_VAR_ONLY.match(value.strip())


def _expand_braces(pattern: str) -> list[str]:
    """`*.{sql,yml}` as the globs it stands for (one level, as Grep's `glob` is written)."""
    start, end = pattern.find("{"), pattern.find("}")
    if start < 0 or end < start:
        return [pattern]
    head, tail = pattern[:start], pattern[end + 1 :]
    return [
        expanded
        for option in pattern[start + 1 : end].split(",")
        for expanded in _expand_braces(f"{head}{option}{tail}")
    ]


def _grep_globs(glob: str) -> list[str]:
    """The `--glob` arguments Grep (Claude Code 2.1) makes of its `glob` parameter: split on
    whitespace, and each piece without braces on commas."""
    pieces: list[str] = []
    for word in glob.split():
        if "{" in word and "}" in word:
            pieces.append(word)
        else:
            pieces.extend(piece for piece in word.split(",") if piece)
    return pieces


def _name_matches(name: str, pattern: str) -> bool | None:
    """Whether one path segment `name` matches the glob segment `pattern` (case-sensitive), or
    None where ripgrep reads the glob otherwise than fnmatch: `[^...]` (negation in ripgrep, a
    class holding `^` in fnmatch), a backslash (an escape in ripgrep, literal in fnmatch) and a
    `{` or `}` left over (ripgrep expands a group, fnmatch reads it literally)."""
    if any(syntax in pattern for syntax in ("\\", "[^", "{", "}")):
        return None
    return fnmatch.fnmatchcase(name, pattern)


def _glob_matches(pattern: str, path: Path) -> bool | None:
    """Whether a ripgrep `--glob` (case-sensitive) matches `path`. A file-name pattern (no slash,
    or `**/` and a name) is matched against the name. A path pattern is only ruled out, when its
    last segment cannot match the name: ripgrep's `*` stops at a slash and where it anchors the
    rest depends on how the search path was given, so otherwise the answer is None. It is None
    too when the name segment uses syntax fnmatch reads otherwise (`_name_matches`), and when a
    `{...}` group holds a slash (ripgrep lets an alternative span directories) or an empty
    alternative (which ripgrep drops)."""
    if any("/" in group or "" in group.split(",") for group in BRACE_GROUP.findall(pattern)):
        return None
    _, _, last = pattern.removeprefix("**/").rpartition("/")
    if last == "**":
        return None
    names = [_name_matches(path.name, p) for p in _expand_braces(last)]
    if None in names:
        return None
    matched = any(names)
    if "/" in pattern.removeprefix("**/") and matched:
        return None
    return matched


def _below_directory(pattern: str, path: Path) -> bool:
    """`pattern` is `**/<dir>/**` (`<dir>` one or more segments, no `**`) and `path` (relative to
    the search path) lies below such a directory. The leading `**/` lets the glob match wherever
    ripgrep starts, and ripgrep never enters a directory an excluding glob matches. Only the
    directories below the search path are compared: how Grep hands ripgrep the search path itself
    (as given, absolute, with symlinks followed) is not known here."""
    middle = pattern.removeprefix("**/").removesuffix("/**")
    segments = middle.split("/")
    if not (pattern.startswith("**/") and pattern.endswith("/**")) or "**" in segments:
        return False
    parents, width = path.parts[:-1], len(segments)
    return any(
        all(
            _name_matches(part, segment) is True
            for part, segment in zip(window, segments, strict=True)
        )
        for window in (parents[i : i + width] for i in range(len(parents) - width + 1))
    )


def _filter_skips(path: Path, glob: str | None, file_type: str | None) -> bool:
    """Grep's `glob` or `type` filter leaves `path` out of the search, as ripgrep decides it: the
    last glob that matches decides; when none does and an including glob exists, the file is out;
    a file an including glob keeps is searched whatever `type` says; `type` decides the rest.
    A path glob is read the safe way: an including one keeps the file, an excluding one is
    ignored unless it is `!**/<dir>/**` and the file lies below such a directory."""
    decision = None
    globs = _grep_globs(glob) if glob else []
    for pattern in globs:
        excluding = pattern.startswith("!")
        if excluding and _below_directory(pattern.removeprefix("!"), path):
            decision = "skip"
            continue
        matched = _glob_matches(pattern.removeprefix("!"), path)
        if matched is None:
            matched = not excluding
        if matched:
            decision = "skip" if excluding else "keep"
    if decision is None and any(not pattern.startswith("!") for pattern in globs):
        decision = "skip"
    if decision is not None:
        return decision == "skip"
    patterns = GREP_TYPES.get(file_type or "")
    return patterns is not None and not any(_glob_matches(p, path) for p in patterns)


def _is_saved_tool_result(path: Path) -> bool:
    """`path` (already resolved) is a file Claude Code saved a tool output in, or that folder."""
    try:
        parts = path.relative_to(Path.home().resolve()).parts
    except ValueError:
        return False
    return len(parts) >= len(TOOL_RESULTS) and all(
        expected in (None, part) for expected, part in zip(TOOL_RESULTS, parts, strict=False)
    )


def _saved_results_root(path: Path) -> Path:
    """The `tool-results` folder holding `path` (already a saved tool result or that folder)."""
    home = Path.home().resolve()
    return home.joinpath(*path.relative_to(home).parts[: len(TOOL_RESULTS)])


def read_root(path: Path, read_dirs: Sequence[Path]) -> Path | None:
    """The `read_dirs` directory (already resolved) holding `path`, None when none does."""
    return next((directory for directory in read_dirs if inside(path, directory)), None)


def outside_paths(
    tool: str,
    tool_input: dict[str, object],
    workspace: Path,
    readable: Sequence[Path] = (),
    read_dirs: Sequence[Path] = (),
) -> list[str]:
    """The path arguments of one tool call that reach outside `workspace` (already resolved) or
    that reach a credential file. Read may also open a `readable` file (already resolved); Read
    and Grep a saved tool result; Read, Glob and Grep what is inside a `read_dirs` directory
    (already resolved), the credential files in it excepted, as in the workspace."""
    bad: list[str] = []
    match tool:
        case "Read":
            raw = str(tool_input.get("file_path", ""))
            path = resolve(workspace, raw)
            root = workspace if inside(path, workspace) else read_root(path, read_dirs)
            if not raw or (
                path not in readable
                and not _is_saved_tool_result(path)
                and (root is None or _names_credential(workspace, raw))
            ):
                bad.append(raw)
        case "Write" | "Edit":
            raw = str(tool_input.get("file_path", ""))
            path = resolve(workspace, raw)
            if not raw or not inside(path, workspace) or _names_credential(workspace, raw):
                bad.append(raw)
        case "Glob" | "Grep":
            raw_base = tool_input.get("path")
            base = resolve(workspace, str(raw_base)) if raw_base else workspace
            # A saved tool result holds no credentials, so only the boundary changes.
            if tool == "Grep" and _is_saved_tool_result(base):
                boundary = _saved_results_root(base)
            else:
                root = workspace if inside(base, workspace) else read_root(base, read_dirs)
                boundary = workspace if root is None else root
                if root is None:
                    bad.append(str(raw_base))
                elif tool == "Grep":
                    glob, file_type = tool_input.get("glob"), tool_input.get("type")
                    bad.extend(
                        _grep_credentials(
                            workspace,
                            base,
                            str(raw_base or "."),
                            str(glob) if glob else None,
                            str(file_type) if file_type else None,
                        )
                    )
            pattern = tool_input.get("pattern" if tool == "Glob" else "glob")
            if pattern and not _glob_stays_inside(base, str(pattern), boundary):
                bad.append(str(pattern))
        case _:
            pass
    return bad


def _grep_credentials(
    workspace: Path, base: Path, shown: str, glob: str | None, file_type: str | None
) -> list[str]:
    """What a Grep of `base` (inside the workspace, given as `shown`) would read of a credential
    file once its `glob` and `type` filters are applied."""
    if _names_credential(workspace, shown):
        return [shown]
    if not base.is_dir():
        return []
    files = _files_below(base)
    reached = [
        path
        for path in files
        if _is_credential_path(path) and not _filter_skips(path, glob, file_type)
    ]
    if not reached:
        return []
    names = ", ".join(str(Path(shown) / path) for path in reached)
    examples = ['type: "sql"']
    if retry := _excluding_retry(files, reached, glob, file_type):
        examples.append(f'glob: "{retry}"')
    return [
        f"{shown} (holds credential files {names}; add a filter that skips them, for example "
        f"{' or '.join(examples)})"
    ]


def _excluding_retry(
    files: list[Path], reached: list[Path], glob: str | None, file_type: str | None
) -> str | None:
    """The call's `glob` with `!**/<dir>/**` added, `<dir>` being the closest directory below the
    search path that holds every credential `reached`; None unless that glob then skips every
    one of them and no other file among `files` (so it never hides the project's own models)."""
    common = os.path.commonpath([path.parent for path in reached])
    if common in ("", "."):
        return None
    pattern = f"**/{Path(common).name}/**"
    retry = f"{glob} !{pattern}" if glob else f"!{pattern}"
    if not all(_filter_skips(path, retry, file_type) for path in reached):
        return None
    if any(_below_directory(pattern, path) for path in files if not _is_credential_path(path)):
        return None
    return retry


def workspace_guard(
    workspace: Path, readable: Sequence[Path] = (), read_dirs: Sequence[Path] = ()
) -> HookCallback:
    """The file tools' `PreToolUse` hook (module docstring). `read_dirs` are directories outside
    the workspace that Read, Glob and Grep may reach and Write and Edit may not (the data
    sources' docs, ticket 148)."""
    root = workspace.resolve()
    readable_paths = [path.resolve() for path in readable]
    read_roots = [path.resolve() for path in read_dirs]
    also = " and, read-only, the data sources' docs directories" if read_roots else ""

    async def guard(
        hook_input: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        if hook_input["hook_event_name"] != "PreToolUse":
            return {}
        bad = outside_paths(
            hook_input["tool_name"], hook_input["tool_input"], root, readable_paths, read_roots
        )
        if not bad:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                # The workspace is the working directory, so the reason need not name its
                # absolute path, which would carry the local user name into the event file.
                "permissionDecisionReason": (
                    f"Only files inside the workspace (the working directory){also} can be used, "
                    "not credential files such as .env (Grep: search a directory without them, or "
                    f"pass a glob or type that skips them); denied: {', '.join(bad)}"
                ),
            }
        }

    return guard
