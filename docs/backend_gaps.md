# 後端缺口登記（Backend Gaps）

`docs/backend-exclusions.md` 記錄**已決定容許**嘅差異（每條有 EX 編號）。
呢份文件記**量到但未修**嘅能力缺口：邊個 lane 拒絕咩、為咩拒絕、幾緊要、幾時補。
兩份文件唔重疊：EX 係「唔打算全後端一致」，呢度係「一致係目標，但而家做唔到」。

## 1. 量法

每次盤點都係跑同一支探針：同一個 `.poly` 分別餵 reference（`api.cli run`）同三條 lane
（`api.cli lowering emit --lane {python,c99,zig}`），記「過 / 拒絕 + 第一行診斷」。
最後一次：**2026-12-22，HEAD `a922c4b` + 本輪修正（未提交）**，VM 2 核，`cc` 同 `zig 0.15`。

```bash
.venv/bin/python -m api.cli run case.poly
.venv/bin/python -m api.cli lowering emit case.poly --lane c99 --out case.c
```

「拒絕」一律指 `E002 … has no lowering`（能力缺口），唔係 `E003`／`E002` 之前嘅語意錯誤。

## 2. 總表（實測）

`ok` = 該 lane 過；`拒絕` = E002；`⚠` = 過但語意同 reference 唔同。

| 特性 | reference | python | c99 | zig | 登記 |
| --- | --- | --- | --- | --- | --- |
| `?` on `Result` | ok | ok | ok | ok | — |
| `?` on `Option` | ok | ok | 拒絕 | 拒絕 | G-01（EX-023 / EX-034） |
| `yield` generator | ok | ok | 拒絕 | 拒絕 | G-02 |
| `async fn` 同步呼叫 | `E003` 拒絕（2026-12-22） | 同 reference | ⚠ 直接跑，印 `41` | ⚠ 直接跑，印 `41` | G-03 |
| tuple 回傳／`let (a, b) = …` | ok | ok | 拒絕 | 拒絕 | G-04 |
| `iter()` ＋ adapter 鏈 | ok | ok | 拒絕 | 拒絕 | G-05 |
| `{:>5}` `{:05}` `{:#x}` | ok | ok | ok（subset） | 拒絕（spec） | G-06 |
| `{:?}` on `i64`/`bool`/`f64` | ok | ok | ok | ok | — |
| `{:?}` on `str` | `"ab"` | ok | 拒絕 | 拒絕 | G-07 |
| `{:?}` on `Result`/`Option` | ok | ok | 拒絕 | 拒絕 | G-07 |
| `bool` 印法 | `true` | `true` | ⚠ `1` | `true` | G-08 |
| `"x".to_string()` | ok | ok（本輪修） | 拒絕 | 拒絕 | G-09 |
| `{total}` 命名插值 | ok | ok | ok | ok | 已關閉（`e9a128e`） |
| `match` + guard 讀綁定名 | ok | ok（本輪修） | ok | ok | 已關閉（本輪） |
| `Vec::first().unwrap_or(..)` 鏈 | ok | ok（本輪修） | ok | ok | 已關閉（本輪） |
| `#[extend]` on struct / enum / scalar | ok | ok | ok | ok | 已關閉（2026-12-22） |
| `-3 as usize` | 拒絕（range check） | 拒絕 | 拒絕 | 拒絕 | 已關閉（2026-12-22） |
| `for v in vec` | ok | ok | ok（2026-12-23 修） | ok（2026-12-23 修） | 已關閉（本輪） |

## 3. 逐項

優先級：**P0** 阻住出貨 ｜ **P1** 明顯誤導使用者 ｜ **P2** 常見寫法踩到 ｜ **P3** 研究級。
「阻塞」= 有冇擋住「python parity 綠燈」以外嘅事（release、fuzz oracle、CI）。

### G-01 `?` on `Option`（c99 / zig）

- 現況：`E002`，訊息 `? on a value that is not a Result`。reference 同 python lane 已支援。
- 阻塞：**否**（EX-023 / EX-034 已登記，fuzz 會把兩邊一致拒絕算 `both_refuse`）。
- **優先級 P2**，工作量 **3–5 日**：`Option<T>` 已經係 tagged struct，缺嘅只係
  early-return 傳播（`return _pl_none` 對應 C 要 `return (Opt){0}`）＋ `?` 之後嘅 unwrap 點。
  Zig 較易（`error` 之外用 `?T`），約 2 日。

### G-02 generator（c99 / zig）

- 現況：`E002`，`a generator needs a suspended frame, which this lane does not model`。
- 阻塞：**否**（唔在 release 契約內；python 同 reference 兩邊都跑得）。
- **優先級 P3**，工作量 **2–3 週**：要嘛狀態機 transform（把 `yield` 拆成 switch + 保存局部變數），
  要嘛先做「生成器降成 callback」（`for v in g()` 展開成 `g(|v| { … })`），後者 4–6 日但要改前端語意。

### G-03 `async fn` 同步呼叫：reference 拒絕，lane 照跑

- 現況（2026-12-22 重測）：reference 對「把 awaitable 當值用」（算術、`println`、方法呼叫、
  標註成 `i64`）一律報 `E003` 加 `await` 提示，並且唔再印 `<coroutine object work …>`；
  c99 / zig 反而直接跑函式本體，`println(work())` 印 `41`。三邊仍然唔一致，但方向變咗：
  以前係 reference 印物件、lane 印數字；現在係 reference 拒絕、lane 照印。
- 阻塞：**是（方法論上）**——同一個程式 reference 判錯、lane 判對（或反過來），fuzz 會吿
  `stdout_mismatch`，但噪音來源係語意未定，唔係 lane bug。
- **優先級 P1**，工作量 **1–2 日**：喺共享 IR 保留 `is_async`，c99 / zig 對「未 await 嘅 async
  呼叫被當值用」emit 同 reference 一樣嘅拒絕（或喺前端一次過拒絕同步呼叫 `async fn`）。
  真正建模 async（事件迴圈 / 狀態機）**4 週以上**，另開 tranche。
- SPEC：8.23.23（呼叫 `async fn` 得 future，唔係值）、8.23.24（await 語意）。

### G-04 tuple 型別（c99 / zig）

- 現況：`E002`，`(i64, i64) has no C spelling in this lane`。
- 阻塞：**否**。
- **優先級 P2**，工作量 **約 1 週**：tuple 降成匿名 struct（`struct _PlTup_i64_i64 { int64_t f0; int64_t f1; }`），
  配 `let (a, b)`／`p.0` 嘅投影；Zig 用 `struct { f0: i64, f1: i64 }`，兩邊可以共用同一套 IR 改寫。

### G-05 `iter()` 同 adapter 鏈（c99 / zig）

- 現況：`iter` 本身已經 `E002`（`` `iter` on Vec<i64> has no C form ``），所以
  `filter`/`map`/`fold` 根本到唔到。python lane 已齊（`_seq_adapter` + Prelude `_pl_fold` 等）。
- 阻塞：**否**。
- **優先級 P3**，工作量 **2–3 週**：c99 要嘛 eager 降成索引迴圈（`filter`+`map`+`sum` 可以融合成一條 for），
  要嘛做 iterator vtable（大工程）。建議先做「融合成迴圈」呢條路，覆蓋 fuzz 見到嘅九成鏈形狀。

### G-06 格式 spec（c99 / zig）

- 現況：c99 lane 現支援 subset：`{:>5}` `{:05}` `{:x}` `{:#x}` `{:o}` `{:X}` on i64，
  及 `{:>N}` on str；zig 仍 `E002`。
  本輪之前仲差：`split_format` 只認 `{}`，所以連 count 都錯，訊息講「placeholder 數目唔對」——
  呢個係**假診斷**，已修（見 `c99-and-zig-count-only-bare-holes`）。
- 阻塞：**部分**——一條 spec 令成個檔案拒絕，所以 `println!("{:>5}")` 嘅程式喺 c99/zig 完全編唔到。
- **優先級 P1**，工作量 **3–5 日**：
  `{:>5}` → `%5lld`、`{:05}` → `%05lld`、`{:x}` → `%llx`、`{:#x}` → `%#llx`、`{:>5}` on str → `%5s`；
  zig 用 `{d:>5}` / `{x}`。對齊（`<`/`^`）同 float spec 留返 P2。

### G-07 `{:?}` on `str` / `Result` / `Option`（c99 / zig）

- 現況：`E002`。c99 對 `Result` 係 `printing a Result<i64, i64> has no C form`；
  `str` 係 `` the format spec `{:?}` has no C form ``（本輪由「靜靜雞當 `{}` 印」改成拒絕，
  因為 Rust 嘅 `{:?}` 會加引號：`"ab"`，`%s` 會印 `ab`）。
- 阻塞：**否**。
- **優先級 P2**，工作量 **2–3 日**：`str` 只需包一層引號跳脫（`_pl_debug_str`）；
  `Result`/`Option` 要 tag + payload 嘅 debug printer，可以同 G-01 一齊做。

### G-08 `bool` 喺 C99 印成 `1`

- 現況：reference / python / zig 印 `true` / `false`，c99 用 `%d` 印 `1` / `0`。
- 阻塞：**否**，但係 fuzz 真會撞（`println!("{}", flag)`）。
- **優先級 P2**，工作量 **半日**：`conversion()` 對 `bool` 改 `%s`，
  `printf_value` 包 `_pl_bool(v) ? "true" : "false"`。

### G-09 `"x".to_string()`（c99 / zig）

- 現況：`E002`（`` `to_string` on str has no C form ``）。python lane 本輪已補（identity）。
- 阻塞：**否**，但 `docs/tour.md` 嘅 `Err("negative".to_string())` 喺 c99/zig 會拒絕，
  即係 tour 有一段落跑唔到。
- **優先級 P2**，工作量 **半日**：c99 要一個 `_pl_str_clone`（`malloc` + `memcpy`，或者 arena 借位），
  zig 直接回 `try allocator.dupe(u8, s)` 或 slice 借位。做完順手把 tour 嘅 snippet 納入 `make tour` 檢查。

### G-12 `for v in vec`（c99 / zig）—— **已關閉（2026-12-23）**

- 原本登記：`E002`，`for over a non-range iterable`。2026-12-23 逐個 lane 實測之後，
  呢個描述係錯嘅：`for` 本身兩個 lane 都已經支援（c99 走索引、zig 走 `PolyVec.items`），
  真兇係 **vec 字面值嘅型別**：
  - **zig**：`let v = vec![1, 2, 3]`（無註解）被記成 `i64`，`_emit_for` 落到
    `for (v) |x|`，`zig build-lib` 報 "tuple field index must be comptime-known"。
    根因係 parser 把 `vec![a, b]` 降成同 array literal 一樣嘅 `ArrayExpr`，而 zig 只把
    `ArrayExpr` 輸出 `.{ ... }`。已補：`_infer_type` 對 Vec 字面值答 `PolyVec(elem)`，
    `_emit_let` 按註解輸出 `PolyVec(T).from(&[_]T{...})` 或 `[T; N]` tuple，
    `PolyVec` 加 `fn from(source: []const T)`。
  - **c99**：`Vec::new()` 被當 enum variant（`E003 unknown enum variant 'Vec::new'`）。
    已補：`_container_literal` 認 `Vec::new()` / `Vec::with_capacity(..)`，元素型別由
    註解（`_vec_hint`）釘住，無註解就明確拒絕（`Vec::new()` without an annotation）。
  - 順帶修好 zig `println!` 帶洞：`std.debug.print` 以前把 fmt 同參數平鋪、`{}` 原樣
    送出，現在 `_zig_format` 按參數型別換成 `{d}` / `{s}` / `{}` 並組成 tuple。
- 驗證：`/tmp` 探針四支（無註解 vec、`Vec::new()+push+for`、`vec![]` 帶註解、`[i64;3]`）
  兩個 lane 都印出 reference 嘅數；測試在 `tests/test_c99_backend.py`（3 個）、
  `tests/test_zig_containers.py`（3 個，含 println 的 fd 捕獲）。

## 4. 冇登記但已知（唔係缺口，係設計）

- `int("42")` / `float("2.5")`（字串轉數字）：**已對齊**（2026-12-23，SPEC 2.4.17）。
  c99 用 `strtoll` / `strtod`、zig 用 `std.fmt.parseInt` / `parseFloat`，兩邊都先
  剪走前後空白、要求至少一位數字、後面唔可以有殘餘字元，失敗時印返 reference 嘅
  原句（`invalid literal for int() with base 10: '...'`）並 exit 1。唯一差異係寬度：
  reference 用 Python 大整數，lane 係 i64 / f64，超範圍會拒絕而唔會 wrap。
- `int()` / `float()` 收 `Option` / `Result`：**前端 E003 拒絕**（SPEC 2.4.16），
  三邊都唔會見到，所以唔係 lane 缺口；`0d96349493cf` 同 `9e73128963db` 兩個
  fuzz 指紋就係呢個家族。

- `a.map(double)` 具名函式：reference 以 `E003` 拒絕，屬設計（要寫 `|x| double(x)`）。
- `Vec<Vec<i64>>`、`grid.clone()`：reference 端就 `unknown method or field`。
- `items[i]` 用 `i64` 索引：`E001`，要 `usize`。
- `try { }` 只 python lane 有。
- `as usize` 嘅 range check 三邊一致（2026-12-22）：`-3 as usize` 三個 lane 都用
  `value -3 does not fit in usize (target width 64-bit)` 拒絕、exit 1；其他整數 cast
  （`as u8` 等）照 reference 咁 wrap，唔係缺口。

## 5. 下一步建議順序

1. G-03（async 一致拒絕，1–2 日）——最容易止血，同時消一種 fuzz 噪音。
2. G-06（format spec，3–5 日）——最常見嘅「成個檔案編唔到」。
3. G-08（bool 印法，半日）＋ G-09（`to_string`，半日）——兩個半日補兩個真分歧。
4. G-01（`?` on `Option`）——補完之後 c99/zig 同 python 嘅 Result/Option 面就對齊。
5. G-04、G-05、G-07、G-02 按實際需求排。

## G-10: a `for` loop over an `async fn`'s generator

`async fn f() -> AsyncIterator<i64>` builds a real async generator, and the
reference drives it with `asend` / `async for` on the Python API. Plain
`for v in f()` is not part of that protocol: the reference raises
`TypeError: 'async_generator' object is not iterable`, while the lane lowers
the async body to a synchronous generator and walks it. `async fn main` now
runs to completion in the reference, so the entry point is no longer the
blocker; the loop is. Fixing it means either an `async for` in the language or
a lane that emits `async def`, and neither is a hotfix.

## G-11: `?.` on an inferred receiver, then reading the result as a condition

Closed. `let s = "hello"; if s?.contains("ell") { .. }` answered an
`Option<bool>`, and the reference read the wrapper as a condition: `int()
argument must be a string ... not '_Option'`. The chain subject check in
`backends/python/translator.py` only consulted `_known_expr_type`, and a string
literal binding lives in `_string_bindings`, so the subject looked untyped and
the chain was allowed. `_check_chain_subject` now consults `literal_type_name`
and `_string_bindings` too, so `s?.len()` on a `String` is `E014` and the
`Option<bool>` never reaches a condition (SPEC 2.4.20). The condition side is
covered separately by `_require_condition`, which now also reads a declaration
(`fn nothing()`), an empty tuple, and the unit type itself (SPEC 2.4.19).
