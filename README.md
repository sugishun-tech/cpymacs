# cpymacs

Linux 端末用の Emacs 風エディタ。UTF-8（BOM 可、NUL 不可）。Python 3.10 以上。

## ビルドと起動（Debian / Ubuntu）

```sh
sudo apt-get install build-essential cmake ninja-build pkg-config python3-dev libjson-c-dev libssl-dev
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
ctest --test-dir build --output-on-failure
cmake --install build --prefix "$HOME/.local"
~/.local/bin/cpymacs file.py
~/.local/bin/cpymacs --safety file.py
```

## 操作

| 操作 | キー（C は Ctrl、M は Alt） |
|---|---|
| 開く・保存・別名保存・終了 | C-x C-f / C-x C-s / C-x C-w / C-x C-c |
| 中止・コマンド | C-g / M-x |
| Undo・Redo | C-/ / M-x redo |
| 前方・後方検索 | C-s / C-r |
| 選択開始・コピー・切り取り・貼り付け | C-SPC / M-w / C-w / C-y |
| 上下・左右分割・移動・閉じる・最大化 | C-x 2 / C-x 3 / C-x o / C-x 0 / C-x 1 |

標準では端末側でマウス選択と貼り付けを行う。エディタ側で選択するには `--tui-mouse=editor` を指定する。
PuTTY などで貼り付け開始・終了の通知が届かない場合は `F8` → 貼り付け → `F8`。途中の C-g で中止する。
通常は貼り付けの改行を編集先にそろえる。受け取った改行も保持する場合は次のように起動する。

```sh
CPYMACS_PASTE_EOL=literal ~/.local/bin/cpymacs file.py
```

## 保存と復旧

`--fast`（標準）と `--safety` はともに外部変更を確認し、一時ファイルを同期して置換する。複数のハードリンクを持つ既存ファイルへの書き戻しは拒否する。
`--safety` は特殊文字・混在改行の検査、保存内容の再読検証、最大3世代のバックアップ、未保存内容の回復コピーを追加する。
`M-x safety-check` と `M-x safety-next` で確認し、意図した変更だけ `M-x safety-approve` で承認して保存する。

```sh
python3 ~/.local/share/cpymacs/tools/recover.py --list
python3 ~/.local/share/cpymacs/tools/recover.py --extract FILE.cpr --output recovered.txt
```

設定は `~/.config/cpymacs/init.py`。Python として実行されるため信頼できるものだけを使う。`-q` でユーザー設定を省略できる。
