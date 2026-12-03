# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Warp Forge Inc
# /// script
# requires-python = ">=3.12"
# ///
"""Generate kpython's CPython trees from upstream releases and kpython's patches.

kpython follows several CPython release series, such as 3.14 and 3.15. Each
has a directory ``tools/vendoring/cpython-<series>`` holding the release tag
the series is pinned to (``upstream.txt``) and its patches (``patches/``).
Its tree is that release with the paths in ``PRUNED`` removed and the patches
applied on top, in name order, generated into ``build/<series>/cpython`` and
never committed.

Usage::

    uv run scripts/vendor_cpython.py sync --series 3.14             # its latest release
    uv run scripts/vendor_cpython.py sync --series 3.14 --ref v3.14.7
    uv run scripts/vendor_cpython.py check                          # every series
    uv run scripts/vendor_cpython.py export --series 3.14           # write its commits as patches
    uv run scripts/vendor_cpython.py build --series 3.14 [-- ARGS]  # sync, then run the build script

``--series`` may be left out while there is only one series.

``sync`` leaves a git checkout in ``build/<series>/cpython`` with three
branches: ``upstream`` (the CPython release), ``base`` (``upstream`` minus
``PRUNED``) and ``kpython`` (``base`` plus one commit per patch). To change
the patches, commit on ``kpython`` (``git rebase -i base`` to edit an existing
one), then ``export`` and ``sync``. When a new release no longer takes a
patch, ``sync`` stops mid-``git am`` in the checkout: resolve it there, ``git
am --continue``, then ``export`` and ``sync``.

A bare ``sync`` moves to the series' newest final release; ``--ref`` names
another. ``check`` and ``build`` always use the pinned one. To start a new
series, copy the previous series' directory and ``sync`` the new one: the
patches merge against the release they were exported for.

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
from dataclasses import dataclass
from pathlib import Path

CPYTHON_REPOSITORY = "https://github.com/python/cpython.git"

REPO_ROOT = Path(__file__).resolve().parents[1]
VENDORING_DIR = REPO_ROOT / "tools" / "vendoring"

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

# The same options every time, so ``check`` can compare bytes. Full blob ids:
# git abbreviates them to a length that grows with the repository, so a
# checkout that has fetched two releases writes longer ones than ``check``.
FORMAT_PATCH_OPTIONS = (
    "--quiet",
    "--full-index",
    "--zero-commit",
    "--no-signature",
    "--no-numbered",
    "--no-renames",
    "--binary",
)


class PatchError(RuntimeError):
    pass


@dataclass(frozen=True)
class Series:
    """A CPython release series, such as ``3.14``, and where its files live."""

    name: str

    @property
    def vendoring_dir(self) -> Path:
        return VENDORING_DIR / f"cpython-{self.name}"

    @property
    def patches_dir(self) -> Path:
        return self.vendoring_dir / "patches"

    @property
    def upstream_file(self) -> Path:
        return self.vendoring_dir / "upstream.txt"

    @property
    def work_dir(self) -> Path:
        return REPO_ROOT / "build" / self.name / "cpython"

    @property
    def deps_dir(self) -> Path:
        # Where build.sh and build.mac.sh install the dependencies: beside the
        # checkout, since CPython's build deletes static libraries inside it.
        return self.work_dir.parent / "MonolithPy-Deps"

    @property
    def stamp_file(self) -> Path:
        return self.work_dir.parent / "cpython.stamp.json"


def all_series() -> list[Series]:
    return sorted(
        (
            Series(path.name.removeprefix("cpython-"))
            for path in VENDORING_DIR.glob("cpython-*")
            if path.is_dir()
        ),
        key=lambda series: tuple(int(part) for part in series.name.split(".")),
    )


def select_series(name: str | None) -> Series:
    """``name``'s series, or the only one when ``name`` is ``None``."""
    known = all_series()
    if name is None:
        if len(known) == 1:
            return known[0]
        names = ", ".join(series.name for series in known)
        raise PatchError(f"name a series with --series: {names}")
    if Series(name) not in known:
        names = ", ".join(series.name for series in known)
        raise PatchError(
            f"no series {name} in {VENDORING_DIR.relative_to(REPO_ROOT)}; "
            f"there are {names}"
        )
    return Series(name)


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


def pinned_ref(series: Series) -> str:
    return series.upstream_file.read_text(encoding="utf-8").strip()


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


def find_patches(patches_dir: Path) -> list[Path]:
    """Patches apply in name order, hence the numeric prefixes."""
    return sorted(patches_dir.glob("*.patch")) if patches_dir.is_dir() else []


def fingerprint(series: Series, ref: str) -> str:
    digest = hashlib.sha256(ref.encode())
    for patch in find_patches(series.patches_dir):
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


def generate(
    series: Series, ref: str, checkout: Path, *, previous: str | None = None
) -> None:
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
    for patch in find_patches(series.patches_dir):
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


def _read_stamp(series: Series) -> dict:
    try:
        return json.loads(series.stamp_file.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _checkout_state(checkout: Path) -> tuple[str, bool] | None:
    """The checkout's ``HEAD`` and whether it has uncommitted changes, if it is one."""
    if not (checkout / ".git").exists():
        return None
    head = _git("rev-parse", "HEAD", cwd=checkout, capture=True).strip()
    dirty = bool(_git("status", "--porcelain", cwd=checkout, capture=True).strip())
    return head, dirty


def sync(series: Series, ref: str | None, *, force: bool = False) -> None:
    ref = ref or latest_release(series.name)
    wanted = fingerprint(series, ref)
    stamp = _read_stamp(series)
    work_dir = series.work_dir
    state = _checkout_state(work_dir)

    if not force and state is not None:
        head, dirty = state
        if dirty or head != stamp.get("head"):
            raise PatchError(
                f"{work_dir} has changes that were never exported; run `export` "
                "first, or `sync --force` to discard them"
            )
        if stamp.get("fingerprint") == wanted:
            print(f"{work_dir.relative_to(REPO_ROOT)} is current with CPython {ref}")
            series.upstream_file.write_text(ref + "\n", encoding="utf-8")
            return

    # Recorded first, so that ``export`` after resolving a conflict knows
    # which release the checkout is on.
    previous = pinned_ref(series) if series.upstream_file.exists() else None
    series.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    series.stamp_file.write_text(json.dumps({"ref": ref}) + "\n", encoding="utf-8")
    generate(series, ref, work_dir, previous=previous)
    head, _ = _checkout_state(work_dir)
    series.stamp_file.write_text(
        json.dumps({"ref": ref, "fingerprint": wanted, "head": head}, indent=2) + "\n",
        encoding="utf-8",
    )
    series.upstream_file.write_text(ref + "\n", encoding="utf-8")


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


def check(series_list: list[Series]) -> int:
    """Fail unless each series' patches apply to its pinned release and are
    exactly what ``export`` writes back."""
    return max(_check_series(series) for series in series_list)


def _check_series(series: Series) -> int:
    ref = pinned_ref(series)
    print(f"Series {series.name}", flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        scratch_root = Path(scratch)
        generate(series, ref, scratch_root / "cpython")
        exported = {
            patch.name: patch.read_bytes()
            for patch in format_patches(scratch_root / "cpython", scratch_root / "out")
        }
    committed = {
        patch.name: patch.read_bytes() for patch in find_patches(series.patches_dir)
    }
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
            f"The {series.name} patches apply to CPython {ref} but are not what "
            f"`export` writes; run `sync --series {series.name}` and `export`",
            file=sys.stderr,
        )
    return 1 if stale else 0


def export(series: Series) -> None:
    """Write the checkout's ``base..kpython`` commits over the series' patches."""
    with tempfile.TemporaryDirectory() as scratch:
        patches = format_patches(series.work_dir, Path(scratch))
        series.patches_dir.mkdir(parents=True, exist_ok=True)
        for patch in find_patches(series.patches_dir):
            patch.unlink()
        for patch in patches:
            shutil.move(patch, series.patches_dir / patch.name)
    for patch in find_patches(series.patches_dir):
        print(patch.relative_to(REPO_ROOT))
    # The patches now belong to the checkout's release, and the checkout
    # matches them, so the next ``sync`` may reuse it.
    ref = _read_stamp(series).get("ref") or pinned_ref(series)
    series.upstream_file.write_text(ref + "\n", encoding="utf-8")
    head, _ = _checkout_state(series.work_dir)
    series.stamp_file.write_text(
        json.dumps(
            {"ref": ref, "fingerprint": fingerprint(series, ref), "head": head},
            indent=2,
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


def build(series: Series, extra: list[str], *, force: bool = False) -> int:
    work_dir = series.work_dir
    _restore_build_rewrites(work_dir)
    sync(series, pinned_ref(series), force=force)
    # The build scripts assume a fresh checkout: a previous build's stamps
    # make ``make`` skip steps and run a stale interpreter. ``sync`` refuses
    # anything unexported, so only what git ignores is left to remove.
    _git("clean", "--quiet", "-d", "--force", "-X", cwd=work_dir)
    # They rebuild every dependency anyway, and fail on what the last run
    # installed (``ln -s`` onto an existing link).
    if series.deps_dir.exists():
        _remove_tree(series.deps_dir)
    command = build_command(extra)
    print(f"$ {' '.join(command)}  (in {work_dir.relative_to(REPO_ROOT)})", flush=True)
    return subprocess.run(
        command, cwd=work_dir, check=False, env=_outside_venv()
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
    series_help = "release series, such as 3.14 (default: the only one)"
    sync_parser = commands.add_parser("sync", help="regenerate build/<series>/cpython")
    sync_parser.add_argument("--series", help=series_help)
    sync_parser.add_argument(
        "--ref", help="CPython tag or commit (default: the series' latest release)"
    )
    sync_parser.add_argument(
        "--force", action="store_true", help="discard local changes"
    )
    check_parser = commands.add_parser(
        "check", help="fail if the patches do not apply or are not canonical"
    )
    check_parser.add_argument("--series", help="release series (default: every one)")
    export_parser = commands.add_parser(
        "export", help="write build/<series>/cpython's commits as patches"
    )
    export_parser.add_argument("--series", help=series_help)
    build_parser = commands.add_parser(
        "build", help="sync, then run the build script (arguments after --)"
    )
    build_parser.add_argument("--series", help=series_help)
    build_parser.add_argument(
        "--force", action="store_true", help="discard local changes"
    )
    args = parser.parse_args(argv)

    try:
        if args.command == "check":
            return check(
                [select_series(args.series)] if args.series else all_series()
            )
        series = select_series(args.series)
        if args.command == "sync":
            sync(series, args.ref, force=args.force)
        elif args.command == "export":
            export(series)
        else:
            return build(series, extra, force=args.force)
    except PatchError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
