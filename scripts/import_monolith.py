# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Warp Forge Inc
# /// script
# requires-python = ">=3.12"
# ///
"""Seed the patch series from MonolithPy, split by topic.

MonolithPy (https://github.com/Nuitka/MonolithPy) is a fork branch of CPython
that merges upstream release tags. Its whole difference from the release it
last merged is cut here into one patch per entry of ``TOPICS``: every changed
file belongs to exactly one topic, and a topic's commit sets its files to
MonolithPy's bytes. The result is written to ``tools/vendoring/cpython-3.14/patches``
and checked to reproduce MonolithPy's tree, except for ``PRUNED``,
``EXCLUDED`` and the line endings in ``NORMALIZE_EOL``.

This was run once to start the series; afterwards the patches are maintained
with ``vendor_cpython.py``. Rerunning it replaces the series, so only do that
to start over from a newer MonolithPy, with ``--commit``.

Usage::

    uv run scripts/import_monolith.py [--commit SHA]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

import vendor_cpython as vendor

MONOLITH_REPOSITORY = "https://github.com/Nuitka/MonolithPy.git"
MONOLITH_BRANCH = "3.14"
# The commit the series was seeded from, and the release it had merged last.
MONOLITH_COMMIT = "66fb6effd6539818f155767c29717d63467f6d55"
MONOLITH_UPSTREAM = "v3.14.6"
# The kpython series MonolithPy's 3.14 branch seeds.
SERIES = vendor.Series("3.14")

# MonolithPy's own CI, for its own repository layout.
EXCLUDED = (".github/*",)
# Converted from LF to CRLF with no other reason; kept in upstream's LF.
NORMALIZE_EOL = (
    "Programs/python.c",
    "Tools/msi/bundle/packagegroups/tcltk.wxs",
    "Tools/msi/core/core_files.wxs",
    "Tools/msi/exe/exe_files.wxs",
)


@dataclass(frozen=True)
class Topic:
    slug: str
    subject: str
    body: str
    paths: tuple[str, ...]


# In application order. Patches are split by file, not by hunk, so a file
# that serves several topics sits in the one it serves most and its body says
# what else it carries; a prefix of the series is not guaranteed to build.
TOPICS = (
    Topic(
        "pathcch",
        "Bundle PathCch so Windows 7 can load the interpreter",
        "Windows 7 has no api-ms-win-core-path-l1-1-0.dll. Ship a private\n"
        "implementation of the PathCch functions CPython uses and include it\n"
        "instead of <pathcch.h>.",
        (
            "Include/pathcch.private.h",
            "Python/pathcch.c",
            "Modules/getpath.c",
            "Modules/posixmodule.c",
            "Python/pathconfig.c",
            "Python/fileutils.c",
            "PC/launcher2.c",
        ),
    ),
    Topic(
        "embedded-vfs",
        "Embed resources and serve them from a virtual filesystem",
        "mp_embed links data such as the CA certificates into the binary and\n"
        "serves it through a virtual filesystem that file APIs consult first.\n"
        "Lib/mkembeddata.py and Lib/rebuildembed.py generate the embedded\n"
        "objects. On Windows the fast stat path is disabled so every stat goes\n"
        "through the VFS. zipfile gains read_batch(), which reads many members\n"
        "in one sequential pass, for building the embedded data.",
        (
            "Embedded/*",
            "Include/mp_embed.h",
            "Include/internal/pycore_fileutils_windows.h",
            "Lib/mkembeddata.py",
            "Lib/rebuildembed.py",
            "Lib/zipfile/__init__.py",
            "tests/mp_embed/*",
        ),
    ),
    Topic(
        "static-extensions",
        "Link every extension module into the interpreter",
        "Extension modules are static archives (.a, .lib) registered at\n"
        "startup through the generated staticinit.h, and dynamic loading is\n"
        "off. Modules/Setup* build the standard library's extensions in,\n"
        "makesetup accepts definitions with spaces, and configure and the\n"
        "Makefile follow, using thin LTO objects. The extension ABI tag becomes\n"
        '"mp"/"monolithpy" so CPython\'s own wheels are not mistaken for\n'
        'compatible ones. sys.implementation.name becomes "monolithpy", and\n'
        "the prefixes in sys all report sys.prefix. ctypes.pythonapi is None.\n"
        "BuiltinImporter gains iter_modules() so pkgutil lists built-ins.\n"
        "Symbols that collide once everything shares one link are renamed.",
        (
            "Include/Python.h",
            "Include/exports.h",
            "Include/staticinit.h",
            "Include/internal/pycore_importdl.h",
            "Programs/python.c",
            "Python/import.c",
            "Python/sysmodule.c",
            "Python/dynload_win.c",
            "PC/dl_nt.c",
            "PC/pyconfig.h",
            "Lib/importlib/_bootstrap.py",
            "Lib/ctypes/__init__.py",
            "Modules/Setup",
            "Modules/Setup.macos",
            "Modules/Setup.stdlib.in",
            "Modules/makesetup",
            "Modules/_decimal/_decimal.c",
            "Modules/_tkinter.c",
            "Modules/tkappinit.c",
            "Modules/overlapped.c",
            "Makefile.pre.in",
            "configure.ac",
            "configure",
        ),
    ),
    Topic(
        "frozen-modules",
        "Freeze only the import system and io",
        "Freezing io keeps a directory named like a stdlib module in the\n"
        "working directory from shadowing it during startup; the other frozen\n"
        "stdlib and test modules are dropped. os.path is aliased to posixpath.",
        ("Python/frozen.c",),
    ),
    Topic(
        "relocatable-sysconfig",
        "Relocate sysconfig and ignore the user site",
        "The installation can be moved: sysconfig rewrites the configure-time\n"
        "prefix and dependency prefix to where it runs from, and survives a\n"
        "missing _sysconfigdata. SOABI is mp3.14. The user base is None in\n"
        "both site and sysconfig, so a system Python's user packages never\n"
        "leak in.",
        ("Lib/site.py", "Lib/sysconfig/__init__.py"),
    ),
    Topic(
        "relink-on-install",
        "Relink the interpreter when a package with extensions is installed",
        "Lib/__mp__ builds packages from source with the interpreter's\n"
        "toolchain and static dependencies, and renames the symbols in their\n"
        "objects (pyobjtools: ar, nm and objcopy in Python, MPL-2.0) so they\n"
        "can share one link. Lib/rebuildpython.py then links them into a new\n"
        "interpreter. Lib/pip.py and Lib/wheel.py hook pip and wheel into this,\n"
        "and modulefinder records module types and unresolved imports for it.",
        (
            "Lib/__init__.py",
            "Lib/__mp__/*",
            "Lib/rebuildpython.py",
            "Lib/pip.py",
            "Lib/wheel.py",
            "Lib/modulefinder.py",
        ),
    ),
    Topic(
        "ensurepip",
        "Bundle the build tools with ensurepip",
        "Installing a package means building it, so ensurepip installs\n"
        "setuptools, wheel, packaging and pyproject_hooks along with pip, and\n"
        "keeps the fork's patches to them when it does.",
        ("Lib/ensurepip/*",),
    ),
    Topic(
        "windows-build",
        "Build statically on Windows",
        "PCbuild links everything into python.exe with the static runtime, and\n"
        "drops the launchers and the DLL. The externals (bzip2, libffi,\n"
        "openssl, sqlite, tcl/tk, xz, zlib-ng, zstd) come from\n"
        "Nuitka/MonolithPy-source-deps, built statically. The layout and MSI\n"
        "tooling follow. build.bat drives it.",
        (
            "PCbuild/*",
            "PC/layout/*",
            "PC/pylauncher.rc",
            "Tools/msi/*",
            "Tools/build/generate_sbom.py",
            "Misc/externals.spdx.json",
            "build.bat",
        ),
    ),
    Topic(
        "unix-build",
        "Build statically on Linux and macOS",
        "build.sh and build.mac.sh download and statically build the\n"
        "dependencies (zstd, ncurses, editline, sqlite, openssl, bzip2, xz,\n"
        "libffi, zlib, libxcrypt, libpng, freetype, harfbuzz and more), embed\n"
        "the resources, and build CPython with LTO and PGO into a relocatable\n"
        "prefix.",
        ("build.sh", "build.mac.sh", "test_getline.c", ".gitignore"),
    ),
    Topic(
        "tests",
        "Adapt the test suite to a single static binary",
        "The interpreter cannot be started again as a plain CPython, so\n"
        "assert_python_* skips, and regrtest finds its temporary directory\n"
        "without a build tree. tests/python_smoke.py checks a finished build.\n"
        "\n"
        "The renames in test_posix (posix_spawmp) and test_urllib2 (mp_ds_req)\n"
        "look like side effects of a global cp/np -> mp replacement.",
        ("Lib/test/*", "tests/python_smoke.py"),
    ),
    Topic(
        "branding",
        "Identify as MonolithPy",
        "README, icons and NuGet packages. Kept last so that rebranding is one\n"
        "patch to replace.",
        (
            "README.rst",
            "PC/icons/*",
            "PC/python_exe.rc",
            "PC/pythonw_exe.rc",
            "Tools/nuget/*",
        ),
    ),
)


def _run(*args: str, cwd: Path, data: bytes | None = None) -> bytes:
    return subprocess.run(
        list(args), cwd=cwd, check=True, input=data, stdout=subprocess.PIPE
    ).stdout


def clone_monolith(commit: str, upstream: str, into: Path) -> None:
    """A blobless clone with the fork's history and the release it merged."""
    _run(
        "git", "clone", "--quiet", "--bare", "--filter=blob:none",
        "--branch", MONOLITH_BRANCH, MONOLITH_REPOSITORY, str(into), cwd=into.parent,
    )  # fmt: skip
    _run(
        "git", "fetch", "--quiet", "--filter=blob:none", vendor.CPYTHON_REPOSITORY,
        f"refs/tags/{upstream}:refs/tags/{upstream}", cwd=into,
    )  # fmt: skip
    merge_base = _run("git", "merge-base", upstream, commit, cwd=into).strip()
    tagged = _run("git", "rev-parse", f"{upstream}^{{commit}}", cwd=into).strip()
    if merge_base != tagged:
        raise RuntimeError(f"MonolithPy {commit[:12]} is not based on {upstream}")


def is_pruned(path: str) -> bool:
    return any(path == top or path.startswith(top + "/") for top in vendor.PRUNED)


def changed_paths(monolith: Path, commit: str, upstream: str) -> list[str]:
    output = _run(
        "git", "diff", "--name-only", "--no-renames", "-z", upstream, commit, cwd=monolith
    ).decode()  # fmt: skip
    return [
        path
        for path in output.split("\0")
        if path and not is_pruned(path) and not any(fnmatch(path, p) for p in EXCLUDED)
    ]


def assign(paths: list[str]) -> dict[Topic, list[str]]:
    assigned: dict[Topic, list[str]] = {topic: [] for topic in TOPICS}
    problems = []
    for path in paths:
        owners = [t for t in TOPICS if any(fnmatch(path, p) for p in t.paths)]
        if len(owners) == 1:
            assigned[owners[0]].append(path)
        else:
            problems.append(f"{path}: {[t.slug for t in owners] or 'no topic'}")
    if problems:
        raise RuntimeError(
            "every changed path needs one topic:\n  " + "\n  ".join(problems)
        )
    return assigned


def message(
    topic: Topic, monolith: Path, commit: str, upstream: str, paths: list[str]
) -> str:
    log = _run(
        "git", "log", "--no-merges", "--reverse", "--format=%h %s",
        f"{upstream}..{commit}", "--", *paths, cwd=monolith,
    ).decode()  # fmt: skip
    history = "".join(f"  {line}\n" for line in log.splitlines())
    return (
        f"{topic.subject}\n\n{topic.body}\n\n"
        f"Split from MonolithPy {commit[:12]} ({MONOLITH_REPOSITORY}).\n"
        + (f"\nMonolithPy commits:\n{history}" if history else "")
    )


def authorship(
    monolith: Path, commit: str, upstream: str, paths: list[str]
) -> dict[str, str]:
    """The topic's main author and newest date, with the others as co-authors."""
    log = _run(
        "git", "log", "--no-merges", "--format=%an%x00%ae%x00%aI",
        f"{upstream}..{commit}", "--", *paths, cwd=monolith,
    ).decode()  # fmt: skip
    entries = [line.split("\0") for line in log.splitlines()]
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    for name, email, _ in entries:
        counts[email] = counts.get(email, 0) + 1
        names.setdefault(email, name)
    email = max(counts, key=lambda e: (counts[e], e))
    return {
        "GIT_AUTHOR_NAME": names[email],
        "GIT_AUTHOR_EMAIL": email,
        "GIT_AUTHOR_DATE": entries[0][2],
        "co_authors": "".join(
            f"Co-authored-by: {names[other]} <{other}>\n"
            for other in sorted(counts)
            if other != email
        ),
    }


def stage(checkout: Path, monolith: Path, commit: str, path: str) -> None:
    """Set ``path`` in the index to MonolithPy's bytes and mode, or remove it."""
    entry = _run("git", "ls-tree", "-z", commit, "--", path, cwd=monolith).decode()
    if not entry:
        _run("git", "update-index", "--force-remove", "--", path, cwd=checkout)
        return
    mode = entry.split(" ", 1)[0]
    data = _run("git", "cat-file", "blob", f"{commit}:{path}", cwd=monolith)
    if path in NORMALIZE_EOL:
        data = data.replace(b"\r\n", b"\n")
    blob = _run(
        "git", "hash-object", "-w", "--no-filters", "--stdin", cwd=checkout, data=data
    ).decode().strip()  # fmt: skip
    _run(
        "git",
        "update-index",
        "--add",
        "--cacheinfo",
        f"{mode},{blob},{path}",
        cwd=checkout,
    )


def _tree(repository: Path, commit: str) -> dict[str, str]:
    """Every file's mode and blob id at ``commit``, outside the paths left out."""
    output = _run("git", "ls-tree", "-r", "-z", commit, cwd=repository).decode()
    entries = {}
    for entry in output.split("\0"):
        if not entry:
            continue
        info, _, path = entry.partition("\t")
        mode, _, blob = info.split(" ")
        if not is_pruned(path) and not any(fnmatch(path, p) for p in EXCLUDED):
            entries[path] = f"{mode} {blob}"
    return entries


def verify(monolith: Path, commit: str, upstream: str) -> None:
    """Apply the exported series from scratch and compare with MonolithPy."""
    with tempfile.TemporaryDirectory() as scratch:
        checkout = Path(scratch) / "cpython"
        vendor.generate(SERIES, upstream, checkout)
        ours = _tree(checkout, vendor.PATCHED_BRANCH)
        normalized = {path: ours[path] for path in NORMALIZE_EOL if path in ours}
    theirs = _tree(monolith, commit)
    for path in NORMALIZE_EOL:
        data = _run("git", "cat-file", "blob", f"{commit}:{path}", cwd=monolith)
        blob = _run(
            "git", "hash-object", "--no-filters", "--stdin", cwd=monolith,
            data=data.replace(b"\r\n", b"\n"),
        ).decode().strip()  # fmt: skip
        theirs[path] = f"{theirs[path].split()[0]} {blob}"
        assert normalized[path] == theirs[path], path
    differing = sorted(
        path
        for path in ours.keys() | theirs.keys()
        if ours.get(path) != theirs.get(path)
    )
    if differing:
        raise RuntimeError(
            "the series does not reproduce MonolithPy:\n  " + "\n  ".join(differing)
        )
    print(
        f"The series reproduces MonolithPy {commit[:12]} on {upstream} ({len(ours)} files)"
    )


def import_monolith(commit: str, upstream: str) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        monolith = Path(scratch) / "monolith.git"
        clone_monolith(commit, upstream, monolith)
        assigned = assign(changed_paths(monolith, commit, upstream))
        # Fetch every blob in one batch rather than one per file.
        subprocess.run(
            ["git", "diff", "--stat", upstream, commit], cwd=monolith,
            check=True, stdout=subprocess.DEVNULL,
        )  # fmt: skip

        checkout = SERIES.work_dir
        for patch in vendor.find_patches(SERIES.patches_dir):
            patch.unlink()
        vendor.prepare_base(upstream, checkout)
        for number, topic in enumerate(TOPICS, start=1):
            paths = assigned[topic]
            if not paths:
                raise RuntimeError(f"topic {topic.slug} has no changed files")
            for path in paths:
                stage(checkout, monolith, commit, path)
            author = authorship(monolith, commit, upstream, paths)
            text = message(topic, monolith, commit, upstream, paths)
            if author["co_authors"]:
                text += "\n" + author["co_authors"]
            env = {k: v for k, v in author.items() if k.startswith("GIT_")}
            subprocess.run(
                ["git", *vendor.GIT_IDENTITY, "commit", "--quiet", "--no-verify", "-F", "-"],
                cwd=checkout, check=True, input=text.encode(), env={**os.environ, **env},
            )  # fmt: skip
            print(f"{number:04}  {topic.subject}  ({len(paths)} files)")
        # The commits were made in the index alone; bring the files in line.
        vendor._git("reset", "--quiet", "--hard", cwd=checkout)
        vendor._git("clean", "--quiet", "-d", "--force", cwd=checkout)

        SERIES.upstream_file.write_text(upstream + "\n", encoding="utf-8")
        SERIES.stamp_file.parent.mkdir(parents=True, exist_ok=True)
        SERIES.stamp_file.write_text(f'{{"ref": "{upstream}"}}\n', encoding="utf-8")
        vendor.export(SERIES)
        verify(monolith, commit, upstream)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--commit", default=MONOLITH_COMMIT, help="MonolithPy commit")
    parser.add_argument(
        "--upstream", default=MONOLITH_UPSTREAM, help="the release tag it last merged"
    )
    args = parser.parse_args(argv)
    import_monolith(args.commit, args.upstream)
    return 0


if __name__ == "__main__":
    sys.exit(main())
