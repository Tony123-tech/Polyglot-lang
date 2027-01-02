<!-- md-i18n-meta: source=README.md lang=ja sha=15061f0b4a02 -->
# polyglot-lang

<!-- md-i18n-switcher: begin -->
[English](README.md) · [繁體中文](README.zh-Hant.md) · [简体中文](README.zh-Hans.md) · [日本語](README.ja.md)
<!-- md-i18n-switcher: end -->

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Tests](https://img.shields.io/badge/tests-6534%20passing-brightgreen)
![Backends](https://img.shields.io/badge/backends-6-informational)
![License](https://img.shields.io/badge/license-MIT-green)

**小さく型付きで、メモリ検査のあるライブラリを 1 つ書く——そして今使っている
runtime から呼ぶ。Python、C99、Zig は外へ出る扉であって、移住先ではありません。
Rust ツールチェーンも `Cargo.toml` もビルド手順も要りません。**

## スター履歴

[![Star History Chart](https://api.star-history.com/chart?repos=tony123-tech/polyglot-lang&type=date&legend=top-left)](https://www.star-history.com/?repos=tony123-tech%2Fpolyglot-lang&type=date&legend=top-left)

## クイックスタート

```sh
pip install polyglot-lang
polyglot new myapp
cd myapp && polyglot run main.poly     # hello / 2 words / fib(20) = 6765
```

初めての方は[5分ツアー](docs/tour.md)へ——print、if let、イテレータ、GUI を 1 ステップ 1 ファイルで。

`polyglot run` に必要なのは Python 3.10 以降だけで、他は何もいりません。
`polyglot build` は追加で `cargo` と `rustc` を必要とします。どちらも無ければ
飛ばしてください。

**向いている人:** 共有ロジックに安全な置き場所が欲しい開発者——明示的な型、
`None` や例外の代わりに `Option`/`Result`、予測できる整数幅——アプリ全体を
別言語へ移したくない人。

**（まだ）向いていない人:** 今日から大規模な本番サービスを出すチーム。言語は
若く、標準ライブラリは小さく、ネイティブの話はまだ固まっていません。今月中に
本番水準の成熟度が必要なら、CPython、Numba、Polars を使ってください。

> **Before:** ロジックは Python にあり、C が必要になると Rust で書き直す。
> **After:** `math.poly` を一度書く。`polyglot export --backends python,c99
> --run` が `math.py` と `math.c`／`math.h` を書き、C をコンパイルして実行する。
> 両方の呼び出し元が同じライブラリを使う。

## 今のスタックから呼べるライブラリ

共有ロジックは一度だけ書く。runtime、ツール、エコシステムはそのまま残す：

```polyglot
// examples/ffi/math.poly
pub fn add(a: i64, b: i64) -> i64 {
    a + b
}
```

`pub fn` がエクスポート面です。どの型が境界を越えられるかは
[docs/ffi.md](docs/ffi.md) に書かれ、
`polyglot export examples/ffi/math.poly --out-dir build/ffi` が `math.py`、
`math.c`／`math.h`、`math.zig` を書き出します。`polyglot build
examples/ffi/math.poly --all` なら一コマンドで全部です。Python モジュールは
テストで import して実際に呼び出し、C ソースはテストでコンパイル**して実行**
します。CLI では `polyglot export ... --backends c99 --run` が同じことをします。
C99 ヘッダはスカラー、`String`、`Vec<i64>`、`Option<i64>`、`Option<usize>`、
`Result<i64, i64>`、`Result<i64, String>`、スカラー欄だけの `#[repr(C)]`
struct を運びます。能力のマトリクス——Python は契約の型をすべて運び、Zig は
ソースだけでこの VM に toolchain がない——は `docs/ffi.md` にあり、このページは
exporter が実際に書くものだけを主張します。

## 何が違うのか

- **所有権は拒否し、しかも一度だけ。** `E009` が use-after-move、二重 drop、
  借用とムーブの衝突を捕まえます。判定はどのバックエンドが走る前でも同じ共有
  パスで一度だけ行われるので、Python とネイティブのバックエンドが同じプログラ
  ムについて違うことを言うことはありません。
- **6 つのバックエンド、1 つの CLI。** Python はツールチェーン無しでどこでも
  動きます。ネイティブは PyO3 拡張へコンパイルします。WASM、Zig、C99 は自分で
  有効にする研究モードで、その限界は「対応」の一言で流さず文書に書いてあります。
- **言語の境界も主張ではなくテストで示す。** スカラー `&mut` の呼び出し元への
  書き戻し、ネストした struct pattern と or-pattern guard、`fn(A) -> R` の引数と
  ローカル値、`std::cmp` の 2 値比較、UTF-8 バイト長の `len` は、対応を主張する
  レーンで実際に動きます。list/dictionary comprehension も Python と native で
  テスト済みの iterator chain に lower されます。レーン別の表と拒否一覧は
  [docs/language-edges.md](docs/language-edges.md) にあります。
  [docs/language-edges.md](docs/language-edges.md) にあります。
- **print は言語の一部。** `print(1, "hello", true)`、
  `print(1, 2, 3, sep = " | ", end = "!")`、`print("x = {x}")`、
  `print("sum = {a + b}")`、stderr 向けの `eprint`、構造表示の
  `print_debug` はすべて組み込み呼び出し形式で、バックエンドが推測する helper
  ではありません。`std:fmt` の `Display` / `Debug` で独自表示を提供でき、
  `try_print` / `try_eprint` は `Result<(), IOError>` を返して書き込み失敗を
  扱えます。引数は借用されるため同じ値を二度印刷でき、末尾に改行がない出力は
  終了前に flush されます。Python、native、c99、wasm は bool、浮動小数、共通の
  スカラー部分集合で一致します。詳細は [SPECIFICATION.md](SPECIFICATION.md) 8.27。
- **下に toolkit を持たない GUI スタック。** `std:gui` は opt-in です。
  packed-ARGB のソフトウェアラスタ、埋め込み 8x8 ビットマップフォントと
  外部 `.fnt`/XBM/BDF フォントローダ、
  panel/label/button/text-box のツリー、column/grid レイアウト、ドラッグ、
  tween アニメーション、グラデーション、ヒットテスト、フォーカス、キー配送、
  PPM キャプチャ。`polyglot window` は C presenter 経由で実際の X11 ウィンドウを開きま
  す。Win32 と Cocoa の presenter は各 OS 用のソースです。詳細は
  [docs/std-gui.md](docs/std-gui.md)。
- **意味のあるレイアウト属性と本物の C ABI。** `#[repr(C)]` と `#[repr(packed)]`
  は Rust、C99、Zig で宣言順を選びます。`union` は 1 つのストレージに複数の
  スカラー視点を与えます。`#[no_mangle]` と `extern "C"` は実際の C シンボルを
  公開・取り込み、テストが `nm -D` と 2 つ目の翻訳単位でそれを守っています。
  Python は dict の意味論を保ち、WASM はモデル化できないものを拒否し、
  `#[repr(transparent)]` はどちらのネイティブバックエンドが出力する前にも検証
  されます。
- **借りてきた設計に、正直なラベル。** Gleam 風の全 ADT、Elixir/OTP 風の
  actor、Mojo 風の値意味論は純 Python でモデル化・テストされています。本物の
  Gleam、Mojo、MLIR ツールチェーンは呼ばず、文書にもそう書いてあります。
- **やっていないことを認める仕様。** 第 13 節はロードマップと明記され、WASM
  バックエンドは「計算専用」と呼ばれ、10.58 はバックエンドの等価性がどこで止ま
  るかを述べています。
- **既定は英語、要求に応じて 8 つのカタログ。** 診断ブロックと `explain` は
  既定で英語を出します。`--lang zh-Hant`（または `zh-Hans`、`ja`、`es`、`ru`、
  `hi`、`yue`）で切り替わり、翻訳された枠の下にコンパイラ自身の文がそのまま
  残ります。
- 型はコンパイル時に検査されます。バインディングは `let mut` と書かない限り
  不変です。安定コード `E001`、`E002`、`E003`、`E004`、`E005`、`E006`、`E007`、`E008`、`E009`、`E010`、`E011`、`E012`、`E013`、`E014`、`E015`、`E016`、`E017`、`E018`、`E019` には修正ヒントが付き
  （`polyglot explain E001`）、LSP も同じ診断を配信します。FFI の
  `FFI001`-`FFI005` はエクスポート面の指摘で、実行時エラーではありません。

> **正直な限界を、最初に**
> Python `3.10`+ のみ。古いインタプリタにはあの構文が無いため ·
> Python バックエンドの再帰 `fib` は CPython よりおよそ 15 倍遅い ·
> WASM は `i64`/`bool` の計算専用 · Zig の添字は検査されず、範囲外の読み取りは
> 未定義動作 · 研究面は Tier 1 等価契約の外にある。各限界がなぜあるのか、
> Python の下限を何が引き上げるのかは
> [docs/compatibility_plan.md](docs/compatibility_plan.md) に、*tier*、*parity*、
> *bounded NLL* といった用語の定義は
> [docs/glossary.md](docs/glossary.md) にあります。

## 次に読む場所

- [SECURITY.md](SECURITY.md) —— 何かを採用する前に読んでください。脅威モデル、
  既知の不完全さ（有界の借用検査、保守的な停止証明、バックエンドの幅）、
  ホスト言語の漏れ、そして内蔵サンドボックスが隔離境界ではない理由。
- [GUIDE.md](GUIDE.md) —— 最初のファイルから所有権までの段階的なチュートリアル。
- [SPECIFICATION.md](SPECIFICATION.md) —— 言語仕様。
- [docs/cli.md](docs/cli.md) —— すべてのコマンド、そのフラグ、検証コマンド。
- [docs/autofix-bot.md](docs/autofix-bot.md) — 厳格な pylint 監査と、保守的で AST 検証済みの修正ツール。触れないパスの一覧も含む。
- [docs/backends.md](docs/backends.md) —— バックエンドの階層、等価表、Zig/C99
  のサブセット、プラットフォーム境界、既知の制限。
- [docs/generators.md](docs/generators.md) —— `yield`/`resume`/`send`、`yield from`、4 つのレーンのランタイム、tuple 要素の境界。
- [docs/architecture-boundaries.md](docs/architecture-boundaries.md) —— core が
  どこで終わり実験フレームワークがどこから始まるか、本当の分割が取る順序、
  そして `make boundaries` が守る import 規則。
- [docs/r2/](docs/r2/README.md) —— コードより先に書かれた Round 2 の提案:
  computation expressions（実装済み、SPEC 15）、structural conformance、
  lazy streams、`#[tracing]`。
- [docs/round1/](docs/round1/README.md) —— Round 1 の 5 つの人間工学スライス、実装状況、バックエンドごとの境界、唯一未解決の zig ギャップ。
- [docs/triage.md](docs/triage.md) —— ラベルの分類と、ラベルより大事な 4 つの
  ルール。
- [docs/antibug/rules.md](docs/antibug/rules.md) —— 100 条の防バグルール。各条は
  `auto`（`make antibug` が強制）か `review`（レビュアーが判断）と示され、
  どれもこのプロジェクトが実際に犯した間違いに結び付いています。
- [docs/bug-records.md](docs/bug-records.md) —— すべての `NOTES.md` の欠陥の
  隣に置かれる `<!-- BUG: id -->` ブロック、`make bug-index` が検証するもの、
  そして `tools/corner_cases.py` が各ブロックを「それを捕まえられたはずの
  ケース」に展開する仕組み（`make corner-cases`）。
- [bench/README.md](bench/README.md) —— 4 つのベンチマーク作業負荷、それぞれが
  測るもの、そしてなぜ checksum が計時より大事なのか。
- [docs/error-codes.md](docs/error-codes.md) —— `E001`–`E019` と意味、SPEC 条項。
- [docs/spec-16-region-gc.md](docs/spec-16-region-gc.md) —— 実験的な Region-GC
  モデル: 2 つのリージョン、1 つの配置規則、拒否すべき反例、そしてコレクタが
  存在する前にそれらを守る `E018` 検査。
- [docs/cheatsheet.md](docs/cheatsheet.md) —— エディタの隣に置く 1 ページ。
- [examples/README.md](examples/README.md) —— テストの隣にある実行可能な例。
- [NOTES.md](NOTES.md) —— 設計判断、バッチごとの履歴、バグの教訓（隔離レベル
  と `X-Trusted-Token` の Security 節を含む）。

初めての方は[5分ツアー](docs/tour.md)から始め、その後 [GUIDE.md](GUIDE.md) を読んで
ください。

**現在のテスト状況:** 6534 passed, 5 skipped, 874 deselected
（`pytest -q`、収集 7431 件のうち 6557 件を実行、ほかに 3 件が `xfail`。2026-12-30 の
`5120e25` で
8 コア VM、`-n auto` で 33 分、`cargo` は `PATH` から見つかる。
このツリーでは 6557 件のうち 15 件が失敗し、SPEC 12.1 の known reds に列挙しています
（13 件は Zig lane と native `std:path/time`、1 件は fuzz ゲート、1 件は
`docs/skipped-items.md` に記録した `defer` の順序差）。badge は合格数のみを示し、ゲートが緑であるとは主張しません）。バグ記録から生成された 63 件のケースも含まれています:
バグが開いている間は `xfail` として走り、修正後は通ります。R1/R2 の面を
探ったときに見つかった 6 件の記録は、ルールが実装された今は
`tests/test_probe_regressions.py` で通常のテストとして走ります。
slow lane は 750 件を選び、`PATH` に cargo がある VM は 742 passed,
5734 deselected、5 skipped と報告しましたが、うち 3 件は native（cargo + pyo3）の欠落で、NOTES に未修正として記録しています
——rustc 1.97 がメッセージの文言を変え、2 件は VM に入れていない wasm
ランタイムを必要とします。プラットフォーム限定の JIT（`-m jit`）とホスト依存
（`-m integration`）のスイートは既定で deselected となり、それぞれのジョブで
実行されます。

MIT ライセンス —— [LICENSE](LICENSE) を参照。
