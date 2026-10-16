# kpython

kpython is CPython's latest release in each series it follows (3.14, ...)
plus that series' patches in `tools/vendoring/cpython-<series>/patches/`,
generated into `build/<series>/cpython` by `scripts/vendor_cpython.py`. See
README.md for the workflow.

- Never edit a patch file by hand. Change the commit on the `kpython` branch
  of `build/<series>/cpython` and run `export --series <series>`; `check`
  fails CI on anything `export` would not write.
- Commit a series' patches and its `upstream.txt` together.
- Patches 0001-0011 are MonolithPy's changes and hold nothing else. Anything
  that does something MonolithPy doesn't, such as a bug fix, is its own patch
  after them; moving to a new release only resolves conflicts inside them.
- A fix that applies to several series goes into each series' patches, at
  the same number; `check` checks all of them.
- When resolving a conflict against a new release, check what the files that
  merged cleanly now say too: `git am --3way` takes upstream's dependency
  version bumps silently, and the Windows build can only use versions that
  `Nuitka/MonolithPy-source-deps` and `-bin-deps` provide.
- Bundled wheels in `Lib/ensurepip/_bundled` are modified upstream wheels;
  carry the modification over to a new upstream wheel instead of keeping the
  old one, and update its `RECORD`.
