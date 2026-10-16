# kpython

A fully statically linked CPython, kept as series of patches on top of
CPython's latest releases instead of as fork branches: one series per CPython
release series. The patches started as
[MonolithPy](https://github.com/Nuitka/MonolithPy), split by topic.

This repository holds only:

- `tools/vendoring/cpython-<series>/upstream.txt`: the CPython release tag a series' patches apply to, such as `v3.14.8`.
- `tools/vendoring/cpython-<series>/patches/*.patch`: that series' patches, applied in name order.
- `scripts/vendor_cpython.py`: builds a series' patched tree into `build/<series>/cpython`, which is never committed.
- `scripts/import_monolith.py`: started the 3.14 series from MonolithPy. It isn't needed to maintain the series.

## Working on the patches

```console
uv run scripts/vendor_cpython.py sync --series 3.14     # move to the latest 3.14 release
uv run scripts/vendor_cpython.py check                  # every series applies to its pin, byte for byte as exported
uv run scripts/vendor_cpython.py export --series 3.14   # write build/3.14/cpython's commits back as patches
uv run scripts/vendor_cpython.py build --series 3.14    # sync the pin, then run the tree's build script
```

`--series` can be left out while there is only one series. Each series has its own checkout and build directory under `build/<series>/`, so series don't share build state.

`build/<series>/cpython` is a git checkout with three branches:

- `upstream`: the CPython release.
- `base`: `upstream` with `Doc/`, `.github/`, `.azure-pipelines/` and `.devcontainer/` removed. Nothing in the build reads them, and deleting them in a patch would store every deleted line.
- `kpython`: `base` plus one commit per patch.

To change a patch, commit on `kpython` (`git rebase -i base` to amend one),
then run `export` and commit the patches.

When a new release comes out, `sync` fetches it along with the release the patches were exported against, and applies each patch with `git am --3way`. A patch whose context only moved merges by itself. When one really conflicts, `sync` stops in `build/<series>/cpython`:

1. Resolve the conflict and `git add` the files.
2. Run `git am --continue`.
3. Apply the remaining patches with `git am --3way --keep-cr ../../../tools/vendoring/cpython-<series>/patches/00NN-*.patch`.
4. Run `export --series <series>`, which also moves the pin.

To start a new series, copy the previous series' directory to `tools/vendoring/cpython-<new series>` and `sync --series <new series>`: it merges the copied patches from the old release onto the new one, the same way.

CI runs `check` on every change. Every day it also tries `sync` for each series against its latest release, and opens an issue when one fails.

`build` runs `build.mac.sh`, `build.sh` or `build.bat` from the patched tree. Those are MonolithPy's scripts. They download and statically build the dependencies, and install into `~/Library/MonolithPy<version>-<arch>` or `/opt/monolithpy<version>` unless given a target directory after `--`.

## The patches

| Patch | What it does |
| --- | --- |
| 0001 PathCch | A private PathCch implementation, so Windows 7 can load the interpreter. |
| 0002 Embedded VFS | `mp_embed`: data such as CA certificates linked into the binary and served from a virtual filesystem. Also adds `zipfile.ZipFile.read_batch`. |
| 0003 Static extensions | Every extension module is linked in and registered through `staticinit.h`, with dynamic loading turned off. The ABI tag becomes `mp`/`monolithpy`, `sys.implementation.name` becomes `monolithpy`, and thin LTO is used. |
| 0004 Frozen modules | Only importlib and `io` stay frozen, so the working directory can't shadow them at startup. |
| 0005 Relocatable sysconfig | Prefixes are rewritten to where the interpreter runs, and the user site is ignored. |
| 0006 Relink on install | `Lib/__mp__`, `pyobjtools` and `rebuildpython.py`: installing a package with C extensions builds it statically, renames its symbols and relinks the interpreter. |
| 0007 ensurepip | Bundles setuptools, wheel, packaging and pyproject_hooks, and a pip whose vendored `pyproject_hooks` puts `backend-path` on `sys.path`. |
| 0008 Windows build | PCbuild builds statically. The dependencies come from `Nuitka/MonolithPy-source-deps` and `-bin-deps`. |
| 0009 Unix build | `build.sh` and `build.mac.sh`. |
| 0010 Tests | Adapts the test suite to a single binary that can't start a plain CPython. |
| 0011 Branding | MonolithPy's README, icons and NuGet packaging. It's kept last, so rebranding means replacing one patch. |

Patches are split by file, not by hunk. A file that serves several topics belongs to the one it serves most, and that patch's message says what else the file carries. Only the whole series is meant to build; a prefix of it may not.

### Differences from MonolithPy

On v3.14.6, the series reproduces MonolithPy `66fb6eff` exactly, except for four things:

- **Pruned paths:** the paths `base` removes (see above).
- **MonolithPy's own CI:** its `.github/` workflows are left out.
- **Line endings:** `Programs/python.c` and three `Tools/msi/*.wxs` files keep upstream's LF. MonolithPy had changed them to CRLF without changing anything else.
- **macOS PGO (0009):** `build.mac.sh` uses Xcode's `llvm-profdata` with its default Apple clang, so a newer one first on `PATH` (Homebrew's llvm) can't reject the profiles with "raw profile version mismatch". The same goes for clang and `llvm-profdata` from other sources.
- **Version detection (0009):** `build.sh` and `build.mac.sh` read the Python version from `Include/patchlevel.h`. MonolithPy took it from the git branch name (`3.14`), which breaks on any other branch. `build.mac.sh` also computes it before its default target, which never had the version in it.
- **Failed `fdopen`/`freopen` (0002):** `mp_fdopen` wrapped the NULL from a failed `fdopen` instead of returning NULL, so callers crashed on their next stdio call (numpy's `test_fromfile_failed_fdopen_closes_dup` segfaulted in `ftello`). `mp_freopen` passed its new wrapper to `freopen` instead of the caller's stream. Both now return NULL on failure, and `mp_freopen` keeps the caller's wrapper.
- **Standard streams on Linux (0002):** `mp_embed.h` declared `stdin`, `stdout` and `stderr` as `EFILE *`, though they are glibc's `FILE` objects and `fopen()` and friends return `FILE *`. Dependencies built with `mp_embed.h` included then passed `EFILE *` where `FILE *` is expected, which GCC 14 and later reject: OpenSSL 3.5.7's `apps/lib/apps.c` failed with GCC 15.2. They are now declared `FILE *`.
- **Wheel cache key (0006):** `Lib/pip.py` caches each installed wheel's files and keyed the cache by the wheel's filename alone. A wheel built from an sdist has the same name as the index's prebuilt wheel for that version, so installing it put the prebuilt files back. The key now includes the wheel's SHA-256.
- **Find-and-replace renames:** these were kept as-is, and are probably side effects of a global `cp`/`np` → `mp` replacement. 0010 renames `posix_spawnp_test_program` to `posix_spawmp_test_program` and `np_ds_req` to `mp_ds_req`.

### Moving to v3.14.8

Decisions made when moving from v3.14.6 to v3.14.8:

- **Tcl/Tk 8.6.15 and OpenSSL 3.5.7 on Windows:** upstream moved to Tcl/Tk 9.0.4 and OpenSSL 3.5.9. `Nuitka/MonolithPy-*-deps` has no static builds of those yet.
  - `PCbuild/tcltk.props` and `PCbuild/python.props` had merged to upstream's versions without a conflict, so they were set back by hand.
  - Upstream's other Windows changes were kept: the v145 toolset, the ARM64 compiler workaround and the clang `COMPILER` string.
- **pip 26.2.1:** upstream's new pip, with MonolithPy's one-line `pyproject_hooks` change applied again and the wheel's `RECORD` updated to match.
  - pip 26.2.1 passes `script_executable` to `InstallRequirement.install` and `install_wheel`. The wrappers in `Lib/pip.py` (0006) had fixed signatures and failed every install, so they now pass extra keyword arguments through.
  - pip 26 made `build_env` a package. `Lib/pip.py`'s two build-environment hooks no longer took effect: build environments ran plain pip, which can't install `mp3_14` wheels such as OpenBLAS, and overlay prefixes went unrecorded. They now patch `build_env.installer`.
- **`_tkinter.c`:** upstream's new Tk 9 `tkPlatDecls.h` include is inside the `STATIC_BUILD` region.

## Installing packages

The bundled pip (`Lib/pip.py`, 0006) still uses MonolithPy's services:

- Its default index is MonolithPy's mirror, `https://pip-mpy.ohrtech.net/main/`. It serves prebuilt static wheels, for example numpy 2.5.3 with OpenBLAS, from a Backblaze bucket.
- Per-package build recipes come from the `master` branch of `Nuitka/MonolithPy-packages`, which isn't pinned.

A package with a C extension and no recipe is built from source, and its extension is linked in (tested with markupsafe). A Rust extension without a recipe isn't supported. hypothesis 6.170 builds a dylib, and the relink that includes it fails its startup check, so the interpreter is kept as it was but the package is left without its native module.

The mirror serves only wheels. To build a package from source, take its sdist from PyPI and keep the mirror for the recipe's tools and dependencies:

```console
python3.14 -m pip install --no-binary numpy \
    --index-url https://pypi.org/simple/ \
    --extra-index-url https://pip-mpy.ohrtech.net/main/simple/ numpy==2.5.3
```

The recipe patches the package for static linking, and its patch is written for particular versions: numpy 2.5.4's vendored meson rejects the 2.5.3 patch. The toolchain (clang 19, gcc 14, cmake) and libraries such as OpenBLAS still come from the mirror as prebuilt wheels, though meson used Xcode's clang for numpy.

numpy 2.5.3, prebuilt or built here, passes its own test suite apart from tests that compile extensions with meson, that read a compiled module's `__file__`, or that run `numpy-config` from `PATH`.

## Licenses

CPython is under the PSF License. `Lib/__mp__/tools/pyobjtools` is under MPL-2.0 (its `LICENSE` is in patch 0006). The patches keep their MonolithPy authors.
