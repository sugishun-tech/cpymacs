# cpymacs

A Linux terminal editor with Emacs-style keys and Python 3.10+ configuration.
Open UTF-8 text with `cpymacs file.py` or browse a directory with `cpymacs .`.

## Build and install on Debian

```sh
sudo apt-get install build-essential cmake ninja-build pkg-config python3-dev libjson-c-dev libssl-dev
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j 2
ctest --test-dir build --output-on-failure -j 2
cmake --install build --prefix "$HOME/.local"
~/.local/bin/cpymacs .
```

## First keys

`C-` means Ctrl and `M-` means Alt. Use `C-x C-f` to open, `TAB` to complete,
`M-v` to enter the candidate list, `RET` to choose, `C-x C-s` to save, `C-g` to cancel and `C-x C-c` to exit.

- `C-x d RET` opens [Dired](docs/dired.md). Use `RET` to visit, `^` to go up and `q` to return.
- `M-x ediff RET` [compares two files](docs/usage.md#compare-files). Both plugins load by default.

See the [manual](docs/README.md) for [completion](docs/usage.md#find-a-file-or-directory),
[configuration](docs/configuration.md), [safety and recovery](docs/safety.md)
and [Debian packages](docs/distribution.md).
