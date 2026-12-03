# kpython licensing

kpython is CPython plus patches, and this repository holds the patches and the
tooling that applies them. Its parts are under different licenses.

| Part | Files | Copyright | License |
| --- | --- | --- | --- |
| kpython's patches | `tools/vendoring/*/patches/0012-*` and later | Warp Forge Inc | PSF License 2.0, as set out below |
| MonolithPy's patches | `tools/vendoring/*/patches/0001-*` to `0011-*` | Nuitka Organization contributors | CPython's license, which MonolithPy uses unchanged |
| Tooling | everything else: `scripts/`, `.github/`, the pins, and the documentation | Warp Forge Inc | AGPL-3.0-only, with separately signed alternatives |

CPython itself is not in this repository. A build fetches it from python.org's
repository, and it stays under [CPython's license](https://docs.python.org/3/license.html),
which the built tree carries as `LICENSE`.

## kpython's patches: PSF License 2.0

Warp Forge Inc licenses its patches under the terms of the Python Software
Foundation License Version 2 in [LICENSES/PSF-2.0.txt](LICENSES/PSF-2.0.txt),
read with "Warp Forge Inc" in place of "Python Software Foundation" and "PSF",
"the kpython patches" in place of "Python", and "Copyright (c) 2026 Warp Forge
Inc" as the notice of copyright to retain.

    SPDX-License-Identifier: PSF-2.0

These are the terms of the code the patches change, so an interpreter built
with them can be used and redistributed as CPython can, including in
proprietary software, and the patches can be offered to MonolithPy and to
CPython. The Python Software Foundation is not a party to this license and has
not reviewed or endorsed kpython.

## MonolithPy's patches

Patches 0001 to 0011 of each series are
[MonolithPy](https://github.com/Nuitka/MonolithPy)'s changes to CPython,
carried to each release. They remain the work of the Nuitka Organization
contributors under MonolithPy's license, which is CPython's license file
unchanged. Warp Forge Inc claims no rights in them beyond that license.

## Tooling: AGPL-3.0-only, or a signed alternative

Everything else in the repository is licensed under the GNU Affero General
Public License version 3 only. The text is in
[LICENSES/AGPL-3.0-only.txt](LICENSES/AGPL-3.0-only.txt).

    SPDX-License-Identifier: AGPL-3.0-only

Running the tooling to build an interpreter does not put the interpreter under
the AGPL: the interpreter is CPython and the patches, under the terms above.

Organizations that want to use the tooling outside the AGPL's terms can ask
for an evaluation license, a commercial license, or a philanthropy waiver.
These follow [Core License 0.1.0](https://github.com/warpforgedotco/core-license),
are set out in [docs/license](docs/license/README.md), and take effect only
when signed by Warp Forge Inc.

## Contributing

A contribution to a kpython patch, or a new patch, is licensed to Warp Forge
Inc and to everyone else under the PSF License 2.0 as set out above. A
contribution to the tooling is licensed under AGPL-3.0-only, and also to Warp
Forge Inc on terms that let it grant the signed alternatives. Only submit what
you have the right to license this way.

Contact: licensing@warpforge.co
