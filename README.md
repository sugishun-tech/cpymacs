# cpymacs

端末用のEmacs風テキストエディタ。UTF-8対応。

## インストール（Debian / Ubuntu）

```sh
sudo apt-get update
sudo apt-get install build-essential cmake ninja-build pkg-config \
    python3-dev libjson-c-dev libssl-dev

cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
cmake --install build --prefix "$HOME/.local"
```

## 起動

```sh
~/.local/bin/cpymacs file.py           # 高速モード（デフォルト）
~/.local/bin/cpymacs --safety file.py  # セーフティモード
~/.local/bin/cpymacs --fast file.py    # 高速モードを明示
```

セーフティモードでは保存前検査・バックアップ・回復コピーが有効になる。

## 基本操作

`C-` は Ctrl、`M-` は Alt。

| 操作 | キー |
|---|---|
| ファイルを開く | `C-x C-f` |
| 保存 / 別名保存 | `C-x C-s` / `C-x C-w` |
| 終了 | `C-x C-c` |
| キャンセル | `C-g` |
| Undo / Redo | `C-/` / `M-x redo` |
| 前方 / 後方検索 | `C-s` / `C-r` |
| 範囲選択 | `C-SPC` の後に移動 |
| コピー / 切り取り / 貼り付け | `M-w` / `C-w` / `C-y` |
| コマンド実行 | `M-x` |
| 上下 / 左右分割 | `C-x 2` / `C-x 3` |
| 次の画面 | `C-x o` |
| 選択画面を閉じる / 選択画面だけ残す | `C-x 0` / `C-x 1` |

マウスによるコピー・貼り付けは端末側の機能を使う。

## 保存前検査

- `M-x safety-check`：特殊文字を検査
- `M-x safety-next`：次の特殊文字へ移動
- `M-x safety-approve`：確認した内容を承認（セーフティモード）

承認後は `C-x C-s` で保存する。

## 設定

設定ファイル：`~/.config/cpymacs/init.py`
