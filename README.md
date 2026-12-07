# cpymacs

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

## 使い方

```sh
~/.local/bin/cpymacs file.py
```

端末専用。起動オプションの指定は不要。UTF-8テキストに対応。
`C-`はCtrl、`M-`はAlt。

## 起動モード（0.2.9）

```sh
cpymacs file.py             # 高速モード（デフォルト）
cpymacs --safety file.py    # セーフティモード
cpymacs --fast file.py      # 環境変数にかかわらず高速モード
```

| 処理 | 高速モード | セーフティモード |
|---|---|---|
| UTF-8検証・文字を変質させないJSON処理・既知のバグ修正 | 有効 | 有効 |
| 一時ファイルからの置換保存・属性保持・同期・statによる外部変更確認 | 有効 | 有効 |
| 特殊文字と新たな改行混在の自動保存前検査 | なし | 有効 |
| ファイル内容のSHA-256照合・保存前後の全文読み戻し | なし | 有効 |
| 3世代バックアップ・未保存内容の回復コピー | なし | 有効 |
| 手動の`M-x safety-check` / `safety-next` | 利用可 | 利用可 |

環境変数`CPYMACS_MODE=fast`または`safety`でも既定を選べる。明示した`--fast` / `--safety`が優先される。両方の同時指定は拒否する。モードラインの`[FAST]` / `[SAFETY]`で現在のモードを確認できる。

モードは起動時に決まる。`--connect`では接続先バックエンドのモードを引き継ぎ、接続時のモード変更は拒否する。高速モードでは自動検査・バックアップ・回復のI/Oを行わず、`CPYMACS_RECOVERY=1`だけで有効になることもない。

## 基本操作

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

## セーフティモードの保存前検査

新しく入った不可視文字・制御文字・特殊な空白や、新たな改行形式の混在は保存前に止める。
元からある特殊文字を含む行は、その行の内容が同一なら保持する。
その行を編集した場合も再確認の対象になる。文字の削除・置換・Unicode正規化は自動では行わない。

| 操作 | コマンド |
|---|---|
| 現在の内容を検査 | `M-x safety-check` |
| 次の特殊文字へ移動し、文字コードと位置を表示 | `M-x safety-next` |
| 検査した内容を意図したものとして承認 | `M-x safety-approve` → `C-x C-s` |
| 未保存内容の回復用コピーを記録 | `M-x recovery-checkpoint` |

承認は確認した編集版だけに有効。さらに編集すると失効する。`force-save-buffer` でも文字検査は省略しない。
既存ファイルを更新すると、同じディレクトリの `.cpymacs-backups/` に直前の内容を最大3世代保存する。
書き込み内容・バックアップ・外部変更・メタデータ・ディスク同期を検査し、失敗時は保存成功と表示しない。

高速モードの手動検査では、読込時に比較用の特殊文字baselineを作らないため、対象文字をすべて未確認として報告する。保存は止めず、`safety-approve`と`recovery-checkpoint`はセーフティモードを必要とする旨を表示して拒否する。

詳しい仕様、回復方法、性能と検証範囲は [安全機構](docs/safety-ja.md) と [今回の修正報告](REVIEW-ja.md) を参照。

## エディタとは独立した検査

```sh
# Gitのステージ済み内容を検査。作業ツリーの未ステージ変更は対象外。
python3 tools/check_text_safety.py --staged

# 任意のUTF-8ファイル。Python構文検査は実行環境のPythonを使う。
python3 tools/check_text_safety.py --syntax example.py

# 全回帰テスト
ctest --test-dir build --output-on-failure
```

Gitフックの例は `tools/pre-commit-text-safety`。既存フックを自動で上書きしない。
