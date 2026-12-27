<!-- md-i18n-meta: source=CONTRIBUTING.md lang=zh-Hant sha=7a9452916ff3 -->
# 為 polyglot-lang 貢獻

<!-- md-i18n-switcher: begin -->
[English](CONTRIBUTING.md) · [繁體中文](CONTRIBUTING.zh-Hant.md)
<!-- md-i18n-switcher: end -->

多謝你有興趣。本文講清楚點樣裝好專案、點樣跑測試、點樣交改動。

## 快速開始（新貢獻者）

十零分鐘、未讀落去嘅人可以睇呢段；每一步嘅長版本喺下面。

1. Fork 個倉庫，然後由 `main` 開分支：
   `git switch -c fix/<short-name>`。
2. 裝一次：
   `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`
   （Python 3.10 或以上——見下）。
3. 做改動。行為有變就喺同一個 commit 加測試；冇覆蓋測試嘅修復要喺
   `NOTES.md` 講明。
4. 跑快速門禁：`make core`——前端、分析、診斷同 CLI，唔需要 Rust 或 Zig
   工具鏈，大約二十秒。
5. 推之前跑全量門禁：`make check`——format、ruff、docs-sync、跨後端診斷
   對等、`pylint -E` 同 skip 門禁。Pull request 預期要過佢。
6. 按 [COMMIT_GUIDE.md](COMMIT_GUIDE.md) 嘅格式提交，逐個路徑明確 stage
   （`git add compiler/core/lexer.py tests/test_frontend_lexing.py`），
   永遠唔好用 `git add .` 或 `git add -A`。
7. 開 pull request。講清楚改咗乜、為何、你跑咗邊個門禁。如果掂到 SPEC 條款，
   講明係邊一條。

下面係呢七步嘅長版本。

## 專案結構

pipeline 圖同各層職責見 [docs/architecture.md](docs/architecture.md)。簡述：

- `compiler/core/` —— `lexer.py`、`parser.py`、`ast_nodes.py`，共用前端。
- `compiler/core/include_expander.py` —— `include!` 展開同 include 診斷；
  `compiler/analysis/` 放 `monomorph.py`、`termination.py`、`struct_order.py`、
  `match_diagnostics.py`。
- `backends/python/` —— AST 到 Python 嘅翻譯器同 runtime。
- `backends/rust/` —— Rust/PyO3 codegen、async reactor runtime，同 Cargo
  構建驅動。
- `backends/wasm/` —— 實驗性、只做計算嘅 WebAssembly 文本後端。
- `zig/` —— 實驗性 Zig 後端（`backend.py` 做 codegen/構建/載入、
  `features.py` 做飽和算術同位寬界限、`lowering.py` 係 Python 兜底）。
- `api/cli.py` —— `polyglot` 命令列介面。
- `api/lsp.py` —— stdio 語言伺服器。
- `tests/` —— pytest 套件，包括原生同 slow 測試。
- `docs/` —— 架構筆記同文件索引。
- `tools/` —— 開發者檢查、補全同輔助腳本。

## 開發環境

    git clone https://github.com/Tony123-tech/Polyglot-lang.git
    cd Polyglot-lang
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -e ".[dev]"

需要 Python 3.10 或以上。原生後端另外需要 Rust 工具鏈：

    rustc --version
    cargo --version

版本釘喺 `rust-toolchain.toml`（1.97.1），rustup 會喺呢個目錄入面自動裝佢。
唔好隨便升級過去：有兩個原生測試斷言 rustc 自己嘅診斷措辭，較新嘅編譯器
改咗措辭，會令套件變紅，而原因同你嘅改動完全無關。

實驗性 WASM 後端要裝可選嘅 `wasm` extra：

    pip install -e ".[dev,wasm]"

實驗性 Zig 後端要 `PATH` 上有 `zig`：

    zig version

CI 裝 0.17.1，呢個後端就係對住呢個版本驗證嘅；其他 Zig 版本可能拒收生成
嘅源碼。冇工具鏈嗰陣 Zig 測試會 skip，佢哋唔屬於 Python/原生對等套件嘅
必要部分。

## 跑測試

    pytest -q
    pytest -q -n auto
    pytest -q -m "slow and not jit and not integration"
    python tools/check_skips.py       # full fast suite + skip allowlist
    pytest -q -m jit                  # macOS Apple Silicon only
    pytest -q -m integration          # needs sibling checkouts
    pytest -q tests/test_m3_collections.py
    pytest -q tests/test_zig_backend.py

預設嗰次會 deselected 只限平台嘅 `jit` 套件同要外部 checkout 嘅
`integration` 套件，所以結尾係 `0 skipped`。推之前跑
`python tools/check_skips.py`：佢跑預設套件，只要有測試 skip 而
`tools/expected-skips.json` 冇經審核嘅條目就失敗（確認 skip 係有意之後
先用 `--update`）。skip 原因係缺工具鏈（或者帶 `native` 標記嘅測試喺冇
cargo 嘅主機上）就報成環境事實、唔會令門禁失敗；有 cargo 嘅主機上就照樣
嚴格。`pytest -q -m jit` 喺 macOS Apple Silicon 上跑 95 個 JIT 案例；
`pytest -q -m integration` 要 `tests/test_third_party_audit.py` 點名嘅
同級 checkout。

靜態檢查係 ruff 加 `pylint -E`：

    ruff check .
    ruff format --check .
    pylint -E .

Ruff 管風格；`pylint -E` 管 ruff 嘅 pyflakes 半邊喺執行期解析符號嘅程式
（`sys.monitoring`、`ctypes`、套件 `__getattr__`）入面掂唔到嘅 error 同
fatal 類。完整 `pylint` 唔係門禁，亦唔預期乾淨——見 `deferred-pylint.md`。

或者用 Makefile：

    make test          # pytest -q
    make test-slow     # slow tests without JIT/integration
    make lint          # ruff check .
    make lint-errors   # pylint -E .
    make format        # ruff format .
    make format-check  # ruff format --check .
    make docs-sync     # README/SPEC test-baseline agreement
    make cross-consistency  # both backends, same bad source, same code
    make check         # format + lint + docs-sync + parity + pylint + skips

## 額外章節

### 冇 Rust 或 Zig 工具鏈時點跑

`make core`（`pytest -q -m core_only`）大約三十秒跑約 470 個測試，用嘅全部
都係 Python 標準庫以外乜都唔使：lexer、parser、AST 工具、span 追蹤、parser
恢復、型別同 enum 檢查、單態化規劃、move 同 borrow pass、診斷碼表、inline
語言、include 展開器、CLI 入口同打包契約。

呢個選擇係 `conftest.py` 入面嘅 `CORE_ONLY_MODULES` 集，收集時套成
`core_only` 標記，所以名單只有一處，唔使散喺二十二個檔。只有當一個模組
入面*每一個*測試都喺冇 `cargo`、冇 `zig` 嘅機器過，先好加佢；兩樣都掂嘅
模組屬於全量套件。

呢個係本地開發門禁，唔取代 CI：全量套件喺 CI 仍然會喺兩個工具鏈都裝好嘅
環境跑，`make check` 仍然係推之前嘅要求。

原生測試會編譯 Rust；第一次跑慢，之後打 cache。`make` target 會把 cache
放喺 `build/cache`（Makefile 匯出 `POLYGLOT_CACHE_DIR`），所以
`make clean-all` 會連佢一齊清。唔經呢個 repo 嘅裸 `pytest` 或 `polyglot`
用使用者 cache：`~/.cache/polyglot-native` 同 `~/.cache/polyglot-zig`，
以生成源碼嘅 hash 做 key。要清使用者呢兩份：

    rm -rf ~/.cache/polyglot-native ~/.cache/polyglot-zig

Slow 測試預設由 `addopts = "-m 'not slow'"` deselected。要用
`make test-slow` 或 `pytest -q -m slow` 明跑。呢條 lane 只喺裝齊 Rust、Zig
同 wasmtime 嘅主機上算數，即係 CI 提供嘅環境；缺其中一樣嘅機器，佢變紅係
環境講嘢，本地可信嘅門禁係 fast lane 加 `make core`。`README.md` 同 SPEC
12.1 記錄嘅全量基線才係權威計數；測試有變就一齊更新兩邊。

## 程式風格

每次 commit 之前跑：

    ruff format .
    ruff check --fix .
    ruff format --check .
    ruff check .

- 四格縮排
- 公開函式要有型別標註
- 公開 API 要有 docstring（見 backends/__init__.py）
- 註解同識別碼用英文

## 加一個新錯誤碼

錯誤碼係穩定而且有文件嘅。要加一個：

1. 定義例外、設佢嘅 `code` 類別屬性（例如 `code = "E009"`），喺相關模組
   實作 `format()`：
   - 通用翻譯錯誤：`backends/errors.py`
   - Cargo/邊界錯誤：`backends/rust/compiler.py`
   - 終止錯誤：`termination.py`
   - include 錯誤：`include_expander.py`
2. 喺 `README.md` 嘅錯誤碼表加一行。
3. 喺 `SPECIFICATION.md` 加或改規範條款同第 10 節條目，並按第 11 節升
   SPEC 版本。
4. 喺 `CHANGELOG.md` 加對應條目。
5. 加一個測試，斷言碼只出現一次，而且有 span 時會印出 span（見
   `tests/test_m7_diagnostics.py`）。
6. 如果個碼會去到 CLI，驗證預設文字格式同 `--error-format=json` 兩邊都
   會出個新碼。

目前碼嘅歸屬：`E001` 喺 `backends/rust/compiler.py`、`E002` 喺
`termination.py`、`E003`/`E007`/`E008` 喺 `backends/errors.py`、`E004`
喺 `backends/rust/compiler.py`、`E005`/`E006` 喺 `include_expander.py`。

## 加一個範例

1. 加一個可跑嘅 `examples/<name>.poly`，要有 `main()`。
2. 如果佢要入文件化嘅集合，更新 `README.md` 同 `tests/test_f1_cli.py`
   入面嘅範例清單。
3. 開 pull request 之前跑 `polyglot check examples/<name>.poly` 同
   `polyglot run examples/<name>.poly`（或者加測試）。
4. 其他人寫嘅範例放 `examples/community-contrib/`，唔好塞入精選嘅頂層
   集合。規則喺
   [examples/community-contrib/README.md](examples/community-contrib/README.md)：
   喺 Python 後端冇工具鏈都跑得、有一條 `//` 註解講明示範咩、同埋喺該目錄
   嘅表加一行。

## Commit 慣例

跟 [COMMIT_GUIDE.md](COMMIT_GUIDE.md)。一個 commit 一個邏輯改動，檔案
逐一按路徑 stage（永遠唔用 `git add -A` 或 `git add .`）。

    <type>(<scope>): <short description>

類型：feat、fix、refactor、test、docs、build、chore、perf、ci。
範圍：frontend、python、rust、api、cli、tests、docs、build、ci。

### 可選嘅 pre-commit hook

`pre-commit` 喺 `dev` extra 入面。每次 clone 裝一次：

    pre-commit install

`.pre-commit-config.yaml` 入面嘅 hook 全部係 `local`：對 staged 嘅 Python
檔跑 `ruff format` 同 `ruff check --fix`，文件有變就另跑
`tools/lint_docs.py` 同 `tools/check_docs_sync.py`。commit 時唔會下載任何
嘢。Hook 只捉平嘢；佢哋唔跑測試套件，亦唔取代 `make check`。

## 一個語言特徵的工作次序

一個特徵喺編譯得過嗰刻未算「做完」；下面四步全部發生咗才算。跳過其中一步，
就係一個後端靜靜雞開始同其他後端講唔同嘢嘅開始。

1. **條款先行。** 寫好或改好 SPEC 條款，講明特徵喺每個後端做啲乜：實作、
   按名拒收，或者喺 lowering 之前抹走。如果某後端拒收，拒收碼同訊息要寫
   入條款。
2. **先寫會失敗嘅對等測試。** 加一條測試證明 Python lane 嘅行為，再加一條
   證明原生 lane 要麼一致、要麼按名拒收。一個能力喺一條 lane 存在、喺另一
   條靜靜地錯，係缺陷，唔係缺口。
3. **共用分析先於 lowering。** 任何決定程式合唔合法嘅嘢（單位、發散、move
   檢查、trait）都喺共用前端跑，令每個後端見到同一個裁決。Lowering 只管
   拼字。
4. **門禁、然後矩陣、然後 commit。** `make check` 綠、`docs/backend-matrix.md`
   加行、`docs/error-codes.md` 加診斷、基線更新。一個關注點一個 commit
   （前端、各後端、測試、文件），永遠唔好一個 commit 混合幾樣。

有兩個習慣值得點名，因為佢哋咬過呢個倉庫兩次：

- Skip 唔等於 pass。缺 cargo、zig、wasmtime 或 valgrind 時 slow lane 會
  skip；嗰陣綠門禁只證明 Python lane 同各分析，對缺咗嘅後端乜都冇證明。
  PR 要講明。
- 可選工具唔可以遮住核心回歸。測試要外部工具，就擺入帶標記嘅 slow lane，
  唔好擺入 `make check`。

講任何特徵令嘢變安全之前，先讀 [SECURITY.md](SECURITY.md)：檢查器係有界
嘅、`#[terminates]` 係保守嘅、沙箱唔係隔離邊界。

## Pull request 流程

1. Fork，由 main 開分支。
2. 任何行為改動都加測試：正例，同必須失敗嘅案例嘅拒收或診斷。
3. 跑 `make check`、`pytest -q -m slow`，同 `git diff --check`。
4. 改咗 SPEC 條款或第 8 節，就升 `SPECIFICATION.md` 版本並加對應
   `CHANGELOG.md` 條目。
5. 面向使用者嘅 CLI、支援矩陣或測試基線有變，就更新 README/GUIDE。
6. 開 PR。描述改咗乜、為何、特徵喺邊啲後端實作、喺邊啲按名拒收。

## 更新文件

- SPEC 係規範。任何行為改動 MUST 更新相關條款並升版本。第 8 節改動另外
  要第 10 節條目同 CHANGELOG.md 條目。
- NOTES 係設計日誌。每個唔瑣碎嘅 bug 或決定，寫一條
  Symptom/Cause/Fix/Lesson。搵到 bug 就寫，唔好等修好先寫：Symptom 係最
  容易唔見嗰部分。寫明而家邊個測試覆蓋佢。
- 任何冇覆蓋測試就修好嘅 bug，條目要講明，否則下次重構會靜靜地帶返佢。
- README 要反映 SPEC 支援矩陣、CLI 同目前測試基線。`make docs-sync` 同
  CI 嘅 docs-sync 檢查會強制 README 同 SPEC 12.1 嘅 pytest 基線一致。
- GUIDE 範例要真 CLI 跑得。改過嘅範例用 `polyglot check` 同 `polyglot run`
  抽查。
- docs/overview.md 同 docs/architecture.md 要同實際 CLI 同後端佈局同步。

## 由邊度開始

- 原生集合對等（M3）：backends/rust/codegen.py。
- 整數矩陣對等（M4）：tests/test_m4_integers.py。
- 診斷同 span（M7）：parser.py、backends/errors.py。
- Async reactor 同 asyncio 橋（M5）：backends/rust/codegen.py 入面嘅
  runtime。
- 語言伺服器：api/lsp.py。
- 實驗性 WASM 子集：backends/wasm/codegen.py。
- 實驗性 Zig 後端：zig/backend.py、zig/features.py 同 zig/lowering.py
  （見 docs/zig.md）。
- Shell 補全：tools/completions/。

每一項都喺 GitHub 有追蹤，所以訪客唔使先讀呢份文件都搵到嘢做。Issue 用嘅
標籤：

| 標籤 | 標記咗啲乜 |
| --- | --- |
| `good first issue` | 自成一體、issue 入面講明、唔使設計決定（GitHub 預設標籤，中間有空格） |
| `documentation` | README、GUIDE、`docs/`，或者錯咗／缺咗嘅 docstring |
| `experimental-backend` | WASM、Zig 或 JIT 工作——Tier 2/3，喺對等契約之外 |
| `refactor` | 冇行為改動嘅內部清理，好似 `compiler/` 遷移 |
| `enhancement` | 要 SPEC 條款同測試嘅行為改動 |

而家用緊佢哋嘅開放 issue：

- [#1](https://github.com/Tony123-tech/Polyglot-lang/issues/1) 社群範例
  （`good first issue`、`documentation`）
- [#2](https://github.com/Tony123-tech/Polyglot-lang/issues/2) `_Option`
  重複定義（`refactor`）
- [#3](https://github.com/Tony123-tech/Polyglot-lang/issues/3) 超出
  `i64`/`bool` 嘅第一個 WASM 切片（`experimental-backend`）
- [#4](https://github.com/Tony123-tech/Polyglot-lang/issues/4) `#[terminates]`
  跨呼叫（`enhancement`）

用 `good first issue` 篩選，開始之前喺 issue 留言，免得兩個人攞同一件事。

## 翻譯入口文件

`README.md` 同 `CONTRIBUTING.md` 亦有繁體中文、简体中文同日本語版本（
CONTRIBUTING 暫時只有繁體中文）。翻譯係同源檔並排、按標籤命名嘅檔
（`README.zh-Hant.md`），開頭有一行指紋，第一個標題下面有語言切換列。
`make md-i18n-check` 會拒收：指紋同英文對唔上、標題骨架或連結集合同源檔
唔同、或者切換列列出唔存在嘅頁面嘅翻譯——少咗一節嘅譯文讀落去一樣順，
呢個正係檢查存在嘅理由。缺翻譯係覆蓋度問題，唔係缺陷。加語言之前讀
`docs/i18n/README.md`；改完翻譯跑 `python tools/md_i18n.py --bless <file>`，
佢只改一行、記低新指紋，其他乜都唔碰。

## 詞彙與相容性

- 唔熟本專案嘅行話（tier、parity、bounded NLL、guarded failure、span）？
  見 [docs/glossary.md](docs/glossary.md)。
- 想知為何下限係 3.10、點樣走到嗰度？見
  [docs/compatibility_plan.md](docs/compatibility_plan.md)——改動嘅紀錄，
  附解釋器矩陣。

## 額外章節三

## 額外章節四

## 額外章節五

## 額外章節六

## 額外章節七

## 額外章節八

## 額外章節九

- Follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## 額外章節十
