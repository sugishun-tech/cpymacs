# cpymacs documentation

Open the [offline manual](index.html) in a browser or start with the
[build and launch instructions](../README.md).

| Task | Read |
|---|---|
| Edit, search and paste in PuTTY | [Daily use and migration](usage.md), [commands](commands.html), [terminal colors](terminal-colors.html) |
| Complete filenames, browse directories and manage files | [Completions](usage.md#the-completions-window), [Dired](dired.md), [bundled plugins](plugins.html#bundled) |
| Compare files, buffers and directories or merge into B | [cpydiff keys and migration](usage.md#compare-files) |
| Configure indentation, split windows and handle exit prompts | [Configuration and keys](configuration.md) |
| Inspect invisible characters, save or restore a file | [Save checks and recovery](safety.md) |
| Diagnose startup or terminal problems | [Troubleshooting](usage.md#troubleshooting), [compatibility limits](compatibility.html) |
| Customize Python or port Emacs settings | [API](api.html), [plugins](plugins.html), [migration](migration.html) |
| Understand or extend the editor | [Architecture](architecture.html), [client protocol](protocol.html) |
| Build, test, install and publish a Debian package | [Distribution](distribution.md), [provenance and notices](provenance.md) |
| Check Dired and completion changes and earlier measurements | [0.2.15 changes](../CHANGELOG.md), [0.2.10 verification](verification-0.2.10.md) |

## Development

Run these commands in the source root after a Release build.

```sh
CPYMACS_MODE=fast ctest --test-dir build --output-on-failure -j 2
CPYMACS_MODE=safety ctest --test-dir build --output-on-failure -j 2
python3 tests/check_docs.py
python3 tools/check_text_safety.py --staged --syntax
```

CTest includes the cpydiff suite. The text check reads staged Git blobs. For an extracted source archive,
verify the shipped files with `sha256sum -c MANIFEST.sha256` before building.
The bundled cpydiff plugin has its own README, tests, version and license in
`plugins/cpydiff/` in the source tree.

For a live terminal comparison, install GNU Emacs 30.1 and the optional
Python packages `pexpect` and `pyte`. Run the following command from the
source tree. Neither the editor nor CTest requires these packages.

```sh
python3 tests/compare_emacs_completion.py build/cpymacs --emacs emacs
```

The script sends the same keys to `emacs -Q -nw --no-splash` and
`cpymacs -q` in 80×24 pseudo-terminals with temporary files. It checks
the first body row, mode line positions and buffer names, cursor coordinates,
completion rows with column spacing and the prompt. It accounts for Emacs's
menu row and cpymacs's file-open message. Colors, modeline styling and
other terminal sizes are outside this comparison.

## Earlier results

The [test history](verification.html) and [performance tables](performance.html)
describe the versions and machines named in each record. Release reviews cover
[0.2.2](review-0.2.2.md), [0.2.4](review-0.2.4.md),
[0.2.5](review-0.2.5.md), [0.2.6](review-0.2.6.md),
[0.2.7](review-0.2.7.md), [0.2.8](review-0.2.8.md),
[initial 0.2.9](review-0.2.9-initial.md) and
[revised 0.2.9](review-0.2.9.md). See the [changelog](../CHANGELOG.md)
for the release sequence.
