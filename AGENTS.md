# kpython

kpython is CPython's latest 3.14 release plus the patches in
`tools/vendoring/patches/cpython/`, generated into `build/cpython` by
`scripts/vendor_cpython.py`. See README.md for the workflow.

- Never edit a patch file by hand. Change the commit on the `kpython` branch
  of `build/cpython` and run `export`; `check` fails CI on anything `export`
  would not write.
- Commit the patches and `tools/vendoring/cpython-upstream.txt` together.
- When resolving a conflict against a new release, check what the files that
  merged cleanly now say too: `git am --3way` takes upstream's dependency
  version bumps silently, and the Windows build can only use versions that
  `Nuitka/MonolithPy-source-deps` and `-bin-deps` provide.
- Bundled wheels in `Lib/ensurepip/_bundled` are modified upstream wheels;
  carry the modification over to a new upstream wheel instead of keeping the
  old one, and update its `RECORD`.
