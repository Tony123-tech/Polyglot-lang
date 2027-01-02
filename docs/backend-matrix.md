# 跨後端對齊矩陣（Cross-Backend Alignment Matrix）

本文件係「把 Python／Native 兩個 tier-1 後端已實現嘅全部能力，同步到其餘四個後端」嘅盤點基準。
每一行都要有證據；未有證據嘅行唔准標 ✅。

## 0. 範圍與名詞

| 項目 | 內容 |
|---|---|
| 基準（golden） | `python` lane 嘅輸出、錯誤種類、邊界行為 |
| 第二參考 | `native`（Rust + PyO3），同 `python` 共用一個 front end，已有 parity 契約 |
| 對齊目標（4 個） | `c99`、`zig`、`wasm`、`jit`（AArch64） |
| 唔在本文件範圍 | 前端分析（borrow/move/terminates/trait 檢查）已共用，見第 6 節 |

> **修正紀錄**：專案內冇 LLVM IR 後端。`backends/jit` 係 Apple Silicon 嘅 AArch64 機器碼後端（`MAP_JIT`），
> 屬研究級；唯一同 LLVM 有關嘅係 `native` lane 用 `rustc` 編譯。故此處第四個目標係 `jit`，唔係 `llvm-ir`。

## 1. 狀態定義

| 記號 | 意思 | 允許寫入條件 |
|---|---|---|
| ✅ | 支援，行為與 golden 一致 | 有測試或 `docs/backends.md` 明文覆蓋 |
| 🟡 | 部分支援／有已知差異 | 差異已寫明，且唔影響已宣告子集 |
| ❌ | 未實作，會報不支援錯誤 | 已有明確拒絕路徑（或公認未降階） |
| 🧩 | python-lane only，native 以 `E007` 指名拒絕 | `backends/rust/codegen.py` 嘅 `PYTHON_LANE_ONLY_*` 清單 |
| ⚠️ | 永久排除，需登記在 `docs/backend-exclusions.md` | 必須有 `EX-nnn` 編號 |
| — | 未審計／未納入本輪 | 只准用於 `jit` 欄 |

**證據代號**：`docs` = `docs/backends.md` 已記；`spec` = `SPECIFICATION.md` 條文；`test` = 有對應測試；`需驗` = 推定，未逐項驗證。

## 2. 後端身份

| 後端 | Tier | 產物 | 依賴 | 本輪定位 |
|---|---:|---|---|---|
| `python` | 1 | in-process Python AST | 無 | golden 基準 |
| `native` | 1 | PyO3 擴充（`.so`/`.pyd`） | `cargo` + `rustc` | 第二基準 |
| `wasm` | 2 | `.wat`（`--emit-wasm` 出 `.wasm`） | `wasmtime` | 對齊目標（受限最多） |
| `jit` | 3 | AArch64 機器碼 | macOS + Apple Silicon | 對齊目標（**需先做能力審計**） |
| `zig` | 3 | C-ABI 動態庫 + `ctypes` | `zig` on PATH | 對齊目標 |
| `c99` | 3 | C 翻譯單元 + `ctypes` | `cc` on PATH | 對齊目標 |

## 3. 核心語言面

| 特性 | python | native | c99 | zig | wasm | jit | 證據 |
|---|---|---|---|---|---|---|---|
| 頂層 `fn`、參數、回傳、遞迴 | ✅ | ✅ | ✅ | ✅ | ✅ | — | docs |
| `let` / 賦值 / 複合賦值 | ✅ | ✅ | 🟡 | ✅ | ✅ | — | docs（c99 唔支援重賦值 owned local） |
| `if` / `else` / `while` / `loop` / range `for` | ✅ | ✅ | ✅ | ✅ | ✅ | — | docs |
| `break` / `continue` / 帶標籤 | ✅ | ✅ | 🟡 | ✅ | 🟡 | — | docs（c99 有 labeled-block `break <value>`） |
| `match`（scalar / enum / 解構 / guard） | ✅ | ✅ | 🟡 | ✅ | 🟡 | — | docs（c99 只做 integer match；zig 已降階；wasm 只做 scalar） |
| `struct` 宣告 / 字面量 / 欄位存取 | ✅ | ✅ | ✅ | ✅ | 🟡 | — | docs（zig 只有宣告＋欄位存取，冇建構；wasm 靠編譯期特化） |
| `enum` 與 payload 變體 | ✅ | ✅ | 🟡 | ✅ | 🟡 | — | docs（c99 限 unit/scalar/String/`Vec<i64>`；zig 已降階） |
| 泛型 ＋ 單態化（`max<T>` → `max_i64`） | ✅ | ✅ | ✅ | ❌ | 🟡 | — | docs（shared monomorph pass；wasm 係編譯期特化） |
| 閉包（捕獲） | ✅ | ✅ | 🟡 | ❌ | ❌ | — | docs（c99 只捕獲 scalar；`String`/`Vec`/struct 捕獲未降階） |
| 立即呼叫閉包 `(|x| ...)(1)` | ✅ | ✅ | ❌ | ❌ | ❌ | — | docs |
| `impl` 方法 | ✅ | ✅ | 🟡 | ✅ | ❌ | — | docs／需驗（zig 已降階） |
| trait、`dyn Trait`、vtable、`Box<dyn A+B>` | ✅ | ✅ | ✅ | 🟡 | ❌ | — | spec 10.252（c99/zig 有合併 vtable） |
| 屬性 `#[terminates]` / `#[repr]` / `#[unchecked]` | ✅ | ✅ | ✅ | ✅ | ❌ | — | docs |
| 借用／生命週期參數 `&T` / `&mut T` | ✅ | ✅ | 🟡 | ❌ | ❌ | — | docs（c99 支援 scalar 借用＋`&mut Vec`） |
| move / 借用檢查（E009 等） | ✅ | ✅ | ✅ | ✅ | ✅ | — | 前端共用 |

## 4. 型別與容器面

| 型別 | python | native | c99 | zig | wasm | jit | 證據 |
|---|---|---|---|---|---|---|---|
| 整數 i8…u128 / isize / usize | ✅ | ✅ | 🟡 | ✅ | 🟡 | — | docs（c99 主打 i64/f64/bool；zig 任意 `uN`/`iN`；wasm i64） |
| `f32` / `f64` | ✅ | ✅ | 🟡 | ✅ | ❌ | — | docs（wasm 浮點未降階） |
| `bool` / `char` | ✅ | ✅ | ✅ | ✅ | ✅ | — | docs |
| `String` | ✅ | ✅ | 🟡 | ✅ | 🟡 | — | docs（c99 冇 `+` 串接；zig 已支援 concat/compare；wasm 只有 len/`+`/`==`） |
| `Vec<T>` | ✅ | ✅ | 🟡 | ✅ | ❌ | — | docs（c99 只本地 scalar 元素；zig 已降階；wasm 邊界唔支援動態） |
| `HashMap` / `BTreeMap` / `HashSet` / `BTreeSet` | ✅ | ✅ | 🟡 | ❌ | ❌ | — | `test:matrix`（c99 只做 `HashMap<String,i64>`／`HashSet<i64 or String>` 六個方法；BTree、entry、迭代見 EX-064） |
| `VecDeque` / `LinkedList` / `BinaryHeap` / `FrozenSet` / `BitSet` | ✅ | ✅ | ❌ | ❌ | ❌ | — | 需驗（Batch A/B 新增，未對齊） |
| `Option<T>` | ✅ | ✅ | 🟡 | ✅ | 🟡 | — | docs（c99 限 scalar/String/`Vec<i64>`；zig 已降階） |
| `Result<T, E>` | ✅ | ✅ | 🟡 | 🟡 | ❌ | — | docs（c99 同上；zig 只有 `PillarError!T`） |
| `Box<T>` / `Box<dyn T>` | ✅ | ❌ | ❌ | ❌ | ❌ | — | spec 10.103（native 冇 `Box<T>`） |
| tuple / array `[T; N]` | ✅ | ✅ | 🟡 | ❌ | ❌ | — | 需驗 |
| `OnceLock` / `Mutex` / `RwLock` / `Condvar` / `Barrier` / `Cell` | ✅ | ✅ | ❌ | ❌ | ❌ | — | docs（同步原語只有 tier-1） |

## 5. 標準庫表面（Batch A–D 與更早）

### 5.1 字串、序列、數字（Batch D）

| 項目 | python | native | c99 | zig | wasm | jit | 證據 |
|---|---|---|---|---|---|---|---|
| `slice`（負索引、夾邊界） | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `index_of` / `last_index_of` / `includes` | ✅ | ✅ | ✅ | ✅ | ❌ | — | `test:matrix`（native 走 `__poly_str_index_of`；索引係 byte offset，python 係 code point，ASCII 下相同） |
| `concat` / `replace_all` / `char_at` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `pad_start` / `pad_end` / `to_lower` / `to_upper` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `at`（負索引、越界 `None`） | ✅ | ✅ | ❌ | ❌ | ❌ | — | 需驗（native 有 struct 自訂 `at`，刻意唔拒） |
| `to_reversed` / `to_sorted` / `with_index` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `join`（逐元素字串化） | ✅ | ✅ | ❌ | ❌ | ❌ | — | test |
| `every` / `find_last` / `find_last_index` / `reduce_right` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `f64` 常數 `PI`/`E`/`TAU`/`SQRT2`/`LN2`… | ✅ | ✅ | ✅ | ✅ | ❌ | — | `test:matrix`（c99/zig 由 P1 tranche 落地） |
| `floor`/`ceil`/`round`/`trunc`/`sqrt`/`cbrt`/`log*`/`exp` | ✅ | ✅ | ✅ | ✅ | ❌ | — | `test:matrix`（c99 走 libm，zig 走 builtin／`std.math`） |
| 三角／雙曲 | ✅ | ✅ | ✅ | ✅ | ❌ | — | `test:matrix`（zig 0.17 冇 `@asin`，改走 `std.math`） |
| `abs`/`clamp`/`pow`/`hypot`/`min`/`max`/`sign` | ✅ | ✅ | ✅ | ✅ | ❌ | — | `test:matrix`（native 由 `__PolyNumeric` trait 承載；EX-050 收窄為「`sign` 喺 i64 以外嘅整數寬度」） |
| `to_string_base`/`to_fixed`/`to_exponential`/`to_precision` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `parseInt` / `parseFloat` | ✅ | ✅ | ❌ | ❌ | ❌ | — | 需驗 |

### 5.2 迭代器、URI、JSON、位元組、錯誤（Batch D 後半）

| 項目 | python | native | c99 | zig | wasm | jit | 證據 |
|---|---|---|---|---|---|---|---|
| `iter()` / `map` / `filter` / `collect` | ✅ | ✅ | ❌ | ❌ | ❌ | — | docs（c99 冇非 range 迭代器） |
| `take(n)` | ✅ | ✅ | ❌ | ❌ | ❌ | — | test（native 保持 Rust 惰性，要 `.collect()`） |
| `drop(n)` / `to_array()` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `encode_uri` / `decode_uri` / `*_component` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `json::parse` → `Result<Json, String>` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `json::stringify` | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `Json` 型別與 accessor（`get`/`at`/`as_*`） | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `ArrayBuffer` / `DataView`（大小端） | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `Error` / `TypeError` / `RangeError` 家族 | ✅ | 🧩 | ❌ | ❌ | ❌ | — | test |
| `Map` / `Set` / `Array` JS 別名 | ✅ | ✅ | ❌ | ❌ | ❌ | — | test（parser 一次歸一化；native 出 `HashMap::new()`） |
| `entry()` API（`or_insert` 等） | ✅ | ✅ | ❌ | ❌ | ❌ | — | docs |
| `include!` / 內建 `std:` 庫 | ✅ | ✅ | ❌ | ❌ | ❌ | — | docs |

### 5.3 執行模型

| 項目 | python | native | c99 | zig | wasm | jit | 證據 |
|---|---|---|---|---|---|---|---|
| `async fn` / `await` | ✅ | ✅ | ❌ | ❌ | ❌ | — | docs（python 係同步實作） |
| 跨執行緒 Send await / 取消 / reactor timer | ❌ | ✅ | ❌ | ❌ | ❌ | — | docs |
| Promise / generator | ✅ | 🧩 | ❌ | ❌ | ❌ | — | 需驗 |
| `spawn` / `thread::` | ✅ | ✅ | ❌ | ❌ | ⚠️ EX | — | docs（wasm 報 E013） |

### 5.4 宿主 seam 與 I/O

| 項目 | python | native | c99 | zig | wasm | jit | 證據 |
|---|---|---|---|---|---|---|---|
| `print` / `println` | ✅ | ✅ | ✅ | ✅ | ✅ | — | docs（wasm 四個 import） |
| `input()` / `read` / `write` | ✅ | ✅ | ❌ | 🟡 | ⚠️ EX | — | docs |
| `std:fs`（受信 seam） | ✅ | ✅ | ❌ | ❌ | ⚠️ EX | — | docs（wasm E013） |
| `env::` / `process::` / `time::` / `net::` | ✅ | ✅ | ❌ | ❌ | ⚠️ EX | — | docs |
| `rand` / `now` builtin | ✅ | ✅ | ❌ | 🟡 | ⚠️ EX | — | docs |
| 錯誤碼 `E001`–`E013`、fix hints | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 前端共用 |

## 6. 前端與工具面（後端無關）

呢一層係六個後端共用同一個 front end，所以唔存在「要移植」問題；只需保證新功能唔會在前端就被後端名污染。

| 能力 | 狀態 | 備註 |
|---|---|---|
| lexer / parser / AST | ✅ 全後端 | 共用 |
| 型別檢查、move / borrow 檢查（E009） | ✅ 全後端 | 共用 |
| `#[terminates]` 全域終止性 | ✅ 全後端 | 共用 |
| 診斷錯誤碼與 `--json`、`explain`、`fix` | ✅ 全後端 | 共用，輸出格式同後端無關 |
| LSP `publishDiagnostics` | ✅ 全後端 | 共用 |
| `fmt` / `lint` / `hoist` | ✅ 全後端 | 純 AST 層 |

## 7. 四個目標後端嘅實況摘要

- `c99`：最能承接容器與聚合型別，但**冇閉包聚合捕獲、冇非 range 迭代器、冇 `String` 串接**；`HashMap`/`HashSet` 已自建（P3 首片：開放定址 + tombstones，key 由表擁有）。
- `zig`：宣告層最靈活，但**字串、`Vec`、`Option`、`match`、struct 建構全部未降階**；要先補降階，再談標準庫。
- `wasm`：**純計算島**，只有四個 print import，冇 fs/net/thread/time/rand，**浮點未降階**、邊界唔准動態聚合型別。標準庫能對齊嘅只有「純計算」部分。
- `jit`：AArch64 研究後端，文件未列子集 → **本輪所有 `jit` 欄標 —**，P0 階段先做能力審計，再決定納入範圍。

## 8. 差距清單（即可執行路線）

| 批次 | 內容 | 目標後端 | 前置條件 | 驗收 |
|---|---|---|---|---|
| P0 | `jit` 能力審計；建立矩陣測試骨架 | 全部 | 無 | 矩陣 runner 可跑空表 |
| P1 | 數字面：常數、`floor`/`sqrt`/三角、`abs`/`clamp`/格式化 | c99、zig、wasm | wasm 先降階浮點 | golden 對齊 |
| P2 | 字串面：`slice`/`pad`/`to_lower`/`URI` | c99、zig、wasm | `index_of` 系列 c99/zig 已落地；`slice`/`pad` 要配置記憶體，wasm 要線性記憶體堆 | golden 對齊 |
| P3 | 容器與迭代器：`Vec` 全方法、`at`、`join`、`iter` helpers、`HashMap`/`HashSet` | c99、zig | c99 首片已落地（六方法 + drop）；zig 降階 `Vec`/`Option` 先 | golden 對齊 |
| P4 | 位元組與 JSON：`ArrayBuffer`/`DataView`/`json::parse`/`Json` 樹 | c99、zig、wasm | 需要可定長緩衝模型 | golden 對齊（wasm 用線性記憶體） |
| P5 | 內建 `Error` 家族與訊息格式統一 | c99、zig、wasm | P4 完成 | 錯誤字串一致 |
| P6 | IO / `with` / 檔案 | c99、zig | 需要宿主契約（wasm 走 import） | API 一致，平台差異入 EX |
| P7 | `async` / Promise / generator | c99、zig | 狀態機或事件迴圈設計 | 最尾，容許長期 partial |

## 9. 驗證與門禁設計

1. **單一 golden**：每個矩陣案例先跑 `python`，取其 stdout/stderr/exit code 作 golden。
2. **矩陣 runner**：同一份 `.poly` 依次編譯到 `native`、`c99`、`zig`、`wasm`（`jit` 待 P0），比對 golden。
3. **只准登記過嘅差異**：不一致就紅；要放行必須在 `docs/backend-exclusions.md` 有 `EX-nnn` 並在測試加 `xfail(exclusion_id=...)`。
4. **雙層測試**：fast（純計算：數字／字串／容器）＋ slow（編譯器工具鏈：c99/zig/wasm build）。
5. **門禁位置**：**另開 `make matrix`**，唔塞入 `make check`——因為要四個 toolchain（cargo／wasmtime／cc／zig）齊，一般 host 同 CI 都未必有；`make check` 保持「有 python 就過」。摘要行係 `matrix: N agreeing case/lane pair(s), M reported`。

## 9.0 兩個後端冇數字型別（2026-12-09 實測）

`wasm` 同 `jit` 嘅 codegen **完全冇 `f64`**（`grep -c f64` 兩個檔都係 0）：

```
wasm backend: function 'half' has an unsupported parameter type 'f64'
```

即係「把數學面同步去 wasm／jit」唔係搬 29 個方法咁簡單，而係**先要為呢兩個 codegen 加一個浮點型別**：值型別、區域變數、參數／回傳簽名、比較、除法、列印全部要跟住改。JIT 仲要綁 Apple Silicon 先跑到。同理，c99 亦冇 `HashMap`：`let mut m: HashMap<String, i64> = HashMap::new()` 直接係 `the c99 backend does not support type ...`，所以 P3 係 c99 自己一件 tranche。所以 P1 嘅「六 lane 全綠」要拆成三件獨立工作：c99／zig（已落地）、wasm 浮點型別、jit 浮點型別；後兩件喺 Linux 主機冇工具鏈，寫出嚟都驗唔到，唔應該盲寫。

## 9.2 P3 首片：c99 雜湊容器（2026-12-09）

`HashMap<String, i64>`、`HashSet<i64>`／`HashSet<String>` 落地，開放定址 + tombstone：

| 方法 | map | set |
|---|---|---|
| `new` | ✅ `(pg_hashmap_String_i64){0}` | ✅ `(pg_hashset_i64){0}` |
| `insert` | ✅ 回舊值 `Option<i64>`（同 python） | ✅ 回 `bool`（首次插入先 true） |
| `get` / `contains` / `contains_key` | ✅ `Option<i64>` | ✅ `bool` |
| `remove` | ✅ 回 `Option<i64>`，即刻 free 個 key | ✅ `bool` |
| `len` / `is_empty` | ✅ | ✅ |

量測：
- `make matrix` → `map c99 agree 12 call(s)`；`map zig` unsupported（EX-064 放行）。
- ASan standalone（`-fsanitize=address`）：0 leak；過程中真抓到一個 bug——`remove` 只將格標成 tombstone 而冇 free 個 key，5 bytes 漏，已修（`remove` 即刻 free + 清 0）。
- 同一個 bug 亦令 `insert` 喺 `Option` 上**重複求值**：`m.remove(k).unwrap_or(d)` 原本譯成三元式，`remove` 跑兩次，第二次搵唔到而回 `0`。已改為 `pg_option_i64_unwrap_or(o, d)` 單次求值（Result 一樣改咗）。
- valgrind gate 原本冇 link `-lm`，而數學 prelude 令每個 TU 都要 libm → 呢個 gate 之前會喺 CI 死；已補。

## 9.3 P1 收尾：native 補齊數學與字串查詢（2026-12-09）

cargo 1.97 其實在本機，只係唔喺 `PATH`（`~/.cargo/bin`）。將佢加返之後，native lane 即刻加入矩陣，並暴露四個真缺口：

| 缺口 | 原因 | 修法 |
|---|---|---|
| `pow()` / `sign()` | 被列成 python-lane only | 喺 runtime prefix 加 `__PolyNumeric` trait，`f64` 走 `powf`/`signum`、`i64` 走 `pow(u32)`/`signum`；trait 令同一拼法對兩種寬度都成立，唔需要生成器知道 receiver 型別 |
| `log()` | Rust 嘅 `log` 要 base 參數，自然對數叫 `ln` | 無參 → `.ln()`；一參 → `.log(base)` |
| `round()` | python lane 係 half-towards-+∞，Rust `round` 係 half-away-from-zero | `round(x)` → `(x + 0.5).floor()`，`-1.5` 兩邊都答 `-1` |
| `f64::PI` 等常數 | Rust 放喺 `std::f64::consts`，而 `EPSILON/MAX/MIN` 係 inherent | 加 `_RUST_F64_CONSTANTS` 映射；`MIN` 對應 `f64::MIN_POSITIVE`（python 嘅 `MIN` 係最細正規化數） |
| `index_of` / `last_index_of` | 被列成 python-lane only，Rust 回 `Option<usize>` | 加 `__poly_str_index_of`／`__poly_str_last_index_of`，搵唔到回 `-1`；`contains`/`starts_with`/`ends_with` 直接落 `str` 方法 |

結果：`math native agree 43`、`strings native agree 12`、`map native agree 12`，矩陣共 **8** 個 agreeing pair。

## 9.1 P1 落地紀錄（2026-12-08）

第一輪同步已落地並有可重跑證據，`make matrix` 三個 case/lane pair 全部 agree：

| 案例 | lane | 結果 | 說明 |
|---|---|---|---|
| `math` | `c99` | 43/43 agree | 常數直接寫成字面量；`round` 用 `floor(x + 0.5)` 對齊 python 嘅 half-up；`-lm` 已入 link flags |
| `math` | `zig` | 43/43 agree | 0.17 已移除 `@asin/@acos/@atan`，改 `std.math.*`；`@abs` 會擴寬成 unsigned，整數改 `@intCast(@abs(v))` |
| `strings` | `c99` | 12/12 agree | `len`/`index_of`/`last_index_of`/`contains`/`starts_with`/`ends_with`，全部免配置 |
| `strings` | `zig` | 12/12 agree | `String` 參數以 `[*:0]const u8` 過 ABI（NUL 結尾，同 c99 同一個形狀），入函數即刻 `std.mem.span`；回傳用 `dupeZ` 交所有權 |
| `math` | `native` | 43/43 agree | `__PolyNumeric` trait 承載 `pow`/`sign`；`log`→`ln`；`round`→`(x+0.5).floor()`；`f64::*` 常數映射到 `std::f64::consts`（`MIN`→`MIN_POSITIVE`） |
| `strings` | `native` | 12/12 agree | `index_of`/`last_index_of` 走 `__poly_str_index_of`（搵唔到回 `-1`），其餘落 `str` 方法 |
| `map` | `c99` | 12/12 agree | 六個方法覆蓋 `HashMap<String,i64>` 與 `HashSet<i64>`；key 由表擁有，`remove` 即 free |
| `map` | `native` | 12/12 agree | Rust `HashMap`/`HashSet` 原生，`insert` 回舊值語意同 python 一致 |
| `map` | `zig` | unsupported (EX-064) | zig 未做雜湊容器，`build-lib` 直接失敗 |

量測注意：
- `cbrt(27)` 在 python/c99 係 `3.0000000000000004`，zig 係 `3.0`（真立方根）；屬 1 ulp 級差異，由 `math.json` 嘅 `tolerance: 1e-9` 處理，唔當 bug。
- 浮點比較用 `math.isclose(rel_tol=1e-9)`；NaN 只同 NaN 相等；bool 嚴格比較。

順手發現（已登記）：zig 後端對「C ABI 承載唔到嘅簽名」係**靜默略過**，函數憑空消失而冇報錯。matrix 已把它當 unsupported 抓出，但後端本身應改為報錯 → `EX-063`。

## 9.4 Round 1 五人體工學特性（2026-12-09 實測）

`guard`、`?.`／`?[`、尾隨區塊、`with`、`#[extend]`、`unit` 六類語法落在前端，所以
`unit` 檢查（E017）與 did-you-mean（E014–E017 共用 hint 引擎）在**所有後端之前**執行，
任一後端都不會各自報不同理由。實際支援面：

| 特性 | python | native（Rust） | c99 | zig | wasm | jit |
|---|---|---|---|---|---|---|
| `guard let`／`guard cond` | ✅ `test` | ✅ `test`（`let … else`） | ❌ E003 | ❌ E003 | ❌ E003 | — |
| `?.` 欄位步 | ✅ `test` | ✅ `test` | ❌ E003 | ❌ E003 | ❌ E003 | — |
| `?[` 索引步 | ✅ `test` | ❌ E003（`Vec::get` 借出參照，需 clone 語義） | ❌ E003 | ❌ E003 | ❌ E003 | — |
| 尾隨區塊 | ✅ `test` | ✅ `test` | ❌ E003 | ❌ E003 | ❌ E003 | — |
| `drop_while`／`each_cons`／`each_slice`／`chunk_while`／`group_by`／`tally`／`interleave`／`sort` | ✅ `test` | 🧩 `ROUND1_PYTHON_ONLY_METHODS` 指名拒絕 | ❌ E003 | ❌ E003 | ❌ E003 | — |
| `&.method` | ✅ `test` | ✅ `test` | ❌ E003 | ❌ E003 | ❌ E003 | — |
| `with` 記錄更新 | ✅ `test` | ✅ `test` | ❌ E003 | ❌ E003 | ❌ E003 | — |
| `#[extend]` | ✅ `test` | ✅ `test`（與 `impl` 同一降階） | ❌ E003 | ❌ E003 | ❌ E003 | — |
| `unit`／`f64<u>` | ✅ 檢查後擦除 `test` | ✅ 檢查後擦除 `test` | ✅ 檢查後擦除 | ✅ 檢查後擦除 | ✅ 檢查後擦除 | — |
| did-you-mean | ✅ `test` | ✅ 共用引擎 | 共用引擎 | 共用引擎 | 共用引擎 | — |

> 8 個 Enumerable 方法在 native 側屬**已登記嘅平台寬度差**：Rust `Vec` 冇呢批方法，
> 硬補需要自建 extension trait，本輪唔做，按名以 E003 拒絕而唔係靜默降級（SPEC 1.7）。
> `?[` 同理：`Vec::get` 回 `&T`，要靠 clone 才對得上 python lane 嘅值語義，留待下一輪。

## 9.5 Round 2-1 計算表達式（2026-12-10 實測）

`result { .. }` 與 `option { .. }` 在**parser 內**就被改寫成普通 `match`（SPEC 15），
所以後端不需要認識這個語法，也不存在「兩個後端各自實作」的分歧空間。實際情形：

| 後端 | 支援 | 依據 |
| --- | --- | --- |
| python | 是 | 端到端測試：成功值、第一步失敗、第二步失敗、`option`、巢狀、`return!` |
| native | 同一棵樹 | 產出的文字是巢狀 `match`；撰寫主機無 cargo，只驗文字結構，未經 rustc |
| c99 / zig / wasm / jit | 未實測 | 未新增 AST 節點；能降 `match` 的 lane 本來就能承接，但本輪沒有實際跑過 |

被拒的三種寫法（`let!` 不在 scope 內、`return!` 不在 scope 內、scope 內用 `?`）
都在 parser 就報 E003，帶原始行號與欄位，不會指向改寫後的 `match`。
使用者自訂 builder（`bind`／`wrap` 由值解析）**不在**本輪：它要落成兩個 lane 的泛型
關聯方法，而 native 在本機無法驗證，留待 Round 3（SPEC 15.5）。

## 10. 維護規則

- 新增任何標準庫函數 → 同一 PR 內要加矩陣行，否則 CI 紅。
- 標 🧩 必須指到 `PYTHON_LANE_ONLY_*` 的實際清單項；退役時同步移除該項。
- 標 ⚠️ 必須有 `EX-nnn`，冇編號唔准寫 ⚠️。
- 每輪移植完成後，把該行由 ❌ 改成 ✅ 並附測試名，唔准批量改。

## 11. 已知風險

1. **WASM 浮點未降階**係 P1 硬阻塞，唔解決就唔可以講「數學對齊」。
2. **c99 自建 `HashMap`/`HashSet`** 係最大工程量，可能要獨立一個 tranche。
3. **`Box<T>` 在 native 缺失（SPEC 10.103）** 會令部分 Batch A/B 語意無處落腳，屬基準本身嘅洞。
4. **`jit` 綁死 Apple Silicon**，喺 Linux VM 上只能做靜態生成檢查，唔可以端到端驗證。
5. **`async` 在 c99/zig** 極可能長期停留 partial，要有心理準備寫入 EX 而非強行對齊。
