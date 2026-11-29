# cpymacs 0.2.3

最新の変更・実測・検証結果は [REVIEW-ja.md](REVIEW-ja.md) と [CHANGELOG.md](CHANGELOG.md) を参照。以下は過去の0.2.1修正記録。

# cpymacs 0.2.1 修正内容と確認範囲

更新日: 2026-11-29。0.2.0 の修正を引き継ぎ、マウスとキーボードの選択・クリップボード操作を分離した完全版ソース一式。

## マウスでのコピー・切り取り・貼り付け

X11 GUI の右クリックメニューは **Copy / Cut / Paste**。マウス操作に Yank を使う必要はない。

- 左ドラッグで文字を選択する。
- 選択内で右クリックすると、範囲を保ったままメニューを開く。
- Copy は OS クリップボードへコピーし、選択範囲を残す。
- 選択外で右クリックすると、その位置へ挿入位置を移してメニューを開く。
- Paste は OS クリップボードの内容をそのまま貼り付ける。有効な選択があれば置き換える。
- Cut / Paste はそれぞれ Undo 一回で戻せる。
- マウス選択後の通常文字入力、TAB、RET、Delete、Backspace は、通常のテキスト欄と同様に範囲を置換・削除する。左右矢印は選択の端へ移動して解除し、上下などの移動も選択を解除する。

GUI の大きなクリップボード転送では、X11 INCR のプロパティを二重に削除していた。送り手がすぐに次のデータを書いた場合、その先頭部分を消し得るため、削除を一回に修正した。

## キーボード操作との区別

`C-SPC`、`C-w`、`M-w`、`C-y`、`M-y` は従来のキーボード用 mark / kill ring / yank を使う。GUI の `C-y` が OS クリップボードを貼り付けていた処理を除き、キーボードの kill / copy が OS クリップボードを上書きする自動同期も外した。

マウスの Copy / Cut / Paste はキルリングの内容を変更しない。逆方向にも、キーボードのコピー・切り取りはマウスのクリップボードを変更しない。GUI で OS クリップボードを明示的に使うキーボードショートカットは Ctrl+Insert / Shift+Delete / Shift+Insert を使える。

選択は一つの有効範囲を持ち、マウス由来かキーボード由来かを記録する。二つの選択を同時に独立したカーソルとして維持する仕組みではない。マウス選択中に `C-SPC` を押すと、その時点の挿入位置からキーボード選択を開始する。

## 選択色と行末の空白

| 選択 | 背景色 | 対応する cyberpunk face |
| --- | --- | --- |
| マウス | `#5f5f5f`（灰色） | secondary-selection |
| キーボード | `#7f073f`（紫系） | region |

構文色はそのまま保ち、背景だけを区別する。マウス選択では、実際の文字が終わった位置から画面の右端までの UI 上の余白を塗らない。空行も帯状に塗らない。余白を選択範囲としてつかんでドラッグ移動を開始する判定も除いた。

ファイルに本当に入っている末尾スペース・タブは文字として選択できる。改行もコピーする内容には含まれる。表示用の余白を省くために、元の文字列を trim する処理は使っていない。

この描画は GUI と、後述する端末版の editor マウスモードに適用する。PuTTY 自身が描く native 選択の背景や余白は PuTTY の動作に属する。

## PuTTY での通常マウス操作

端末版は既定でマウスを取り込まない `--tui-mouse=terminal` に変更した。`TERM=putty` だけでなく、PuTTY の既定値として使われる `TERM=xterm` でも同じ。

```sh
./build/cpymacs --nox example.py
```

これでドラッグ選択と右クリックは PuTTY 本来の Windows クリップボード操作へ渡る。Shift を押してアプリのマウス処理を回避する必要はない。

PuTTY で一般的な右クリックメニューにする場合は、`Window / Selection / Action of mouse buttons` を **Windows** にする。選択しただけで自動コピーする動作を止める場合は、`Auto-copy selected text to system clipboard` をオフにして、メニューの Copy を使う。Paste は PuTTY のメニュー、または Shift+Insert から行える。

端末側では次の設定も使う。

- `Window / Translation`: UTF-8。
- `Terminal / Features / Disable bracketed paste mode`: オフ。
- `Window / Colours`: ANSI 色と 256 色を許可。24-bit 対応と設定が確認できる場合は、cpymacs の `--tui-colors=truecolor` を使う。

PuTTY の native 選択は、端末画面の表示文字を対象にする。背景色、行末の余白、行番号や表示上に展開したタブの取り扱いを、cpymacs から文書の文字位置に合わせて制御することはできない。今回の変更は、PuTTY 本来の OS クリップボード操作を妨げないようにしたもの。

### アプリ内のマウス選択・ドラッグが必要な場合

```sh
./build/cpymacs --nox --tui-mouse=editor example.py
```

この明示的なモードでは SGR / X10 のマウス入力を使い、文書の範囲選択、選択色の区別、余白を塗らない表示、ドラッグ移動、Ctrl+ドラッグ複製に対応する。右クリックメニューは Copy / Cut / Paste。ここで使うのは、キルリングと分離した **端末版のアプリ内クリップボード**。Windows の OS クリップボードではない。

標準の PuTTY は、接続先から OS クリップボードへアクセスする OSC 52 に対応していない。editor モードで Windows のクリップボードを使う場合は、PuTTY の Shift マウス操作・Shift+Insert を使う。環境変数 `CPYMACS_TUI_MOUSE` でも既定を設定でき、コマンドライン指定を優先する。

## ペーストと改行の保持

GUI のクリップボード貼り付け、端末の bracketed paste、アプリ内クリップボード貼り付けは、受信したテキストをそのまま挿入する。Python モードでも自動インデントしない。空白・タブ・CR・LF・CRLF・空行を保持し、選択範囲への貼り付けは一回の編集で置き換える。空のクリップボードや取得失敗時に、古いキルリングの内容を代わりに貼り付けない。

対象は NUL を含まない有効な UTF-8 テキスト。選択取得・コピー・ドラッグは 2 MiB、GUI 受信ペーストは 8 MiB、シリアライズ後の通信フレームは 16 MiB が上限。不正または上限超過の転送は途中挿入せず拒否する。

PuTTY は送信前に OS の改行を CR に変換したり、設定に応じて制御文字を除去したりする。cpymacs は受信した内容を変えないが、PuTTY がすでに変更した元のバイト列は復元できない。bracketed paste を無効にすると、入力列から通常のキー操作とペーストを区別できなくなるため、有効にして使う。

0.2.0 で修正した行末処理も維持している。末尾空行での `C-e` / `C-k` の誤動作を修正し、LF・CRLF・CR、混在した改行、BOM、行末空白、最終改行の有無を保持する。CRLF を内部テキスト片の境界で分割しても一改行として数える。

## 検証

最終ソースの Release ビルドと ASan / UBSan ビルドで、いずれも CTest の全 8 グループが成功した。Python 個別テストは各ビルドで 121 件中 117 件成功、4 件を環境制約で明示的にスキップ。これに加え、テキスト・配色・GUI 補助処理のネイティブ 3 種類も成功した。

新しい回帰テストでは次を確認する。

- 実装本体の GUI マウスイベント・メニュー・キー入力・クリップボード処理と実バックエンドを接続し、Copy 後の選択維持、右クリック位置への Paste、Cut / Paste の Undo、キルリングとの不干渉を検査。
- 同じ GUI 処理で INCR 初期通知の削除が一回だけであること、複数チャンクが欠落せず貼り付けられることを検査。
- 実 PTY で native / editor のマウス設定、選択色、末尾の UI 余白が未選択になること、実スペースの選択、右クリック Copy / Cut / Paste を検査。
- バックエンドでマウス由来の入力・削除・移動、C-SPC の切り替え、読み取り専用、遅延した貼り付けの状態検証、改行・タブ・日本語のコピーを検査。
- 既存の改行・文字列・保存・構文色・入力分割・大きなペーストなどの回帰も実行。

GUI の headless テストは Xlib との境界だけを模擬しており、実ウィンドウを表示した検証とは区別している。この実行環境は listen 用の AF_UNIX ソケットを作成できないため、実 X11 操作と共有サーバー接続の計 4 ケースをスキップする。Windows 版 PuTTY、IME、Emacs との画面比較は未実施。LeakSanitizer は ptrace 制約のため無効にしており、リーク検証済みとはしていない。

実行結果とログは [検証記録](docs/verification.html) と `docs/verification-0.2.1.json` にある。

## ビルド

Debian / Ubuntu の依存パッケージと GUI を含む通常ビルドは [README.md](README.md) を参照。端末専用ビルドは次のとおり。

```sh
cmake -S . -B build-nox -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCPYMACS_GUI=OFF \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build-nox -j
./build-nox/cpymacs --nox example.py
```

GUI では `-DCPYMACS_GUI=OFF` を付けずにビルドする。古いインストールを起動していないかは `cpymacs --version` または `./build/cpymacs --version` が **0.2.1** と表示することで確認できる。

## 継続する仕様・互換性

- バッファと Python API の位置は UTF-8 のバイト位置。0.2.0 以降の `get_text()` は元の CRLF を保持し、CRLF は二バイトとして数える。
- テーマは 21 色へ拡張し、スロット 20 にマウス選択背景を追加した。従来の 10 色・20 色のカスタムテーマも受け付ける。
- 基本 RGB は cyberpunk-theme 1.22 に合わせる。256 色表示は近似色で、フォントや言語解析の差があるため画面全体のピクセル一致は保証しない。
- GUI の外部からのテキスト・ローカルファイルドロップ、および同じバッファ内の選択移動・複製を維持する。異なるバッファへのドラッグと外部アプリへのドラッグ送出は未対応。
- 0.2.0 の性能改善と測定記録を保持した。長い行の表示桁キャッシュ、後方検索、入力バッチ、構文色キャッシュなどは継続する。`bench/*-comparison.json` の数値は 0.2.0 時点の測定で、0.2.1 では再測定していない。

## 参照

- [cyberpunk-theme.el の region / secondary-selection 定義](https://github.com/n3mo/cyberpunk-theme.el/blob/master/cyberpunk-theme.el)
- [PuTTY 設定マニュアル](https://the.earth.li/~sgtatham/putty/0.85/htmldoc/Chapter4.html): 4.6.12、4.11、4.13。
- [PuTTY の OSC 52 対応方針](https://www.chiark.greenend.org.uk/~sgtatham/putty/wishlist/): Non-wish list の osc52。
