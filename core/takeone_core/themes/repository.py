"""A website's Git repository: a bare one per website, on this server's disk (SITE_REPOSITORIES).
A version is a commit in it (themes.files says which). Only this module runs Git.

**Git never runs here on anything that was in a sandbox**: files come and go as bytes on its
standard input and output, so there is no working folder, and nobody but this module writes in a
repository. A repository handed out (`history`) is a copy that never comes back. The settings
are fixed (`_ENV`, `_FIXED`): no configuration, attributes or hooks from anywhere, no network.

**Writers hold the website's lock** (themes.files.lock_site), so a lock file that Git finds in its
way is a killed Git's, and goes. Readers need no lock: a commit never changes.

**What keeps a commit** is the ref of its version's number, `refs/versions/<number>`, written with
it. A transaction that is rolled back leaves one that the next version of that number
overwrites; `tidy` puts the refs right from the rows, which are the truth, then lets Git pack
and forget what nothing names. A version's parent is the one it was made from, so `git log` is
where the files came from, not the list of versions."""

import contextlib
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import time
from pathlib import Path

from django.conf import settings

logger = logging.getLogger("takeone.themes")

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
WHO = b"take.one <versions@take.one>"
SECONDS = 30  # one Git command, at most
TIDY_SECONDS = 300
LOOSE_MAX = 300  # objects outside a pack before `tidy` packs them
LEFT_AFTER = 24 * 3600  # seconds: a killed Git's temporary files
HEAD = "ref: refs/heads/main\n"
ID = re.compile(r"[0-9a-f]{32}")
COMMIT = re.compile(r"[0-9a-f]{40}")

_ENV = {
    "PATH": os.environ.get("PATH", os.defpath),
    "HOME": "/nonexistent",
    "LC_ALL": "C",
    "TZ": "UTC",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_ATTR_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "",
    "GIT_OPTIONAL_LOCKS": "0",
}
_FIXED = (
    "--no-pager",
    "--literal-pathspecs",
    f"--attr-source={EMPTY_TREE}",
    *("-c", "core.bare=true"),
    *("-c", f"core.hooksPath={os.devnull}"),
    *("-c", f"core.attributesFile={os.devnull}"),
    *("-c", "core.fsmonitor=false"),
    *("-c", "gc.auto=0"),
)


class GitFailed(Exception):
    """Git ended with an error, or was ended at its time limit."""


class CommitMissing(Exception):
    """The repository, or the commit in it, isn't there."""


def new_id() -> str:
    """A repository's name: random, since a website's name and its owner may change."""
    return secrets.token_hex(16)


def folder(repository: str) -> Path:
    if not ID.fullmatch(repository):
        raise ValueError(f"not a repository's id: {repository!r}")
    return Path(settings.SITE_REPOSITORIES) / repository[:2] / f"{repository[2:]}.git"


def _git(repository: str, *args: str, stdin: bytes = b"", seconds: float = SECONDS) -> bytes:
    """What Git wrote. It and what it started are killed at `seconds`."""
    sync = f"core.fsync={settings.SITE_REPOSITORIES_FSYNC}"
    command = ["git", f"--git-dir={folder(repository)}", *_FIXED, "-c", sync, *args]
    process = subprocess.Popen(
        command,
        env=_ENV,
        cwd="/",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, said = process.communicate(stdin, timeout=seconds)
    except BaseException as error:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        if isinstance(error, subprocess.TimeoutExpired):
            raise GitFailed(f"git {args[0]}: longer than {seconds} s") from error
        raise
    if process.returncode != 0:
        raise GitFailed(f"git {args[0]}: {said.decode(errors='replace')[-500:]}")
    return out


def _make(repository: str) -> None:
    """The empty repository, at a website's first version. By hand: nothing of a template, and
    HEAD on a branch that is never made."""
    path = folder(repository)
    with contextlib.suppress(FileNotFoundError):
        if (path / "HEAD").read_text() == HEAD:  # an empty one is a power cut's
            return
    for part in ("objects/info", "objects/pack", "refs/versions"):
        (path / part).mkdir(parents=True, exist_ok=True)
    (path / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = true\n")
    (path / "HEAD").write_text(HEAD)


def ref(number: int) -> str:
    return f"refs/versions/{number}"


def commit(
    repository: str, number: int, files: dict[str, str], message: str, parent: str = ""
) -> str:
    """`files`, and nothing else, as the commit of version `number`: its id. The caller holds the
    website's lock, and has checked the files (themes.project)."""
    _make(repository)
    said = message.encode("utf-8", "replace")
    lines = [
        b"commit " + ref(number).encode(),
        b"mark :1",
        b"committer " + WHO + b" now",
        b"data %d\n%s" % (len(said), said),
    ]
    if parent:
        lines.append(b"from " + _known(parent).encode())
    lines.append(b"deleteall")
    for path, text in sorted(files.items()):
        data = text.encode()
        lines.append(b"M 100644 inline " + path.encode())
        lines.append(b"data %d\n%s" % (len(data), data))
    stdin = b"\n".join([*lines, b"get-mark :1", b"done", b""])
    args = ("fast-import", "--quiet", "--force", "--done", "--date-format=now")
    try:
        made = _git(repository, *args, stdin=stdin)
    except GitFailed:
        if not _unlock(repository):
            raise
        made = _git(repository, *args, stdin=stdin)
    return _known(made.decode().strip())


def _known(commit_id: str) -> str:
    if not COMMIT.fullmatch(commit_id):
        raise ValueError(f"not a commit's id: {commit_id!r}")
    return commit_id


def _unlock(repository: str) -> bool:
    """Delete the lock files a killed Git left; whether there were any."""
    left = list(folder(repository).rglob("*.lock"))
    for path in left:
        logger.warning("themes.repository_unlocked file=%s", path.name)
        path.unlink(missing_ok=True)
    return bool(left)


def read(repository: str, commit_id: str) -> dict[str, str]:
    """{path: text} of the commit. CommitMissing."""
    if not (folder(repository) / "HEAD").exists():
        raise CommitMissing(repository)
    form = "--format=%(objectname) %(path)"
    try:
        listed = _git(repository, "ls-tree", "-r", "-z", form, _known(commit_id))
        entries = [line.decode().split(" ", 1) for line in listed.split(b"\0") if line]
        asked = "".join(f"{blob}\n" for blob, _ in entries).encode()
        out = _git(repository, "cat-file", "--batch", stdin=asked) if entries else b""
        files, at = {}, 0
        for blob, path in entries:
            end = out.index(b"\n", at)
            said = out[at:end].split(b" ")
            if said[0].decode() != blob or said[1] != b"blob":
                raise CommitMissing(f"{commit_id}:{path}")
            size = int(said[2])
            files[path] = out[end + 1 : end + 1 + size].decode()
            at = end + size + 2
    except (GitFailed, ValueError, IndexError) as error:
        raise CommitMissing(commit_id) from error
    return files


def message(repository: str, commit_id: str) -> str:
    out = _git(repository, "show", "--no-patch", "--format=%B", _known(commit_id))
    return out.decode(errors="replace")


def history(repository: str, number: int) -> bytes:
    """Version `number` with all it came from, as a Git bundle: a copy to look at."""
    return _git(repository, "bundle", "create", "--quiet", "-", ref(number))


def tidy(repository: str, commits: dict[int, str]) -> list[int]:
    """Give every version of `commits` (id by number) its ref and take the others away, then
    pack what gathered and forget what nothing names. The numbers whose commit isn't there. The
    caller holds the website's lock: nobody is saving."""
    if not (folder(repository) / "HEAD").exists():
        return sorted(commits)
    _unlock(repository)
    named = {n: c for n, c in commits.items() if COMMIT.fullmatch(c)}
    asked = "".join(f"{c}\n" for c in named.values()).encode()
    said = _git(repository, "cat-file", "--batch-check=%(objecttype)", stdin=asked).split(b"\n")
    there = {n for n, kind in zip(named, said, strict=False) if kind == b"commit"}
    missing = sorted(commits.keys() - there)
    listed = _git(repository, "for-each-ref", "--format=%(objectname) %(refname)").decode()
    refs = {name: commit_id for commit_id, name in (x.split(" ") for x in listed.splitlines())}
    wanted = {ref(n): commits[n] for n in there}
    changes = [f"update {name} {c}\n" for name, c in wanted.items() if refs.get(name) != c]
    changes += [f"delete {name}\n" for name in refs.keys() - wanted.keys()]
    if changes:
        _git(repository, "update-ref", "--stdin", stdin="".join(changes).encode())
    _sweep_leftovers(repository)
    if _loose(repository) > LOOSE_MAX:
        _git(repository, "gc", "--force", "--quiet", "--prune=1.day.ago", seconds=TIDY_SECONDS)
        _git(repository, "fsck", "--no-dangling", "--no-progress", seconds=TIDY_SECONDS)
    return missing


def _loose(repository: str) -> int:
    objects = folder(repository) / "objects"
    return sum(len(os.listdir(d)) for d in objects.iterdir() if len(d.name) == 2)


def _sweep_leftovers(repository: str) -> None:
    path, old = folder(repository), time.time() - LEFT_AFTER
    for left in [*path.glob("fast_import_crash_*"), *path.glob("objects/**/tmp_*")]:
        with contextlib.suppress(FileNotFoundError):
            if left.is_file() and left.stat().st_mtime < old:
                left.unlink()


def delete(repository: str) -> None:
    """The website is gone, and its files with it."""
    shutil.rmtree(folder(repository), ignore_errors=True)
