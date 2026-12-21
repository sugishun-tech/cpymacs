# cpymacs

A terminal editor for Linux with Emacs-style keys and Python 3.10+ configuration.
Files must be UTF-8, optionally with a BOM, and contain no NUL bytes.

## Build and run on Debian

```sh
sudo apt-get install build-essential cmake ninja-build pkg-config python3-dev libjson-c-dev libssl-dev
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
ctest --test-dir build --output-on-failure
cmake --install build --prefix "$HOME/.local"
~/.local/bin/cpymacs file.py
```

The default fast mode checks for external changes and syncs saves.
Run `~/.local/bin/cpymacs --safety file.py` for text checks, verified saves,
up to three previous versions and recovery checkpoints.

## Basic keys

`C-` means Ctrl and `M-` means Alt.

| Action | Keys |
|---|---|
| Open, save, save as, exit | `C-x C-f`, `C-x C-s`, `C-x C-w`, `C-x C-c` |
| Browse a directory, jump to the current file in Dired | `C-x d`, `C-x C-j` |
| Open a file or directory in another window | `C-x 4 f`, `C-x 4 d` |
| Format Python or Cython with available `isort` and `autopep8` tools | `C-c C-r` |
| Cancel, run a command | `C-g`, `M-x` |
| Undo, redo | `C-/`, `M-x redo` |
| Search forward, backward | `C-s`, `C-r` |
| Mark, copy, cut, yank | `C-SPC`, `M-w`, `C-w`, `C-y` |
| Split below, split right, switch, close, maximize | `C-x 2`, `C-x 3`, `C-x o`, `C-x 0`, `C-x 1` |

Press `TAB` in `C-x C-f` to complete a name. Accept a directory with `RET`
to browse it, or launch `cpymacs .` from a shell. Both [Dired](docs/dired.md)
and cpydiff (`M-x ediff`) are installed and enabled by default.

Use the terminal's normal mouse selection and paste. If it sends no paste
delimiters, press `F8`, paste, then press `F8` again. Cancel with `C-g`.

See the [documentation index](docs/README.md) for configuration, paste options,
recovery, troubleshooting and Debian packages.
