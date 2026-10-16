# /// script
# requires-python = ">=3.12"
# ///
"""Generate kpython's CPython tree from an upstream release and kpython's patches.

kpython is an upstream CPython release with the paths in ``PRUNED`` removed
and the patches in ``tools/vendoring/patches/cpython`` applied on top, in name
order. The tree is generated into ``build/cpython`` and never committed; only
the release tag (``tools/vendoring/cpython-upstream.txt``) and the patches are.

Usage::

    uv run scripts/vendor_cpython.py sync              # the latest 3.14 release
    uv run scripts/vendor_cpython.py sync --ref v3.14.7
    uv run scripts/vendor_cpython.py check             # the patches apply and are canonical
    uv run scripts/vendor_cpython.py export            # write build/cpython's commits as patches
    uv run scripts/vendor_cpython.py build [-- ARGS]   # sync, then run the platform build script

``sync`` leaves a git checkout in ``build/cpython`` with three branches:
``upstream`` (the CPython release), ``base`` (``upstream`` minus ``PRUNED``)
and ``kpython`` (``base`` plus one commit per patch). To change the patches,
commit on ``kpython`` (``git rebase -i base`` to edit an existing one), then
``export`` and ``sync``. When a new release no longer takes a patch, ``sync``
stops mid-``git am`` in ``build/cpython``: resolve it there, ``git am
--continue``, then ``export`` and ``sync``.

A bare ``sync`` moves to the newest final release of ``SERIES``; ``sync
--ref "$(cat tools/vendoring/cpython-upstream.txt)"`` stays on the pinned
one, which ``check`` and ``build`` always use.

``sync`` reuses the checkout while the release and the patches are unchanged,
and refuses to replace a checkout with commits or changes that were never
exported; ``--force`` replaces it anyway.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

CPYTHON_REPOSITORY = "https://github.com/python/cpython.git"
# Always its newest release unless ``--ref`` names another.
SERIES = "3.14"

REPO_ROOT = Path(__file__).resolve().parents[1]
PATCHES_DIR = REPO_ROOT / "tools" / "vendoring" / "patches" / "cpython"
UPSTREAM_FILE = REPO_ROOT / "tools" / "vendoring" / "cpython-upstream.txt"
WORK_DIR = REPO_ROOT / "build" / "cpython"
# Where build.sh and build.mac.sh install the dependencies: beside the
# checkout, since CPython's build deletes static libraries inside it.
DEPS_DIR = WORK_DIR.parent / "MonolithPy-Deps"
STAMP_FILE = REPO_ROOT / "build" / "cpython.stamp.json"

# Removed in ``base``: nothing in the build reads them, and deleting them in a
# patch would store every deleted line (Doc/ alone is 370k).
PRUNED = ("Doc", ".github", ".azure-pipelines", ".devcontainer")

UPSTREAM_BRANCH = "upstream"
BASE_BRANCH = "base"
PATCHED_BRANCH = "kpython"

# Final releases only: v3.14.6, not v3.14.0rc1.
_RELEASE_TAG = re.compile(r"^v(?P<series>\d+\.\d+)\.(?P<micro>\d+)$")

# Commits the script makes itself; patches keep their own authors.
GIT_IDENTITY = (
    "-c",
    "user.name=kpython vendor_cpython",
    "-c",
    "user.email=kpython@invalid",
    "-c",
    "core.autocrlf=false",
)

# The same options every time, so ``check`` can compare bytes.
FORMAT_PATCH_OPTIONS = (
    "--quiet",
    "--zero-commit",
    "--no-signature",
    "--no-numbered",
    "--no-renames",
    "--binary",
)


class PatchError(RuntimeError):
    pass


def _git(*args: str, cwd: Path, capture: bool = False, env: dict | None = None) -> str:
    result = subprocess.run(
        ["git", *GIT_IDENTITY, *args],
        cwd=cwd,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        env=None if env is None else {**os.environ, **env},
    )
    return result.stdout or ""


def _remove_tree(path: Path) -> None:
    """``shutil.rmtree`` that also removes read-only files (git objects on Windows)."""

    def make_writable_and_retry(function, target, _error) -> None:
        os.chmod(target, stat.S_IWRITE)
        function(target)

    shutil.rmtree(path, onexc=make_writable_and_retry)


def pinned_ref() -> str:
    return UPSTREAM_FILE.read_text(encoding="utf-8").strip()


def latest_release(series: str, repository: str = CPYTHON_REPOSITORY) -> str:
    """The newest final release tag of ``series``, without fetching."""
    output = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", repository, f"refs/tags/v{series}.*"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    micros = [
        int(match["micro"])
        for line in output.splitlines()
        if (match := _RELEASE_TAG.match(line.split("refs/tags/")[-1]))
        and match["series"] == series
    ]
    if not micros:
        raise RuntimeError(f"no v{series}.N release tags in {repository}")
    return f"v{series}.{max(micros)}"


def find_patches(patches_dir: Path = PATCHES_DIR) -> list[Path]:
    """Patches apply in name order, hence the numeric prefixes."""
    return sorted(patches_dir.glob("*.patch")) if patches_dir.is_dir() else []


def fingerprint(ref: str) -> str:
    digest = hashlib.sha256(ref.encode())
    for patch in find_patches():
        digest.update(patch.name.encode())
        digest.update(patch.read_bytes())
    return digest.hexdigest()


def prepare_base(ref: str, checkout: Path) -> None:
    """Make ``checkout`` a repository with ``upstream`` and ``base`` at ``ref``,
    with ``kpython`` checked out at ``base``."""
    if checkout.exists():
        _remove_tree(checkout)
    checkout.mkdir(parents=True)

    _git("init", "--quiet", cwd=checkout)
    _git("fetch", "--quiet", "--depth", "1", CPYTHON_REPOSITORY, ref, cwd=checkout)
    _git("checkout", "--quiet", "-b", UPSTREAM_BRANCH, "FETCH_HEAD", cwd=checkout)

    _git("checkout", "--quiet", "-b", PATCHED_BRANCH, cwd=checkout)
    _git("rm", "-r", "--quiet", "--ignore-unmatch", "--", *PRUNED, cwd=checkout)
    _git("commit", "--quiet", "-m", f"Prune {', '.join(PRUNED)}", cwd=checkout)
    _git("branch", BASE_BRANCH, cwd=checkout)


def generate(ref: str, checkout: Path, *, previous: str | None = None) -> None:
    """Build the patched CPython checkout at ``checkout`` from ``ref``.

    ``previous`` is the release the patches were exported against; when it
    differs, its files are fetched too, so ``git am -3`` can merge a patch
    whose context moved instead of failing on it.
    """
    print(f"CPython {ref}", flush=True)
    prepare_base(ref, checkout)
    if previous and previous != ref:
        print(f"Fetching CPython {previous} to merge against", flush=True)
        _git(
            "fetch",
            "--quiet",
            "--depth",
            "1",
            CPYTHON_REPOSITORY,
            previous,
            cwd=checkout,
        )
    for patch in find_patches():
        print(f"Applying {patch.name}", flush=True)
        try:
            _git(
                "am", "--quiet", "--3way", "--keep-cr", "--whitespace=nowarn", str(patch),
                cwd=checkout,
            )  # fmt: skip
        except subprocess.CalledProcessError as error:
            raise PatchError(
                f"{patch.name} no longer applies to CPython {ref}; resolve it in "
                f"{checkout}, run `git am --continue`, then `export` and `sync`"
            ) from error


def _read_stamp() -> dict:
    try:
        return json.loads(STAMP_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _checkout_state(checkout: Path) -> tuple[str, bool] | None:
    """The checkout's ``HEAD`` and whether it has uncommitted changes, if it is one."""
    if not (checkout / ".git").exists():
        return None
    head = _git("rev-parse", "HEAD", cwd=checkout, capture=True).strip()
    dirty = bool(_git("status", "--porcelain", cwd=checkout, capture=True).strip())
    return head, dirty


def sync(ref: str | None, *, force: bool = False) -> None:
    ref = ref or latest_release(SERIES)
    wanted = fingerprint(ref)
    stamp = _read_stamp()
    state = _checkout_state(WORK_DIR)

    if not force and state is not None:
        head, dirty = state
        if dirty or head != stamp.get("head"):
            raise PatchError(
                f"{WORK_DIR} has changes that were never exported; run `export` "
                "first, or `sync --force` to discard them"
            )
        if stamp.get("fingerprint") == wanted:
            print(f"{WORK_DIR.relative_to(REPO_ROOT)} is current with CPython {ref}")
            UPSTREAM_FILE.write_text(ref + "\n", encoding="utf-8")
            return

    # Recorded first, so that ``export`` after resolving a conflict knows
    # which release the checkout is on.
    previous = pinned_ref() if UPSTREAM_FILE.exists() else None
    STAMP_FILE.parent.mkdir(parents=True, exist_ok=True)
    STAMP_FILE.write_text(json.dumps({"ref": ref}) + "\n", encoding="utf-8")
    generate(ref, WORK_DIR, previous=previous)
    head, _ = _checkout_state(WORK_DIR)
    STAMP_FILE.write_text(
        json.dumps({"ref": ref, "fingerprint": wanted, "head": head}, indent=2) + "\n",
        encoding="utf-8",
    )
    UPSTREAM_FILE.write_text(ref + "\n", encoding="utf-8")


def format_patches(checkout: Path, output: Path) -> list[Path]:
    output.mkdir(parents=True, exist_ok=True)
    _git(
        "format-patch",
        *FORMAT_PATCH_OPTIONS,
        "-o",
        str(output),
        f"{BASE_BRANCH}..{PATCHED_BRANCH}",
        cwd=checkout,
    )
    return find_patches(output)


def check() -> int:
    """Fail unless the patches apply to the pinned release and are exactly
    what ``export`` writes back."""
    ref = pinned_ref()
    with tempfile.TemporaryDirectory() as scratch:
        scratch_root = Path(scratch)
        generate(ref, scratch_root / "cpython")
        exported = {
            patch.name: patch.read_bytes()
            for patch in format_patches(scratch_root / "cpython", scratch_root / "out")
        }
    committed = {patch.name: patch.read_bytes() for patch in find_patches()}
    stale = sorted(
        [f"missing  {name}" for name in exported.keys() - committed.keys()]
        + [f"extra    {name}" for name in committed.keys() - exported.keys()]
        + [
            f"modified {name}"
            for name in exported.keys() & committed.keys()
            if exported[name] != committed[name]
        ],
        key=lambda line: line[9:],
    )
    for line in stale:
        print(line)
    if stale:
        print(
            f"The patches apply to CPython {ref} but are not what `export` writes; "
            "run `sync` and `export`",
            file=sys.stderr,
        )
    return 1 if stale else 0


def export() -> None:
    """Write the checkout's ``base..kpython`` commits over the patch series."""
    with tempfile.TemporaryDirectory() as scratch:
        patches = format_patches(WORK_DIR, Path(scratch))
        PATCHES_DIR.mkdir(parents=True, exist_ok=True)
        for patch in find_patches():
            patch.unlink()
        for patch in patches:
            shutil.move(patch, PATCHES_DIR / patch.name)
    for patch in find_patches():
        print(patch.relative_to(REPO_ROOT))
    # The patches now belong to the checkout's release, and the checkout
    # matches them, so the next ``sync`` may reuse it.
    ref = _read_stamp().get("ref") or pinned_ref()
    UPSTREAM_FILE.write_text(ref + "\n", encoding="utf-8")
    head, _ = _checkout_state(WORK_DIR)
    STAMP_FILE.write_text(
        json.dumps(
            {"ref": ref, "fingerprint": fingerprint(ref), "head": head}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )


def build_command(extra: list[str]) -> list[str]:
    """The patched tree's own build script for this platform."""
    if sys.platform == "darwin":
        return ["./build.mac.sh", *extra]
    if sys.platform == "win32":
        return ["cmd", "/c", "build.bat", *extra]
    return ["./build.sh", *extra]


# Tracked files the build scripts overwrite; ``build.mac.sh`` copies
# ``Modules/Setup.macos`` over ``Modules/Setup``.
BUILD_REWRITES = ("Modules/Setup",)


def _restore_build_rewrites(checkout: Path) -> None:
    """Undo a previous build's edits to ``BUILD_REWRITES``, so that they alone
    do not count as unexported changes."""
    if not (checkout / ".git").exists():
        return
    changed = _git(
        "diff", "--name-only", "HEAD", "--", *BUILD_REWRITES, cwd=checkout, capture=True
    ).split()  # fmt: skip
    if changed:
        _git("checkout", "--quiet", "HEAD", "--", *changed, cwd=checkout)


def build(extra: list[str], *, force: bool = False) -> int:
    _restore_build_rewrites(WORK_DIR)
    sync(pinned_ref(), force=force)
    # The build scripts assume a fresh checkout: a previous build's stamps
    # make ``make`` skip steps and run a stale interpreter. ``sync`` refuses
    # anything unexported, so only what git ignores is left to remove.
    _git("clean", "--quiet", "-d", "--force", "-X", cwd=WORK_DIR)
    # They rebuild every dependency anyway, and fail on what the last run
    # installed (``ln -s`` onto an existing link).
    if DEPS_DIR.exists():
        _remove_tree(DEPS_DIR)
    command = build_command(extra)
    print(f"$ {' '.join(command)}  (in {WORK_DIR.relative_to(REPO_ROOT)})", flush=True)
    return subprocess.run(
        command, cwd=WORK_DIR, check=False, env=_outside_venv()
    ).returncode


def _outside_venv() -> dict[str, str]:
    """The environment without the virtual environment ``uv run`` adds: the
    build scripts run ``python3 -m pip``, which that one does not have."""
    env = dict(os.environ)
    venv = env.pop("VIRTUAL_ENV", None)
    if venv:
        scripts = str(Path(venv) / ("Scripts" if sys.platform == "win32" else "bin"))
        env["PATH"] = os.pathsep.join(
            entry for entry in env.get("PATH", "").split(os.pathsep) if entry != scripts
        )
    return env


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    extra: list[str] = []
    if "--" in argv:
        split = argv.index("--")
        argv, extra = argv[:split], argv[split + 1 :]

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    sync_parser = commands.add_parser("sync", help="regenerate build/cpython")
    sync_parser.add_argument(
        "--ref", help=f"CPython tag or commit (default: the latest {SERIES} release)"
    )
    sync_parser.add_argument(
        "--force", action="store_true", help="discard local changes"
    )
    commands.add_parser(
        "check", help="fail if the patches do not apply or are not canonical"
    )
    commands.add_parser("export", help="write build/cpython's commits as patches")
    build_parser = commands.add_parser(
        "build", help="sync, then run the build script (arguments after --)"
    )
    build_parser.add_argument(
        "--force", action="store_true", help="discard local changes"
    )
    args = parser.parse_args(argv)

    try:
        if args.command == "sync":
            sync(args.ref, force=args.force)
        elif args.command == "check":
            return check()
        elif args.command == "export":
            export()
        else:
            return build(extra, force=args.force)
    except PatchError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
