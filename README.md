# cpymacs

## インストール（Debian / Ubuntu）

```sh
sudo apt-get update
sudo apt-get install build-essential cmake ninja-build pkg-config \
    python3-dev libjson-c-dev

cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
cmake --install build --prefix "$HOME/.local"
```

## 使い方

```sh
~/.local/bin/cpymacs file.py
```

端末専用。起動オプションの指定は不要。UTF-8テキストに対応。
`C-`はCtrl、`M-`はAlt。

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
| 選択画面を上下 / 左右に分割 | `C-x 2` / `C-x 3` |
| 次の画面 / 選択画面を削除 / 選択画面だけ残す | `C-x o` / `C-x 0` / `C-x 1` |
| 端末が貼り付けを識別しない場合 | `F8` → 貼り付け → `F8`（`C-g`で取り消し） |


マウス操作は端末側の選択・クリップボードを使う。
エディタ内の選択・コピー・切り取り・貼り付けは `--tui-mouse=editor` で使える。
このモードのクリップボードは端末やOSのクリップボードとは独立している。

外部貼り付けは自動インデントせず、タブ・空白・空行を保持し、改行だけ編集先の形式にそろえる。
既存ファイルの改行をLFに直す操作は `M-x set-line-ending` → Enter → `lf` → Enter → `C-x C-s`。

Python設定は `~/.config/cpymacs/init.py` に置く。
付属設定を試す場合は `~/.local/bin/cpymacs --config examples/dotemacs.py file.py`。

Python／CythonのTabは構文からインデント候補を選ぶ。初回は推奨候補、続けて押すと右の候補へ進み、右端から左端へ戻る。
言語別のタブ／空白数は `api.configure_mode(...)` で設定できる。設定例と終了時の確認操作は [設定と操作](docs/configuration-ja.md) を参照。
