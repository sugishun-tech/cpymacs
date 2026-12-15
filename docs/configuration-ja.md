# インデント設定と終了確認（0.2.6）

## Python設定ファイル

通常は `~/.config/cpymacs/init.py` を使う。`XDG_CONFIG_HOME` を設定している場合は、そのディレクトリの `cpymacs/init.py` を読み込む。別の設定を試す場合は `cpymacs --config /path/to/init.py file.py` で起動する。

最小の例は次のとおり。`api` は設定ファイルにあらかじめ用意されている。明示的に `from cpymacs import api` と書いてもよい。

```python
# ~/.config/cpymacs/init.py

# Python：1段を空白4個にする。
api.configure_mode("python-mode", indent_width=4, indent_tabs_mode=False)

# Cython：Pythonとは独立して設定できる。
api.configure_mode("cython-mode", indent_width=4, indent_tabs_mode=False)

# .js ファイルの自動判定は js2-mode。
api.configure_mode("js2-mode", indent_width=2, indent_tabs_mode=False)

# Go：1段を実際のタブ文字にする。表示幅と段の幅をそろえる。
api.configure_mode("go-mode", indent_width=4, tab_width=4, indent_tabs_mode=True)
```

設定はファイルを開いたとき、`M-x normal-mode`で再判定したとき、`M-x python-mode`などでモードを切り替えたときに適用する。現在のバッファが対象モードなら、`configure_mode`を呼んだ時点でも反映する。別の既存バッファにさかのぼって設定を適用する場合は、そのバッファでモードを再実行する。

設定だけで既存のファイル全体を変換することはない。既存のタブ、空白、貼り付けた本文は、そのまま保持する。

| 引数 | 意味 | 既定値 |
|---|---|---|
| `indent_width` | 1段のインデント幅。1〜64の整数 | 4 |
| `indent_tabs_mode` | `False`は空白、`True`はタブを使う | `False` |
| `tab_width` | タブの表示上の幅。1〜64の整数 | 4 |
| `auto_indent` | Enterで直前のインデントを引き継ぐか | Python／Cythonは`True`、それ以外は`False` |

省略した引数や`None`は既存の設定を変更しない。同じモードについて複数回呼ぶと、指定した項目だけを更新する。`python-ts-mode`は`python-mode`の別名なので、設定も共有する。

### タブと表示幅

Python／Cythonの候補は表示上の桁位置で計算する。空白方式ではその桁まで空白を生成する。タブ方式では完全なタブ幅を実際の`\t`で表し、括弧内の位置合わせなどで余りが出る場合だけ空白を使う。

1段をちょうど1個のタブにするには、`indent_width`と`tab_width`を同じ値にする。例えば、幅8のタブなら次の設定になる。

```python
api.configure_mode("python-mode", indent_tabs_mode=True,
                   indent_width=8, tab_width=8)
```

Python／Cython以外のTabは、空白方式なら`indent_width`個の空白、タブ方式なら1個のタブ文字をカーソル位置に挿入する。Enterで引き継ぐ既存インデントのバイト列は維持する。

### 対応するモード名

| 主な拡張子 | 自動選択されるモード |
|---|---|
| `.py`、`.pyw`、`.pyi` | `python-mode` |
| `.pyx`、`.pxd`、`.pxi` | `cython-mode` |
| `.html`、`.htm`、`.jsx`、`.tsx`、`.vue`、`.svelte`、`.twig`、PHPテンプレート | `web-mode` |
| `.css` | `css-mode` |
| `.scss`、`.less` | `web-mode` |
| `.js`、`.mjs`、`.cjs` | `js2-mode` |
| `.ts` | `typescript-mode` |
| `.php` | `php-mode` |
| `.j2`、`.jinja`、`.jinja2` | `jinja2-mode` |
| `.c`、`.h`、`.cpp`、`.cc` | `c-mode` |
| `.json` | `json-mode` |
| `.rs` | `rust-mode` |
| `.go` | `go-mode` |
| `.sh`、`.bash` | `sh-mode` |
| `.yaml`、`.yml` | `yaml-mode` |
| その他 | `fundamental-mode` |

`html-mode`、`mhtml-mode`、`js-mode`、`js-ts-mode`、`css-ts-mode`、`typescript-ts-mode`、`tsx-ts-mode`など、手動で選択するモードにも個別に設定できる。自動選択されるモード名と異なる別名に設定しても、自動では共有しない。例外は前述の`python-ts-mode`。

### 付属dotemacs設定を使う場合

```python
from cpymacs_plugins import dotemacs

dotemacs.install(api)

# 付属設定の既定値を必要な言語だけ上書きする。
api.configure_mode("web-mode", indent_width=4, indent_tabs_mode=False)
api.configure_mode("js2-mode", indent_width=2, indent_tabs_mode=False)
api.configure_mode("python-mode", indent_width=4, indent_tabs_mode=False)
```

明示した`configure_mode`が付属設定より優先される。`dotemacs.install(api)`の前に指定しても優先順位は同じ。付属設定を使い、明示設定をしなければ、従来どおりWeb系は空白2個、Python／Cythonとその他は空白4個になる。付属Web系Tabは数値引数にかかわらず1単位を挿入する既存動作も維持する。

`api.set_option("indent_width", 2)`などは現在のバッファだけの一時設定。言語ごとの設定を保持するには`configure_mode`を使う。

## Python／CythonのTab候補

1. その行で最初のTabを押すと、直前の文と現在の構文から推奨する位置へ行頭インデントを変更する。
2. 続けてTabを押すと、現在の候補より右にある次の候補へ進む。
3. 最も右の候補の次は、最も左の候補へ戻る。
4. 他の編集・移動を挟むと、次のTabは新たに推奨位置を選ぶ。

例えば、関数内の`if`の本文がすでにあり、その後の行で候補が0・4・8桁なら、通常の初回は8桁、その後は0 → 4 → 8と循環する。直前が`return`などなら、推奨位置を外側にする。

候補は単純な0・4・8・12……の無限増加ではなく、現在有効な外側ブロック、ブロックの本文、分岐の対応位置、括弧内の継続行の位置などから生成する。まだ本文がない`if`や`def`の直後では、その本文に必要な位置を優先する。`elif`、`else`、`except`、`finally`、`case`は対応する構造を参照する。

カーソルが行の途中にあっても、Python／CythonのTabは行頭を変更し、コード途中へ空白を挿入しない。連続するTabのために候補と直前までの解析状態を再利用する。各変更はUndoで戻せる。

文字列・コメント内のコロン、辞書やスライスのコロンをブロック開始と混同しない。三重引用符など、前の行から続いている文字列の中では、内容を変えないためTabで再インデントしない。貼り付けではこの処理を呼ばない。

これは編集中の不完全なコードも扱う字句・構造解析であり、Python／Cythonコンパイラの完全な構文検査ではない。括弧内では、設定幅による継続位置に加え、要素や開始括弧にそろえる桁も候補になる。

## 未保存ファイルを閉じるとき

確認文と選択肢はGNU Emacs 30.1の通常の端末設定（`use-short-answers`が無効）を基準にする。

### エディタを終了する：C-x C-c

未保存バッファごとに次の確認を出す。

```text
Save file /path/to/file.py? (y, n, !, ., q, C-r, C-f, d or C-h)
```

| キー | 動作 |
|---|---|
| `y`、Space | このバッファを保存して次へ |
| `n`、Backspace／DEL | このバッファを保存せず次へ |
| `!` | 残りをすべて保存 |
| `.` | このバッファを保存し、それ以降の保存確認を打ち切る |
| `q`、Enter | 残りの保存確認を打ち切る |
| `C-r` | 対象バッファを確認する |
| `C-f` | 対象バッファへ移動し、終了を取り消す |
| `d` | ディスク上のファイルとの差分を表示する |
| `C-h`、`?` | 選択肢の説明を表示する |
| `C-g` | 終了操作を取り消す |

`C-r`、`d`、`C-h`は別の表示領域に確認内容を出し、保存の質問をそのまま維持する。表示後すぐに`y`や`n`などで回答できる。

`n`や`q`で保存しなかったバッファが残っていれば、次に確認する。

```text
Modified buffers exist; exit anyway? (yes or no)
```

破棄して終了するには`yes`と入力してEnter。編集を続けるには`no`と入力してEnter、または`C-g`。`y`一文字では破棄しない。保存に失敗した場合も終了しない。

ファイル名を持たない未保存バッファは`Save buffer NAME? ...`と確認し、保存を選ぶとファイル名を入力する。cpymacsは従来の保護動作を維持し、Emacsの通常の`*scratch*`とは異なり、名前のない変更済みバッファも確認対象にする。

`C-x s`は同じ選択肢で保存だけを確認し、エディタを終了しない。

### バッファを閉じる：C-x k

閉じる名前を指定した後、変更済みなら次の確認を出す。

```text
Buffer NAME modified; kill anyway? (yes/no/save and then kill)
```

`yes`は保存せず閉じる、`no`は取り消す、`save and then kill`は保存してから閉じる。いずれも入力後にEnterで確定する。Tabで回答を補完でき、`C-g`で取り消せる。未保存の新規バッファを保存する場合は、続けてファイル名を入力する。

GNU Emacs 30.1の補完動作に合わせ、`y`／`n`／`s`を入力してEnterでもそれぞれの回答になる。何も入力せずEnterを押した場合は、保存してから閉じる。これは前項の終了時の最終確認とは異なり、そちらは完全な`yes`／`no`を必要とする。

## 既存の貼り付け動作

bracketed paste／F8捕捉／キルリングからの貼り付けには、Tab候補選択も自動インデントも適用しない。空白・タブ・空行を保持する。端末貼り付けの改行は標準で編集先の形式にそろえる。`CPYMACS_PASTE_EOL=literal` で起動すると端末から届いた CR・LF・CRLF を保持する。詳細は`FIXES-ja.md`を参照。


## 画面分割と端末サイズ（0.2.7）

`C-x 2`はカーソルのある画面を上下に、`C-x 3`は左右に半分ずつ分割する。続けて押しても選択中の画面だけが対象になる。上下と左右を混ぜられる。セル数が奇数なら、元の画面に余り1セルを割り当てる。

`C-x o`は配置の順に画面を巡回する。`C-x 0`は選択画面を削除し、その領域を同じ親の直前の画面へ渡す。直前がなければ直後へ渡す。離れた画面の境界は変えない。`C-x 1`は選択画面だけを残す。画面の削除でバッファや未保存の内容は削除されない。

左右の本文境界には区切り線を表示する。区切り線は本文の文字やマウス選択範囲には含まれない。ページ送りと`C-l`の中央寄せは、その画面の本文の高さを使う。

最大8画面。通常の画面は幅12セル・高さ3行以上で、これ以上分割できない場合は現在の配置を維持して通知する。端末を小さくして配置が収まらなくなった場合は選択画面だけを表示し、広げると元の分割構成へ戻る。1行の端末ではミニバッファだけ、2行では本文1行とミニバッファを表示する。描画量の既存上限200行・500列は維持し、それを超える端末は左上の範囲へ安全に制限する。

通常の端末入力に加え、CSI-u／xterm modifyOtherKeysのCtrlキー表現を扱う。キーを離した通知で`C-x`の途中状態を取り消さない。これらの拡張方式を端末へ強制的に有効化することはない。

削除後の選択先は領域を引き受けた隣接画面になる。Emacsの既定値である「最近使った画面」の選択履歴までは再現していない。配置の座標比較と検証条件は[修正・検証記録](review-0.2.7.md)を参照。


## 0.2.9 の安全機構

高速モードがデフォルト。`--safety`または`CPYMACS_MODE=safety`でセーフティモードを選ぶと、保存前の特殊文字・改行検査、3世代バックアップ、未保存の回復コピーが有効になる。`--fast`は環境変数より優先して高速モードを選ぶ。`safety-check`、`safety-next`、`safety-approve`、`recovery-checkpoint`の操作と環境変数は [安全機構の説明](safety-ja.md) を参照。保存を止めた文字を自動で削除することはない。
