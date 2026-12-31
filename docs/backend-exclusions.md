# 後端排除登記冊（Backend Exclusions Registry）

對齊計劃嘅另一半：**邊啲差異係容許嘅、為咩容許、幾時可以撤銷**。
凡在 `docs/backend-matrix.md` 標 ⚠️ 或 🧩 嘅行，都必須在此有編號；冇編號嘅差異一律視為 bug，測試要紅。

## 1. 分類

| 類別 | 代號 | 意思 | 撤銷條件 |
|---|---|---|---|
| 架構性 | **A** | 後端表達力本身做唔到（例如 C99 冇 GC、冇動態分派） | 除非後端模型改變，否則永不撤銷 |
| 待技術 | **B** | 理論上做得到，但工程量／優先級未到 | 有 tranche 落地後撤銷，並補矩陣行 |
| 平台專屬 | **C** | 綁死宿主或作業系統（WASM 沙箱、Apple Silicon JIT） | 只在該平台成立，永遠唔會「全後端一致」 |
| 命名專屬 | **D** | 只有某一 lane 認得呢個名（現時全部係 python-lane） | 移植到另一 lane 後撤銷 |

**鐵律**：`A` 同 `C` 唔准用「之後會做」做藉口；`B` 一定要寫清楚前置 tranche；`D` 一定要指到 code 內嘅實際清單。

## 2. WASM（沙箱邊界）

| ID | 項目 | 類 | 現況 | 理由 | 替代／處理 |
|---|---|---|---|---|---|
| EX-001 | `fs::` / `io::` / `net::` / `env::` / `process::` / `thread::` / `time::` 路徑 | C | `E013` 指名拒絕 | 冇 WASI import，模組係純計算島 | 需要 IO 時改用 `python` 或 `native`；或另開 host-import 契約 |
| EX-002 | `input()` / `read` / `write` / `eprint` / `panic` / `rand` / `now` builtin | C | `E013` | 同上，全部要宿主 | 只保留四個 print import |
| EX-003 | `f32` 及 `f32` 運算 | B | `WasmUnsupportedError` | `f64` 已於 generator hardening tranche 落地，`f32` 未有需求 | 有實際 `f32` 用例再開 |
| EX-004 | 邊界上嘅動態 `Vec` / `struct` / `enum` payload | B | `WasmUnsupportedError` | 只做編譯期特化聚合 | P3/P4 tranche |
| EX-005 | `async fn` / Promise（同步 `yield` generator 已落地） | B | `WasmUnsupportedError` | 冇事件迴圈、冇 WASI preview 2；同步 generator 走 suspend frame（SPEC 10.301） | 長期 partial，P7 再議 |
| EX-006 | 共享狀態（一個 instance 跨任務） | C | 唔支援 | 官方立場係「一任務一 instance」 | 每次新建 instance |

## 3. C99（表達力邊界）

| ID | 項目 | 類 | 現況 | 理由 | 替代／處理 |
|---|---|---|---|---|---|
| EX-010 | `String` `+` 串接 | B | 已撤銷（c99） | c99 lane 用 `_pl_str_concat`（malloc + memcpy）產生新 buffer | 2026-12-30 tranche |
| EX-011 | `Vec` 迭代、非 range 迭代器 | B | 未降階 | 迭代器抽象未建模 | P3 |
| EX-012 | `Vec` 非 scalar／泛型元素 | B | 未降階 | 元素 size 唔定 | P3（配單態化） |
| EX-013 | struct／enum／`Option`／`Result` 跨 FFI 邊界 | A | 未降階 | C ABI 無統一聚合表示 | 只在本機用，唔 export |
| EX-014 | 以 move 方式建構 struct 欄位 | A | 未降階 | 所有權轉移需要顯式 move | 改用複製或借用 |
| EX-015 | 多欄位 enum 變體內的 `Vec` 欄位 | B | 未降階 | tagged union + 可釋放成員 | P4 |
| EX-016 | 重賦值 owned local | B | 未降階 | 需要 drop 舊值 | P3 |
| EX-017 | 閉包捕獲 `String`/`Vec`/struct/enum，或收／放聚合 | A | 未降階 | capture struct 只建模 scalar | 改傳指標或重構 |
| EX-018 | 立即呼叫閉包 `(|x| ...)(1)` | B | 未降階 | 需先建 fat struct | P3 |
| EX-019 | 閉包跨 FFI 邊界 | A | 未降階 | C ABI 冇 fat pointer 契約 | 只用於本機 |
| EX-020 | 非識別符解構模式 | B | 未降階 | 模式降階只做 identifier | P3 |
| EX-021 | 聚合型別或 run-time 初始化的 `const` | A | 未降階 | C 靜態初始化限制 | 改用 `static`＋初始化函式 |
| EX-022 | `HashMap` / `HashSet` / `BTreeMap` / `BTreeSet` | B | 零實作 | 要自建雜湊表＋排序樹 | P3，獨立 tranche |
| EX-023 | `?` on an `Option`（`Option` 函式內） | B | 已撤銷（c99） | c99 lane 現支援 `?` on Option：early-return `_pl_opt_<T>_none()` | 2026-12-30 tranche；zig 已撤銷 EX-034 |

## 4. Zig（研究後端定位）

| ID | 項目 | 類 | 現況 | 理由 | 替代／處理 |
|---|---|---|---|---|---|
| EX-030 | struct 建構、enum、`match` | B | 未降階 | 研究子集未覆蓋 | P3 |
| EX-031 | `String` 在**聚合位置**：`Vec<String>`、`Option<String>`、tuple／struct 欄位 | B | 未降階 | 單獨 `String` 參數／回傳已經可以過 ABI（`[*:0]const u8`）；聚合入面仍然冇切片形狀 | P3（等 `Vec`／`Option` 一齊降階） |
| EX-032 | 唔在 Python/native parity 契約內 | C | 研究級 | 官方定位係 opt-in 實驗 | 唔要求 parity，只要求矩陣一致 |
| EX-033 | Zig 專屬 intrinsic（`popcount!`、`bitcast!`、`@packed`、`#[unchecked]` 等） | C | 只此一家 | 反向唔對齊：其他後端冇呢啲 | 永不要求其他後端跟 |
| EX-034 | `?` on an `Option`（`Option` 函式內） | B | 已撤銷 | zig lane 現支援 `?` on Option：`blk: { const q = expr; if (q == null) return null; break :blk q.?; }` | 2026-12-30 tranche |

## 5. Native（Rust lane）自身缺口

| ID | 項目 | 類 | 現況 | 理由 | 替代／處理 |
|---|---|---|---|---|---|
| EX-040 | `Box<T>`、`Box` pattern、payload enum slice | A | ⬜ 未支援 | SPEC 10.103 明確 | 用 `Option`／enum 直接持有 |
| EX-041 | Python lane 嘅跨執行緒 Send await | C | python ⬜ | Python lane 同步實作，無真並發 | 需要真並發用 `native` |

## 6. D 類：python-lane only（`E007`）

呢啲名只喺 `python` lane 有；`native` 以 `E007 python-lane only` 指名拒絕，唔會丟個 rustc 解唔到嘅名過去。
來源：`backends/rust/codegen.py` 嘅 `PYTHON_LANE_ONLY_METHODS` 與 `PYTHON_LANE_ONLY_PATHS`。

| ID | 項目 | 類 | 現況 | 理由 | 替代／處理 |
|---|---|---|---|---|---|
| EX-050 | 方法：`slice`、`to_reversed`、`to_sorted`、`with_index`、`char_at`、`pad_start`、`pad_end`、`to_lower`、`to_upper`、`replace_all`、`every`、`find_last`、`find_last_index`、`reduce_right`、`drop`、`to_array`、`to_string_base`、`to_fixed`、`to_exponential`、`to_precision` | D | `E007` | `std` 冇同名成員；Python lane 自己答 | 若要 native 支援，需先定義對應 Rust 實作再撤銷（`index_of`/`last_index_of`/`includes`/`sign`/`pow` 已於 P1 收尾撤銷） |
| EX-051 | 路徑：`json::parse`、`json::stringify`、`JSON::parse`、`JSON::stringify` | D | `E007` | `std` 冇 JSON 模組 | P4 之後可考慮 native 落地 |
| EX-052 | 路徑：`ArrayBuffer::new`、`Buffer::new`、`DataView::new` | D | `E007` | 無 byte buffer 模型 | P4 |
| EX-053 | 路徑：`Error::new`、`TypeError`、`RangeError`、`SyntaxError`、`ReferenceError`、`EvalError`、`URIError` | D | `E007` | 與語言既有 `exception`／`raise` 並存，先只在 python lane | P5 |
| EX-054 | `take(n)` 在 native 保持 Rust 惰性 iterator（唔拒） | C | 刻意保留 | 兩邊語意唔同：native 要 `.collect()` | 文檔寫明，唔當 bug |

## 7. JIT（AArch64）

| ID | 項目 | 類 | 現況 | 理由 | 替代／處理 |
|---|---|---|---|---|---|
| EX-060 | 非 Apple Silicon 平台 | C | 唔可運行 | `MAP_JIT` 綁 macOS + arm64 | Linux 上只做靜態生成檢查 |
| EX-061 | 全能力覆蓋 | B | 未審計 | 文件未列子集 | **P0 前置**：先做能力審計，再決定納入範圍 |
| EX-062 | 浮點／聚合／字串邊界 | B | 未審計 | 研究後端最小 | P0 之後再議 |

## 7.0 容器（P3）

| ID | 項目 | 類 | 現況 | 理由 | 處理 |
|---|---|---|---|---|---|
| EX-064 | `BTreeMap` / `BTreeSet`、`entry()`、`keys` / `values` / `iter`、`HashMap<i64, _>` 以外嘅 value 型別 | B | c99 未有 | c99 首片只覆蓋 `HashMap<String,i64>` 同 `HashSet<i64 or String>` 六個方法；BTree 要自建排序樹，迭代器要降階 | P3 後續；matrix `map` case 對 zig 引用本條 |

## 7.1 後端自身嘅正確性問題（非「差異」，要修）

| ID | 項目 | 類 | 現況 | 理由 | 處理 |
|---|---|---|---|---|---|
| EX-063 | zig 對 C ABI 承載唔到嘅函數簽名**靜默略過** | B | 已撤銷 | `_emit_cabi_shims` 對明確 export（abi/no_mangle）改為 raise `ZigUnsupportedError` | 2026-12-30 tranche |

## 8. 登記流程

1. 任何新差異 → 先開 `EX-nnn`（流水號，唔重用）。
2. 必填五欄：項目、類別、現況、理由、替代／處理。缺一不批。
3. 測試引用要寫 `pytest.mark.xfail(reason="EX-0nn", ...)` 或 `pytest.mark.skip(reason="EX-0nn", ...)`；冇編號嘅 skip 會被 `skip gate` 質疑。
4. 矩陣行標記要同登記冊對齊：⚠️ ↔ EX，🧩 ↔ EX-05x。
5. **撤銷**：先實作 → 加測試 → 移除對應測試標記 → 改矩陣 ❌→✅ → 最後才刪登記冊條目（保留一行 `已撤銷` 紀錄，附 commit）。

## 9. 反例（唔准寫入本冊）

- 「暫時未做」但其實一個 tranche 內做得完 → 屬 🟡 或 ❌，唔屬排除。
- 「測試太慢」 → 屬測試分層問題，唔屬後端差異。
- 「未驗證所以標 ⚠️」 → 未驗證只准標 `—`（`jit` 欄）或 `需驗`，唔准標永久排除。

## 10. 與其他文件嘅關係

| 文件 | 角色 |
|---|---|
| `docs/backend-matrix.md` | 逐項狀態，唯一權威表 |
| 本文件 | 差異嘅法律依據與撤銷流程 |
| `docs/backends.md` | 各後端 tier 與已測子集（現行產品敘述） |
| `SPECIFICATION.md` | 條文級契約（例如 10.103 `Box<T>`、10.252 `dyn A+B`、10.282–10.284 標準庫表面） |
