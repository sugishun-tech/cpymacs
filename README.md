# cpymacs

## インストール（Debian / Ubuntu）

```sh
sudo apt-get update
sudo apt-get install build-essential cmake ninja-build pkg-config \
    python3-dev libjson-c-dev libx11-dev xfonts-base

cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
cmake --install build --prefix "$HOME/.local"
```

## 使い方

```sh
~/.local/bin/cpymacs file.py        # GUI（DISPLAYがなければ端末）
~/.local/bin/cpymacs --nox file.py  # 端末で起動
```

UTF-8テキストに対応。`C-`はCtrl、`M-`はAlt。

| 操作 | キー |
|---|---|
| ファイルを開く | `C-x C-f` |
| 保存 / 別名保存 | `C-x C-s` / `C-x C-w` |
| 終了 | `C-x C-c` |
| 操作を取り消す | `C-g` |
| 元に戻す / やり直す | `C-/` / `M-x redo` |
| 検索 | `C-s` / `C-r` |
| キーボードで範囲選択 | `C-SPC`の後に移動 |
| 選択をコピー / 切り取り / 貼り付け | `M-w` / `C-w` / `C-y` |
| コマンドを実行 | `M-x` |

検索中は現在の一致を黄色、ほかの一致を青紫、失敗した検索語を赤で表示。
`C-s` / `C-r`で次・前の一致へ移動し、`Enter`で確定、`C-g`で取り消す。
検索失敗中の`C-g`は直前の一致へ戻り、もう一度押すと検索を取り消す。

GUIはドラッグで範囲選択し、右クリックでコピー・切り取り・貼り付け。
端末のマウス操作は、通常どおり端末側の選択・クリップボードを使う。

Python設定は `~/.config/cpymacs/init.py` に置く。
付属設定を試す場合は `~/.local/bin/cpymacs --config examples/dotemacs.py file.py`。
