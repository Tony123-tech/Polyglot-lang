<!-- md-i18n-meta: source=README.md lang=zh-Hant sha=15061f0b4a02 -->
# polyglot-lang

<!-- md-i18n-switcher: begin -->
[English](README.md) · [繁體中文](README.zh-Hant.md) · [简体中文](README.zh-Hans.md) · [日本語](README.ja.md)
<!-- md-i18n-switcher: end -->

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Tests](https://img.shields.io/badge/tests-6534%20passing-brightgreen)
![Backends](https://img.shields.io/badge/backends-6-informational)
![License](https://img.shields.io/badge/license-MIT-green)

## 星星歷史

[![Star History Chart](https://api.star-history.com/chart?repos=tony123-tech/polyglot-lang&type=date&legend=top-left)](https://www.star-history.com/?repos=tony123-tech%2Fpolyglot-lang&type=date&legend=top-left)

**寫一個細少、有型別、有記憶體檢查嘅函式庫——然後喺你原本嘅 runtime 呼叫佢。
Python、C99 同 Zig 係走出去嘅門，唔係要你搬過去嘅目的地；唔需要 Rust 工具鏈、
唔需要 `Cargo.toml`、唔需要構建步驟。**

## 快速開始

```sh
pip install polyglot-lang
polyglot new myapp
cd myapp && polyglot run main.poly     # hello / 2 words / fib(20) = 6765
```

第一次用？由[五分鐘導覽](docs/tour.md)開始——print、if let、迭代器同 GUI，每步一個檔案。

`polyglot run` 只需要 Python 3.10 或以上，其他乜都唔要。`polyglot build` 另外
需要 `cargo` 同 `rustc`；兩樣都冇就跳過佢。

**啱邊啲人：** 想為共用邏輯留一個安全落腳點——明確型別、用 `Option`/`Result`
代替 `None` 同例外、整數寬度可預期——又唔想將成個應用搬去另一門語言嘅開發者。

**暫時唔啱邊啲人：** 今日就要上大型生產服務嘅團隊。語言仍然年輕、標準庫仍然細、
原生故事仲未定形。今個月就要生產級成熟度，請用 CPython、Numba 或 Polars。

> **之前：** 邏輯住喺 Python，C 要用就再改寫一次去 Rust。
> **之後：** 寫一次 `math.poly`；`polyglot export --backends python,c99 --run`
> 寫出 `math.py` 同 `math.c`／`math.h`，編譯 C 再執行。兩邊都 call 同一個庫。

## 喺你原本嘅技術棧呼叫佢

共用邏輯寫一次；runtime、工具鏈同生態照舊保留：

```polyglot
// examples/ffi/math.poly
pub fn add(a: i64, b: i64) -> i64 {
    a + b
}
```

`pub fn` 就係匯出面。邊啲型別可以過界寫咗喺 [docs/ffi.md](docs/ffi.md)，而
`polyglot export examples/ffi/math.poly --out-dir build/ffi` 會寫出
`math.py`、`math.c`／`math.h` 同 `math.zig`；`polyglot build
examples/ffi/math.poly --all` 一個指令做齊。Python 模組喺測試裡 import 並
真正 call；C 源碼喺測試裡編譯**並執行**，CLI 用 `polyglot export ... --backends
c99 --run` 做同一件事。C99 標頭帶純量、`String`、`Vec<i64>`、`Option<i64>`、
`Option<usize>`、`Result<i64, i64>`、`Result<i64, String>`，同埋欄位係純量嘅
`#[repr(C)]` struct。能力矩陣——Python 帶齊合約型別，Zig 係源碼但呢部機冇
toolchain——寫喺 `docs/ffi.md`，所以呢頁只聲稱 exporter 真係寫得出嘅嘢。

## 佢有咩唔同

- **所有權會拒收，而且只拒一次。** `E009` 抓 use-after-move、雙重 drop 同
  borrow 對 move 嘅衝突。判斷喺任何後端跑之前、由同一條共用 pass 做一次，所以
  Python 同原生後端唔可能對同一段程式有兩種講法。
- **六個後端，一個 CLI。** Python 冇工具鏈都跑得；原生編譯成 PyO3 擴充；WASM、
  Zig 同 C99 係要自己開嘅研究模式，佢哋嘅限制係寫落文件，唔係用一句「支援」帶過。
- **語言邊界有測試，唔係口講。** 標量 `&mut` 寫回 caller、嵌套 struct pattern
  同 or-pattern guard、`fn(A) -> R` 做參數同 local、`std::cmp` 兩值比較、UTF-8
  byte `len`，喺有聲稱嘅 lane 上面真係跑；list/dictionary comprehension 亦喺
  Python 同 native 上面 lower 成有測試嘅 iterator chain。逐 lane 矩陣同拒絕清單喺
  [docs/language-edges.md](docs/language-edges.md)。
  [docs/language-edges.md](docs/language-edges.md)。
- **print 係語言嘅一部分。** `print(1, "hello", true)`、
  `print(1, 2, 3, sep = " | ", end = "!")`、`print("x = {x}")`、
  `print("sum = {a + b}")`、寫去 stderr 嘅 `eprint`，同埋睇結構嘅
  `print_debug`，都係內建呼叫形式，唔係後端自己估嘅 helper。`std:fmt` 嘅
  `Display` / `Debug` 提供自訂輸出；`try_print` / `try_eprint` 回傳
  `Result<(), IOError>`，可處理寫入失敗。參數以借用方式傳入，所以同一個值印兩次
  合法；結尾冇換行嘅輸出會喺離開程式前 flush。Python、native、c99 同 wasm 對
  布林、浮點同共同標量子集輸出一致。見 [SPECIFICATION.md](SPECIFICATION.md) 8.27。
- **冇 toolkit 喺底層嘅 GUI stack。** `std:gui` 係 opt-in：packed-ARGB 軟件
  raster、內嵌 8x8 bitmap 字型與外部 `.fnt`/XBM/BDF 字型載入器、panel/label/button/text-box 樹，連 column/grid
  排版、拖曳手勢、tween 動畫、漸變、hit testing、focus、鍵盤路由同 PPM 截圖。`polyglot window` 經 C presenter 開真 X11 窗口；Win32
  同 Cocoa presenter 係為各自平台準備嘅源碼。見 [docs/std-gui.md](docs/std-gui.md)。
- **有真意義嘅 layout 屬性同真 C ABI。** `#[repr(C)]` 同 `#[repr(packed)]` 喺
  Rust、C99 同 Zig 上揀宣告次序；`union` 一份儲存幾種標量檢視；`#[no_mangle]`
  同 `extern "C"` 匯出同匯入真正嘅 C 符號，測試用 `nm -D` 加第二個翻譯單元把住
  呢點。Python 保留 dict 語義，WASM 拒絕佢建模不了嘅嘢，`#[repr(transparent)]`
  喺任何原生後端輸出之前先驗證。
- **借鑑設計，但老實標籤。** Gleam 式全 ADT、Elixir/OTP 式 actor、Mojo 式值語義
  都喺純 Python 入面建模同測試。佢哋唔會叫真嘅 Gleam、Mojo 或 MLIR 工具鏈，文件
  有寫明。
- **規格會承認自己未做嘅嘢。** 第 13 節標明係路線圖，WASM 後端叫「只做計算」，
  10.58 寫明後端對等性喺邊度停。
- **預設英文，八個目錄隨傳隨到。** 診斷區塊同 `explain` 預設印英文；`--lang
  zh-Hant`（或 `zh-Hans`、`ja`、`es`、`ru`、`hi`、`yue`）切換佢哋，翻譯框下面
  仍然逐字保留編譯器自己嗰句。
- 型別喺編譯期檢查；綁定除非你寫 `let mut`，否則不可變。穩定碼 `E001`、`E002`、`E003`、`E004`、`E005`、`E006`、`E007`、`E008`、`E009`、`E010`、`E011`、`E012`、`E013`、`E014`、`E015`、`E016`、`E017`、`E018`、`E019`
  各帶修正提示（`polyglot explain E001`），LSP 發佈同一套診斷。FFI 檢查
  `FFI001`-`FFI005` 係匯出介面嘅發現，唔係執行期錯誤。

> **老實講嘅限制，擺喺最前**
> 只支援 Python `3.10`+，因為更舊嘅解釋器未有嗰啲語法 ·
> Python 後端跑遞歸 `fib` 比 CPython 慢大約 15 倍 ·
> WASM 係 `i64`/`bool` 只做計算 · Zig 索引唔做檢查，越界讀係未定義行為 ·
> 研究面唔喺 Tier 1 對等契約之內。每個限制為何存在、乜嘢可以拉高 Python 下限，
> 喺 [docs/compatibility_plan.md](docs/compatibility_plan.md)；*tier*、*parity*
> 同 *bounded NLL* 等名詞嘅定義喺 [docs/glossary.md](docs/glossary.md)。

## 接住讀邊度

- [SECURITY.md](SECURITY.md) —— 採用任何嘢之前先讀：威脅模型、已知不完整處
  （有界借用檢查、保守終止證明、後端寬度）、宿主語言洩漏，同埋為何內建沙箱
  唔係隔離邊界。
- [GUIDE.md](GUIDE.md) —— 由第一個檔到所有權，逐步教學。
- [SPECIFICATION.md](SPECIFICATION.md) —— 語言規格。
- [docs/cli.md](docs/cli.md) —— 每個指令、佢嘅旗標，同驗證指令。
- [docs/autofix-bot.md](docs/autofix-bot.md) —— 嚴格 pylint 稽核與保守、經 AST 驗證嘅修補器，同埋所有佢拒絕改動嘅路徑。
- [docs/backends.md](docs/backends.md) —— 後端層級、對等表、Zig/C99 子集、
  平台邊界、已知限制。
- [docs/generators.md](docs/generators.md) —— `yield`/`resume`/`send`、`yield from`、四條 lane 嘅 runtime，同 tuple 元素邊界。
- [docs/architecture-boundaries.md](docs/architecture-boundaries.md) —— core 喺
  邊度結束、實驗框架喺邊度開始、真拆分會按乜次序做，同 `make boundaries` 把住
  嘅 import 規則。
- [docs/r2/](docs/r2/README.md) —— Round 2 提案，寫喺寫程式之前：computation
  expressions（已落地，SPEC 15）、structural conformance、lazy streams 同
  `#[tracing]`。
- [docs/round1/](docs/round1/README.md) —— 五個 Round 1 人體工學切片，已落地狀態、各後端邊界同唯一未收嘅 zig 缺口。
- [docs/triage.md](docs/triage.md) —— 標籤分類法，同四條比標籤更緊要嘅規則。
- [docs/antibug/rules.md](docs/antibug/rules.md) —— 100 條防 bug 規則，每條標明
  `auto`（由 `make antibug` 強制）或 `review`（由審查者判斷），每條都綁住一個
  本專案真係犯過嘅錯。
- [docs/bug-records.md](docs/bug-records.md) —— 同每個 `NOTES.md` 缺陷並排嘅
  `<!-- BUG: id -->` 區塊、`make bug-index` 驗證啲乜，同 `tools/corner_cases.py`
  點樣把每個區塊展開成本來可以捉到佢嘅案例（`make corner-cases`）。
- [bench/README.md](bench/README.md) —— 四個 benchmark 工作負載、各自量啲乜，
  同為何 checksum 比計時更重要。
- [docs/error-codes.md](docs/error-codes.md) —— `E001`–`E019`，附含義同 SPEC 條款。
- [docs/spec-16-region-gc.md](docs/spec-16-region-gc.md) —— 實驗性 Region-GC
  模型：兩個 region、一條放置規則、佢必須拒絕嘅反例，同喺 collector 出現之前
  把住呢啲規則嘅 `E018` 檢查。
- [docs/cheatsheet.md](docs/cheatsheet.md) —— 一頁紙，擺喺編輯器旁邊。
- [examples/README.md](examples/README.md) —— 同測試並排嘅可跑範例。
- [NOTES.md](NOTES.md) —— 設計決定、逐批歷史同 bug 教訓（包括隔離層級同
  `X-Trusted-Token` 嘅 Security 一節）。

初到？先睇[五分鐘導覽](docs/tour.md)，再讀 [GUIDE.md](GUIDE.md) 走更長的路。

**目前測試狀態：** 6534 passed, 5 skipped, 874 deselected
（`pytest -q`，收集到 7431 個之中跑 6557 個，另外 3 個 `xfail`；2026-12-30 喺
`5120e25` 一次全量跑，
8 核 VM 上 `-n auto` 用咗三十三分鐘，`cargo` 喺 `PATH` 搵到。
嗰棵樹 6557 個入面有 15 個失敗，逐條列在 SPEC 12.1 嘅 known reds：
13 個喺 Zig lane 同 native `std:path/time`，1 個喺 fuzz 閘，1 個係
`docs/skipped-items.md` 記住嘅 `defer` 次序差異——所以 badge 只寫 pass 數，唔當閘係綠）。由 bug 記錄
生成嘅 63 個案例已計在內：bug 開住嗰陣佢哋跑成 `xfail`，修好之後就過；探測
R1/R2 面時搵到嘅六條記錄，規則落地之後喺 `tests/test_probe_regressions.py`
跑成普通測試。Slow lane 揀 750 個案例；VM 上 `PATH` 有 cargo
嗰次報 742 passed, 5734 deselected、5 skipped，其中三個案例係 native（cargo + pyo3）嘅缺口，記錄在 NOTES 未修——rustc
1.97 改咗一則訊息嘅措辭，另外兩個要一個 VM 冇裝嘅 wasm runtime。
只限平台嘅 JIT（`-m jit`）同靠宿主嘅（`-m integration`）套件預設 deselected，
喺各自嘅 job 跑。

MIT 授權 —— 見 [LICENSE](LICENSE)。
