# Source and notices

The complete editor source, tests, benchmarks, documentation and optional
plugin live in [sugishun-tech/cpymacs](https://github.com/sugishun-tech/cpymacs).
Use the exact numeric release tag to retrieve the corresponding sources,
including the build and packaging scripts. Keep the original notices with
redistributed copies and substantial portions, including binary packages.

| Material | Provenance and redistribution |
|---|---|
| cpymacs | Copyright (c) 2026 sugishun-tech. Keep the [MIT license](../LICENSE). |
| Optional cpydiff | Copyright (c) 2026 cpydiff contributors. Keep its independent MIT notice in `plugins/cpydiff/LICENSE` with the plugin. It uses the Python standard library. |
| Unicode detection data | The generated `include/safety_ranges.h` and `tools/safety_ranges.json` derive from Unicode 17.0.0. Include the [Unicode License v3](UNICODE-LICENSE.txt) alongside copies or in the accompanying documentation. Preserve the copyright and permission notice. |
| Colors | The basic RGB values in `include/theme.h` and `python/cpymacs_plugins/cyberpunk.py` reference [n3mo/cyberpunk-theme.el](https://github.com/n3mo/cyberpunk-theme.el) 1.22. The renderer and Python mapping are local implementations. No Emacs Lisp theme is bundled. |
| Terminal captures | The repository contains a historical [editor screenshot](assets/nox-cyberpunk.png) and [render checks](assets/render-verification.json). These are project verification artifacts. The installation supplies no font files. The terminal selects the font. |
| GNU Emacs comparisons | Command behavior and recorded terminal geometry and prompts are reference observations. The capture harness is under `tests/`. GNU Emacs itself is a separate project and is not shipped. |

## Rebuilding the Unicode table

Use [UnicodeData.txt](https://www.unicode.org/Public/17.0.0/ucd/UnicodeData.txt),
[DerivedCoreProperties.txt](https://www.unicode.org/Public/17.0.0/ucd/DerivedCoreProperties.txt)
and [PropList.txt](https://www.unicode.org/Public/17.0.0/ucd/PropList.txt).
The generator checks their SHA-256 digests before producing the tables. See
[Unicode Source Code Handling](https://www.unicode.org/reports/tr55/) for
background and [the safety guide](safety.md) for the editor policy.

To verify the tables from the source root, place the three files together
and run `python3 tools/generate_safety_ranges.py --ucd-dir /path/to/ucd --check`.

## System dependencies

The executable uses the platform C runtime, math library, CPython embedding
library, json-c and OpenSSL libcrypto. The package uses Debian's shared
libraries and Python runtime. It does not copy those libraries or the
interpreter into the source archive. The corresponding Debian packages
supply their own notices in `/usr/share/doc/<package>/copyright`. If distributing
those packages separately, retain their licenses and obtain the matching
source packages and patches from the same Debian suite and version for any
applicable source obligations. Keep third-party authorship separate from the
editor's MIT notice.
