# Bytecode 後端（第七個後端）— Phase 15

狀態：**Phase 1（值與 frame）、Phase 2（closure）、Phase 3（defer＋generator）、
Phase 4（host call＋`std:time` seam）、Phase 5（TRACE_LABEL＋覆蓋賬本）、
Phase 6（堆可達性賬本／collector＋快照＋探針式偵錯器）、Phase 7（`match`）、
Phase 8（`Vec<T>`）、Phase 9（可序列化 run＋真正 pause／resume 偵錯器）、
Phase 10（`format!`）、Phase 11（`VecDeque` ＋ `HashMap`）、Phase 12（fuzz 整合）已完成**，
範圍仍然刻意收窄。
呢個後端同 `python`／`native`／`wasm`／`jit`／`zig`／`c99` 並列，但**未**列入 `docs/backend-matrix.md`
嘅對齊矩陣，亦**未**成為任何 lane 嘅 golden reference。矩陣只覆蓋原本六個後端；要等 parity
測試肯認之後，先值得加一欄。

## 1. 用法

```bash
.venv/bin/python -m api.cli run prog.poly --backend bytecode
```

```python
from backends import get_backend
ns = get_backend("bytecode", trusted=True).compile(program)
ns["add"](2, 3)                    # -> 5
ns["__vm__"].disassemble("add")    # -> ["[0] LOAD_SLOT 0", ...]

gen = ns["counter"]()              # GeneratorVal
gen.resume()                       # -> EnumVal("Option", "Some", (0,))
gen.send(7)

# host seam：唔注入就用真鐘；測試注入決定性時鐘
from bytecode import MockClock
clock = MockClock()
ns = compile_source("fn now() -> i64 { __time_now_ms() }", host=clock.table)
ns["now"]()                        # -> 1_700_000_000_000
```

模組位置：

| 檔案 | 內容 |
|---|---|
| `bytecode/vm.py` | 值（`StructVal` / `EnumVal` / `ClosureVal` / `GeneratorVal`）、`Heap`、`Frame`、opcode dispatch |
| `bytecode/lower.py` | 共用 IR → 平坦指令，逐節點判斷支援與否 |
| `bytecode/host.py` | host seam：五個 `__time_*` hook、真鐘同 `MockClock` |
| `bytecode/trace.py` | TRACE_LABEL 標籤表、`Trace`、覆蓋賬本同 runner |
| `bytecode/snapshot.py` | 平坦物件圖（heap＋frames）、`encode`／`decode`、決定性 JSON |
| `bytecode/serialize.py` | 可續跑的 run 文件：frames／heap 圖／steps／code digest、`Run.resume()` |
| `bytecode/debug.py` | 探針式偵錯器：步進記錄、breakpoint、stop 快照、`python -m bytecode.debug` |
| `bytecode/fuzz.py` | 差分 fuzz 用嘅比較入口：`compare()` 回一個 verdict，唔會為程式本身嘅錯拋出去 |
| `bytecode/backend.py` | `BytecodeBackend`，交俾 registry |
| `tests/test_bytecode_phase1.py` | 39 個測試：math.poly、parity、拒絕路徑、VM 自身 |
| `tests/test_bytecode_phase2.py` | 28 個測試：closure parity、capture 語意、code shape |
| `tests/test_bytecode_phase3.py` | 48 個測試：defer／loop／generator parity、出口次序、code shape |
| `tests/test_bytecode_phase4.py` | 32 個測試：host seam parity、`MockClock` 決定性、arity E003、指名拒絕 |
| `tests/test_bytecode_phase5.py` | 16 個測試：標籤可達性、動態標籤、行為不變、賬本合併、runner |
| `tests/test_bytecode_phase6.py` | 14 個測試：arena 有界、跨 sweep 存活、程式不可觀測、cycle 終止 |
| `tests/test_bytecode_phase6_debug.py` | 21 個測試：快照形狀、平坦化、往返、breakpoint 時機、runner |
| `tests/test_bytecode_phase7.py` | 26 個測試：`match` parity 18 個程式、拒絕路徑、code shape |
| `tests/test_bytecode_phase8.py` | 24 個測試：`Vec` parity 15 個程式、變更原物件、GC 存活、快照往返、拒絕路徑 |
| `tests/test_bytecode_phase9.py` | 17 個測試：run 文件形狀、digest、跨 VM／CLI 續跑、pause 只行一次、step 恰好一條 |
| `tests/test_bytecode_phase10.py` | 26 個測試：`format!` parity 12 個程式、Display／Debug 分別、code shape、拒絕表 |
| `tests/test_bytecode_phase11.py` | 30 個測試：`VecDeque`／`HashMap` parity 17 個程式、print 形態、相等語意、GC、快照、拒絕表 |
| `tests/test_bytecode_phase12.py` | 17 個測試：`compare()` 六種判定、skip 帶 phase、指令數上限、抽樣開關、`bc:*` 唔入共用 hit set、賬本分檔、CLI 端到端 |

## 2. 支援範圍

- 值：`i64`（`usize`／`isize` 同 reference 一樣保持任意精度）、`bool`、`String`，
  以及 struct、enum、`Option`、`Result` 的聚合值（放喺 `Heap` arena）
- 執行：call frame 堆疊（每個 frame 自己的 operand stack 同 slot）、區域變數、賦值、
  二元／一元運算、`if`／`else`（含 block 尾值）、函數呼叫（含遞迴）、`return`
- 內建：`print`／`println`（單一純值）、`len`（`String`）

Phase 2 加上函數值：

- `|x: i64| x + n` 係真 closure（自己有 frame、有 upvalue 表），可以回傳、可以當參數、可以放喺 struct 欄位
- 普通 closure **以參照捕獲**（`Cell`），即係 reference 的語意：建立後再改外層變數，closure 會見到新值
- `move ||` **以值捕獲**（copy），亦同 reference 一致
- 具名函數當值（`apply(inc, 4)`、`let g = inc;`）＝冇 upvalue 的 closure
- 欄位存 closure（`b.f(4)`）以欄位取出再呼叫
- host 取到 closure 可以直接叫：`ns["mk"](2)(3)`

Phase 3 加上控制流出口同 generator：

- `while`、`loop`、`for i in a..b`、`for v in gen()`（generator 迭代走 `resume()` 協定）
- `break`／`continue`（無標籤、無 `break value` 版；見 §3）
- `defer`／`errdefer`，**體在編譯期變成一份獨立 code block**，由各出口路徑共用一份（唔會逐個出口複製）
- `?`（只限宣告回 `Result` 的函數；成功值直通，錯誤值先跑完出口的 defer 組再 `return`）
- generator：宣告回 `Iterator<T>`／`Generator<T>` 的函數，`yield`／`yield from` 掛起 frame 而唔 unwind

Phase 8 加上序列：

- `Vec::new()`、`vec![a, b]`、`[a, b]`（parser 把 `vec!` 同 array literal 轉成同一個節點，所以係同一個行為）
- 方法：`push`／`pop`／`len`／`first`／`last`／`get`／`contains`／`clone`（`pop`／`first`／`last`／`get` 答 `Option`）
- `v[i]` 取值、`for x in v.clone()`（reference 亦唔接受直接 `for x in v`，所有權規則一致）
- `len(v)`（會 move，同 reference 一樣）、`v == w` 比內容
- 向量係**唯一可變聚合**：`push` 就地在原物件改，VM 唔會為 `push` 重建一個新 `VecVal`
- print 用語言格式：`["a", "b"]`、`[true, false]`、`[P { x: 1 }]`、`[]`

Phase 10 加上 `format!`：

- 模板**必須係字面量**；`{}`（Display）同 `{:?}`（Debug）兩種洞，按模板次序逐個消耗參數
- `{{`／`}}` 係跳脫字面大括號
- `{name}` 具名洞**唔關本後端事**：`expand_inline_args` 喺所有後端之前就把佢換成位置洞＋對應變數，
  所以 `format!("{n}")` 兩邊一樣（連 `format!("{n} {}", 9)` 出 `9 2` 呢個次序怪癖都一樣）
- 降成 `LOAD_CONST`（字面段）＋各參數＋`CONCAT n`；`{:?}` 的洞多一條 `FMT_DEBUG`
- Display 同 Debug 只喺兩個地方分家：字串（Display 冇引號、Debug 有），
  以及 enum payload（Display 走 reference 的 Python repr 出 `Some('hi')`，Debug 出 `Some("hi")`）

Phase 11 加上兩個容器：

- `VecDeque::new()`、`HashMap::new()`；方法：
  - deque：`push_back`／`push_front`／`pop_front`／`pop_back`／`front`／`back`／`len`／`get`／`contains`／`clone`
  - map：`insert`（回傳舊值 `Option`）／`get`／`remove`（都係 `Option`）／`len`／`contains_key`／`keys`／`values`／`clone`
- `d[i]`、`for x in d.clone()`、`for k in m.clone()`（reference 的 map 迭代係**走 key**）
- `keys()`／`values()` 係 `Vec`，所以印語言格式（`["a", "b"]`、`[1, 2]`）；
  **容器本身**卻印 Python `repr`：`VecDeque([0, 1, 2])`、`VecDeque(['a', 'b'])`、
  `VecDeque([P(x=1)])`、`VecDeque([])`、`{'a': 9}`、`{}`、`{1: True}`
- deque 相等係**身分**（兩個內容相同的 deque `==` 係 `false`，因為 reference 用
  `collections.deque`）；map 相等係**內容且唔理次序**（reference 用 dict）
- `get` 由 0 起界：`d.get(-1)` 兩邊都係 `None`
- 兩個都係可變聚合：`push_back`／`insert` 就地改，VM 一個物件；`clone` 係真複本
- `for` 偵測：`VecDeque::clone`／`HashMap::clone` 的回傳型別在型別 pass 內係 `?`，
  所以 `for x in d.clone()` 靠「穿過 `clone` 睇 receiver 型別」認（`_iter_kind`）

Phase 13 加上 `Option`／`Result` 的方法（全部先喺 reference 量過）：

- `Option`：`is_some`／`is_none`／`unwrap`／`unwrap_or`／`map`／`ok_or`
- `Result`：`is_ok`／`is_err`／`unwrap`／`unwrap_or`／`map`／`expect`／`ok`／`err`
- `map` 收 closure，**答的是同一個包裝**：`Some(3).map(|x| x * 2)` 係 `Some(6)`、`None` 係 `None`、
  `Ok(3).map(f)` 係 `Ok(4)`、`Err("bad")` 原樣穿過；closure 只在有值的一邊跑
- `ok_or("gone")`：`Some(v)` → `Ok(v)`、`None` → `Err("gone")`；`ok()`／`err()` 反過來答 `Option`
- `expect("boom")`（只 `Result` 有；`Option::expect` reference 自己都拒，見 §3）
- 兩邊的**錯誤訊息逐字對齊**：``called `Option::unwrap()` on a `None` value``、
  ``called `Result::unwrap()` on an `Err` value: 'bad'``、`boom: 'bad'`；
  只有**類別**唔同（reference 拋 `ValueError`／`RuntimeError`，呢邊一律 `VMError`，同其他 VM 錯誤一樣）
- 印法照 reference：`Some(6)`、`None`、`Ok(4)`、`Err('bad')`、`Some('bad')`
- **鏈式呼叫**：型別 pass 對 method call 的答案係 `?`，所以 `a.map(|x| x).unwrap()` 的
  receiver 型別由「上一層呼叫答咩」推（`method_result_kind`）：`map`→同一個包裝、`ok_or`→`Result`、
  `ok`／`err`→`Option`；答純值的方法（`unwrap` 等）冇下一層，寫 `.unwrap().map(..)` 會被指名拒
- `map`／`expect` 的 closure 呼叫走 `VM.call_value`（開一個 nested frame），
  所以每層 nested `map` 佔一個 Python frame，唔係每個方法呼叫都佔
- `Some`／`None`／`Ok`／`Err` 由方法造出來的都入 arena（`heap.alloc`），同 `ALLOC_ENUM` 一致，
  所以堆的可達性賬本同快照都見到它們
- 明確拒絕（指名）：`Option::expect`、`and_then`／`filter`／`or_else`／`zip` 等冇實作的名、
  參數數目唔對的呼叫（訊息帶 `on an Option`／`on a Result` 同 arity）

Phase 14 加上窄整數、`f32`／`f64`、`char`（全部先喺 reference 量過）：

- 窄整數（`i8`…`u32`）**喺四個地方截斷**，同 reference 一致：
  - 宣告／賦值：`let a: i8 = 200` 係 `-56`、`let b: u8 = -1` 係 `255`
  - 運算結果：`i8 127 + 1` 係 `-128`、`u8 0 - 1` 係 `255`、`i8 100 * 3` 係 `44`；
    連 `let b = a + 1`（冇宣告）都係 `-128`，因為型別 pass 把 `8` 位帶落去
  - 回傳（連尾表達式）：`fn k() -> u8 { 300 }` 係 `44`、`fn h(x: i8) -> i8 { x }` 收 `200` 答 `-56`
  - `as`：`300 as i8` 由變數嚟係 `44`（截斷）；由**字面量**嚟 reference 拋
    `OverflowError: value 300 does not fit in i8 (range -128..=127)`，呢邊同一段文字拋 `VMError`
  - **唔會**截斷：參數（`fn f(x: i8) -> i64 { x as i64 }` 收 `200` 答 `200`）、struct 欄位
  - `i64`／`usize`／`isize` 兩邊都保持任意精度；`i128`／`u128` 指名拒絕（冇 lane 截呢個寬度）
- `f64`：IEEE 語意。`/` 除零**唔會拋**（`1.0/0.0`→`inf`、`0.0/0.0`→`NaN`、`-1.0/0.0`→`-inf`），
  `%` 係 `fmod` 唔係 Python 的 floor-mod（`-5.0 % 2.0` 係 `-1`）；整數除零仍然係
  `division by zero`（同 reference 同一段文字）
- `f64` 印法：Python 拼法但**去掉尾 ``.0``**（`100000.0`→`100000`、`1e15`→`1000000000000000`），
  `1e16`→`1e+16`（Python 自己就係指數式）、`-0.0`→`0`、`NaN`／`inf`／`-inf` 照 reference 的寫法；
  **聚合裡面保留 `.0`**（`P { x: 1.0 }`、`[1.5, 2.0]`）
- `f32` **喺宣告／cast／回傳先窄化，算術本身唔窄**：`let c: f32 = 1.0 / 3.0` 係
  `0.3333333432674408`，但 `let d: f32 = 0.1; println(d + 0.2)` 係 `0.30000000149011613`
  （= 已窄化的 `d` 同 f64 `0.2` 相加）。型別 pass 把 `f32` 答成 `kind='f64'`，
  所以寬度靠宣告拼寫（或 cast 目標）認
- `char`：**自己一個型別**（`CharVal`，裝碼位）。`println('a')` 印 `a`、`["a", "b"]` 帶引號、
  `{:?}` 印 `"x"`；比較按碼位（`'a' < 'b'` true）、`'a' == 97` **false**；
  `'A' as i64`→`65`、`66 as char`→`B`、`'中' as i64`→`20013`
- `char` 的算術同「同數字比大小」**指名拒絕**：reference 喺嗰兩處拋 `TypeError`
  （`'a' + 1`、`'z' < 100`），呢邊唔會靜靜答一個數字
- 混合型別：`1 + 1.5` 係 float、`7 / 2.0` 係 `3.5`、`let b: f64 = 7; b / 2` 係 `3.5`
  （f64 宣告會把整數轉 float）

### `match` 的語意（同 reference 實測對齊）

- scrutinee **只求值一次**，放入一個暫存 slot；之後每個 arm 的測試都從該 slot 重新載入，
  所以任何一條測試失敗時運算堆疊已經平衡，直接跳到下一個 arm
- 測試指令：`TEST_VARIANT (enum 或 None, variant)`、`TEST_STRUCT ty`；抽取指令 `GET_PAYLOAD i`
- `Some`／`None`／`Ok`／`Err` 按葉名判定（reference 的規則就是葉名），用戶 enum 的變體連枚舉型別，
  `PPath` 形式的裸 variant 只比 tag（`code.tag == 'Red'`）
- payload 綁定對 `Option`／`Result` 讀第 0 個 payload、對用戶 enum 讀 `payload[i]`，可以任意嵌套
  （`Some(Some(n))`）
- struct pattern 測型別再綁列出欄位，`..` 忽略；guard 在**綁定之後**求值，讀得到綁定名
- 沒有任何 arm 命中 → **unit**（reference 的 `else: pass`），所以非窮盡 `match` 印 `None`，
  不是 runtime error
- arm body 可以是帶語句的 block，內裡 `return`／`defer` 照 phase 3 的出口規則
- or-pattern 支援，但**帶綁定的 or-pattern 拒絕**：reference 只默默取第一個 alternative 的綁定，
  呢條規則唔值得抄

### defer 的語意（全部按 python reference 實測對齊）

| 情況 | 行為 |
|---|---|
| block 自然結束 / `break` / `continue` / `return` / `?` 錯誤 / 函數尾 `Err(..)` | 全部都會跑該 scope 的 defer |
| 同一 scope 多個 defer | **LIFO**（第三個最後進、最先跑） |
| 巢狀 block | 由內而外跑 |
| error 出口 | 先跑 errdefer 組（LIFO），再跑 defer 組（LIFO）；成功出口只跑 defer 組 |
| `return` 的值 | **先算值，再跑 defer**（所以 `defer { total = total + 255; }` 之後 `return total` 仍然係原本的值） |
| 迴圈 body | 每輪各跑一次（`break` 前那輪照跑） |

`defer` body 內部**再**寫 `return`／`break`／`continue` 會被拒（reference 只出 SyntaxWarning 然後照跑）。

### generator 的語意

- `g.resume()` → `Some(v)`，完成後 `None`
- `g.send(x)` 令掛起中的 `yield` 表達式得到 `x`；`yield from` 會原樣轉送
- `for v in gen()` 同 `while let Some(v) = gen.resume()` 同一個協定
- generator 完成那一程會跑佢 body 的 defer（同普通函數回傳一樣）
- 宣告 `Iterator<T>` 但 body 冇 `yield` → 第一個 `resume()` 就 `None`
- 一個 generator 物件一個 `Frame`；VM 用 list 做 frame stack，`CALL_VALUE` 同 `GEN_RESUME` 都唔靠 Python recursion

Phase 4 加上 host call（`std:time` 的 seam）：

- 五個保留名可以直接叫：`__time_now_ms`、`__time_now_ns`、`__time_monotonic_ms`、
  `__time_monotonic_ns`、`__time_sleep_ms`；lower 出 `CALL_HOST`，callable 由 VM 的 host 表提供
- 參數個數照 `backends/errors.HOST_CALL_ARITIES` —— 兩條 lane 讀同一張表，所以寫錯參數時
  bytecode 出同 reference 一樣的 `E003`（`__time_now_ms expects 0 arguments, got 1`）
- 裸名當值（`let f = __time_now_ms; f()`）→ `LOAD_HOST` 推一個 `HostFn`，`CALL_VALUE` 接住；
  呢個寫法 reference 一樣接受
- `__time_sleep_ms` 只喺 `millis > 0` 才睡，回 unit（`println` 印 `None`），同 reference 一致
- host 表可注入：`compile_source(..., host=...)`、`VM(..., host=...)`、`BytecodeBackend(host=...)`；
  預設係真鐘（`bytecode.host.real_host()`），測試用 `MockClock().table`
- `MockClock` 只喺程式叫 sleep 時前進，所以 `__time_now_ns() == __time_now_ms() * 1_000_000`
  永遠成立，測試可以寫死期望值

## 3. 明確拒絕（不會靜靜答錯）

| 語法 | 訊息 |
|---|---|
| `if let`、`while let` | `if let` / `while let` |
| tuple／slice／range pattern、`x @ pat`、`&pat`、box／macro pattern | 逐項指名 |
| 帶綁定的 or-pattern（`Some(v) \| None`） | `an or-pattern that binds v` |
| `Vec`／`VecDeque`／`HashMap`／`HashSet` 上除上述八個以外的方法（`sort`、`insert`…） | `` `sort` on a vector `` |
| `[value; n]`（`ERepeat`） | `array repeat` |
| tuple literal | `tuple` |
| 標籤跳轉（`break 'a`）、`break value` | 逐項指名 |
| `yield`／`yield from` 喺非 generator 函數內 | `yield outside a generator` |
| 方法呼叫（receiver 唔係 struct、唔係 `Iterator` 的 `resume`/`send`） | `method call` |
| 其他保留 host 名（`__fs_*`、`__http_*`、`__tcp_*`、`__tls_*`；即 seam 表其餘十四個） | `host call '__fs_exists'` |
| cast、optional chain、index、tuple／array／range／repeat、struct update、`asm` | 逐項指名 |
| 窄整數（`i8`／`u8`／`i16`…）與 `f32`／`f64`、`char` | `narrow integer `i8`` / `float `f64`` |
| 多參數 `print`（格式化） | `` `print` with 2 arguments (formatting) `` |
| `format!` 帶寬度／精度等 spec（`{:>5}`、`{:.2}`） | `format! with a spec `{:>5}`` |
| `format!` 的模板唔係字面量（`format!(s, 1)`） | `format! without a string literal template` |
| `format!` 參數數同洞數唔對（少一個／多一個） | `format! with 1 placeholder(s) and 2 argument(s)` |
| 其他巨集（`format_args!`、`println!`…） | `macro `format_args!`` |
| deque／map 上唔在表內的方法（`pop_left`、`clear`…） | `` `clear` on a HashMap `` |
| `Option`／`Result` 上冇實作的方法（`expect` on `Option`、`and_then`、`or_else`…） | `` `and_then` on an Option `` |
| 參數數目唔對的包裝方法（`a.unwrap(2)`） | `` `unwrap` with 1 argument(s) on an Option `` |
| `char` 算術（`'a' + 1`）／`char` 同數字比大小（`'z' < 100`） | `arithmetic on a char (+)`／`comparison of a char with a number (<)` |
| `i128`／`u128` 的宣告、參數或 cast | `wide integer `u128``／`cast to `u128`` |
| `as String` 之類冇數值意義的 cast | `cast to `String`` |
| `HashMap` 用位置索引（`m[0]`） | `index expression` |
| `VecDeque::with_capacity` 類構造器 | `VecDeque::with_capacity` |
| `HashSet`（呢階段完全唔建模） | `HashSet::new` |
| `for (k, v) in m`（tuple pattern；reference 直接 `TypeError`） | `pattern PTuple in `for`` |
| 索引洞 `{0}`（實質喺上游被 expand 成「洞＋額外參數」） | 由上列參數數守衛接住 |

以上全部喺 **lower 時**以
`unsupported by bytecode backend (phase 14): <what> (at fn:line:col)` 拋出
（`BytecodeUnsupportedError`，承 `NotImplementedError`），程式未跑過一行。

窄整數、`f64`／`f32`、`char` 喺 Phase 14 已經落地，所以上面唔再拒；
仍然拒的係 `char` 的算術／同數字比大小（reference 自己拋 `TypeError`）、
`i128`／`u128`（冇 lane 截呢個寬度）、同 `as String` 之類冇數值意義的 cast。

另外一種錯誤唔屬「未支援」而係「程式本身錯」：對非 `mut` 綁定賦值會拋
`BytecodeCompileError`，訊息同 reference 的 `E003` 一致
（`cannot assign to immutable binding `b`; declare it with `let mut`）。

## 4. 驗收對應

| 驗收項 | 測試 |
|---|---|
| `math.poly` 的 `add(2, 3)` 回 5（namespace 入口） | `test_math_poly_add_returns_five` |
| CLI 跑出 `5` | `test_cli_run_prints_five_on_the_bytecode_backend` |
| 子集內與 python reference 一致 | `test_parity_with_the_python_lane`（phase 1 12 個、phase 2 12 個、phase 3 27 個程式） |
| host seam 同 reference 一致（11 個情境） | `test_the_time_seam_matches_the_reference_lane`（phase 4） |
| 寫錯參數出同 reference 一樣的 `E003` | `test_a_malformed_host_call_is_the_shared_e003` |
| 時鐘可注入且決定性 | `test_the_mock_clock_does_not_move_on_its_own`、`test_the_mock_clock_advances_by_exactly_what_the_program_slept` |
| 子集外乾淨拒絕 | 各 phase 的 `test_unsupported_constructs_raise_the_phase_message` |
| defer 出口次序（return／break／continue／error／LIFO／巢狀） | `test_defer_order_matches_the_reference_lane` |
| generator 協定（resume／send／yield from／完成後 defer） | `test_generators_match_the_reference_lane` |
| arena 有界但答案不變（3000 次配置迴圈） | `test_a_loop_does_not_grow_the_arena_without_bound`、`test_the_collector_off_is_the_leak_baseline` |
| 程式可命名的值跨 sweep 仍存活 | `test_a_struct_a_local_holds_survives_and_still_reads`、`test_a_struct_only_a_captured_cell_points_at_is_kept`、`test_a_suspended_generator_keeps_its_frame_across_a_collection` |
| 收集對程式不可觀測 | `test_the_collector_is_invisible_to_the_program` |
| 快照係平坦圖（cycle／共享子物件／generator） | `test_a_struct_that_contains_itself_encodes_as_a_reference`、`test_a_shared_child_appears_once_and_stays_shared`、`test_a_suspended_generator_snapshot_shows_its_parked_frame` |
| 快照可重建 data，遇到 closure／generator 指名拒絕 | `test_scalars_and_enum_payloads_round_trip`、`test_a_closure_encodes_but_is_refused_on_decode` |
| 同一程式快照 JSON 相同（可 diff） | `test_the_same_program_snapshots_to_the_same_json` |
| breakpoint 喺指令**執行前**停、每圈各停一次 | `test_a_breakpoint_stops_before_the_instruction_runs`、`test_a_loop_breakpoint_stops_once_per_pass` |
| 偵錯不改變結果與輸出 | `test_debugging_changes_neither_the_result_nor_the_output` |
| `match` 同 reference 一致（18 個程式） | `test_match_matches_the_reference_lane` |
| `Vec` 同 reference 一致（15 個程式，含 print 格式、巢狀 Vec、generator 內 Vec） | `test_vectors_match_the_reference_lane` |
| `Option`／`Result` 方法同 reference 一致（11 個程式＋鏈式 2 個） | `test_wrapper_methods_match_the_reference_lane`（phase 13） |
| 兩個包裝的錯誤訊息逐字對齊 | `test_the_error_message_is_the_reference_message` |
| 窄整數／`f32`／`f64`／`char` 同 reference 一致（15 個程式） | `test_numeric_values_match_the_reference_lane`（phase 14） |
| fuzz smoke 抽樣到 VM 且冇 VM 側 disagreement | `test_the_smoke_run_samples_the_vm`、`test_no_sampled_case_is_a_bytecode_disagreement`（phase 15） |
| 生成個案只會被指名拒絕，唔會拋其他 exception | `test_every_generated_case_fails_only_by_name` |
| 向量就地可變（一個物件、`push` 唔重建） | `test_one_vector_object_no_copy_on_push` |
| 向量跨 sweep 存活（改過兩次仍讀得到） | `test_push_on_a_collected_vector_is_kept_alive_by_its_slot` |
| 向量入快照並可重建（含巢狀 struct 元素） | `test_a_vector_reaches_the_snapshot_and_decodes` |
| 所有權規則同其他 lane 一致（`E009` 在 lower 前判） | `test_ownership_is_checked_before_lowering` |
| `format!` 同 reference 一致（12 個程式，含具名洞、跳脫大括號、Display／Debug） | `test_format_matches_the_reference_lane` |
| Display 同 Debug 的分別（字串引號、enum payload） | `test_display_drops_quotes_and_debug_keeps_them` |
| `format!` 降成一串 `LOAD_CONST` ＋ 一條 `CONCAT` | `test_the_template_is_lowered_to_constants_and_one_concat` |
| 索引洞在上游被展開（並由參數數守衛接住） | `test_an_indexed_hole_is_expanded_upstream` |
| `VecDeque`／`HashMap` 同 reference 一致（17 個程式） | `test_containers_match_the_reference_lane` |
| 容器 print 形態（Python repr，含巢狀／struct／Option） | `test_containers_match_the_reference_lane`（`deque_print_python_form`） |
| 相等語意（deque 身分、map 內容無序） | `test_containers_match_the_reference_lane`（兩條相等案例） |
| 容器就地可變、`clone` 係複本 | `test_one_deque_object_no_copy_on_push`、`test_one_map_object_no_copy_on_insert` |
| 容器跨 sweep 存活（走 items／pairs） | `test_a_deque_and_a_map_survive_a_collection` |
| 容器入快照並可重建 | `test_a_deque_and_a_map_reach_the_snapshot_and_decode`、`test_a_deque_inside_a_map_snapshots_as_a_reference` |
| 容器標籤可分（唔會誤報做 vec） | `test_the_container_labels_are_traceable` |
| 子集外的 pattern 指名拒絕 | `test_a_pattern_outside_the_subset_is_refused_by_name` |
| 不動其他後端與 parity 契約 | 只加 registry 分支、`run` 的 `--backend` 選項、新目錄與新測試 |

## 5. TRACE_LABEL 同覆蓋率

Phase 5 唔加任何語言構造：加的是**執行期標籤**，用來看一次 run 究竟踩到哪些構造。

```bash
.venv/bin/python -m bytecode.trace prog.poly            # 單一程式
.venv/bin/python -m bytecode.trace build/fuzz/corpus    # 一整個 corpus
.venv/bin/python -m bytecode.trace prog.poly --cache build/fuzz/coverage-bytecode.json
```

```python
from bytecode import Trace, compile_source, TARGETS
trace = Trace()
ns = compile_source(src, trace=trace, stdout=lambda _t: None)
ns["main"]()
sorted(trace.hits)        # ["bc:call:function", "bc:defer:run:error", ...]
trace.coverage()          # 0.0 .. 1.0，分母係 len(TARGETS)
```

設計取捨（寫入 `bytecode/trace.py` 檔頭）：標籤**由已執行的指令推導**，唔係插一條 `TRACE_LABEL`
指令。插入指令會令每份反匯編的 `pc` 全部位移，parity 測試就變成比較另一條指令流；VM 本來就逐條
dispatch，直接由指令命名所跑的構造，資訊一樣，程式零成本，lowerer 同標籤表亦唔需要同步。

- 標籤講**構造**唔講 opcode 編號：`bc:defer:run:error`、`bc:call:host`、`bc:vec:method`、`bc:format:build`、`bc:deque:method`…（38 個）
- 兩個標籤由 frame 狀態決定，同一個 opcode 可以係兩件事：`RUN_DEFERS` 睇 `error_exit` 決定
  normal／error；`YIELD` 第二次踩到係 `bc:gen:resume` 而唔係 `bc:gen:yield`
- 純簿記（`LOAD_SLOT`／`STORE_SLOT`／`DUP`／`POP`…）在表內標成 `None`，唔算構造；**冇表項**的
  opcode 才報 `bc:op:<NAME>`，呢個 catch-all 就係「標籤表落後於 VM」的訊號
- `TARGETS` 係封閉集合，測試要求一個小 corpus 踩得晒全部 38 個標籤——死標籤會靜靜拉低覆蓋率
- 賬本 JSON 形狀同 `tools/fuzz_cache.py` 一致（`targets`／`hits`／`coverage`），但**分開一份**
  （`build/fuzz/coverage-bytecode.json`）：共用那份量的是 python／c99／zig 的 lowering 分支，
  把 VM 的 run-time 標籤撈入去會令「coverage」同時代表兩件事。`tools/` 呢一階段完全冇改。

## 6. 堆與可達性賬本（Phase 6）

先講清楚 collector 喺呢一階段**做咩**：**Python 仍然擁有記憶體**，sweep 唔會釋放任何
Python 物件。它做的是把 VM 自己**已不可達**的聚合由 arena 剔除，`live`／`freed`／`collections`
係賬本數字，唔係 RSS。呢個係刻意選擇：VM 係用 Python 寫嘅，真正嘅記憶體回收交返俾 CPython；
VM 要在此階段證明嘅係「邊啲值仲活著」這件事本身，因為 phase 3 的 generator frame、
phase 2 的 cell、host 持有的值三條路都係「唔喺 frame 上但仍然合法」的引用。

```python
from bytecode import compile_source
ns = compile_source(src)
vm = ns["__vm__"]
vm.gc_threshold = 100      # 預設 10_000；None = 關閉（測試的 leak 基線）
ns["main"]()
vm.heap.live, vm.heap.collections, vm.heap.freed   # 例：50, 28, 2951
vm.collect_now()           # -> 由 host 主動掃一次，回傳今次掃走幾多
```

roots 的定義：

| root | 來源 |
|---|---|
| 活 frame | 每個 `Frame` 的 `slots`、值堆疊、`upvalues` |
| 被驅動的 generator frame | `GeneratorVal.frame`（未完成即仍係 root） |
| host 持有 | `Heap.pin(v)`，`VM.call`／`call_value`／`GeneratorVal.step` 的聚合回傳值自動 pin |

走訪經 `StructVal.fields`／`EnumVal.payload`／`Cell.value`／`ClosureVal.upvalues`／
`GeneratorVal.frame`／`Frame`，用已訪問集合避免 cycle 無限走（測試 `test_the_walk_terminates_on_a_cycle`）。
未知值形狀唔會拋，直接當葉節點行過（`test_an_unknown_value_shape_is_walked_past`）。

觸發點在 dispatch 迴圈的**指令邊界**：`steps % 256 == 0` 且 `len(heap.objects) >= gc_threshold`。
唔喺 handler 中間掃，因為半建成嘅聚合（欄位未填完）喺那一刻可能真係唔可達，掃到就會誤殺。

## 7. 快照同探針式偵錯器（Phase 6b／6c）

### 快照：平坦物件圖

```python
from bytecode import vm_snapshot, to_json
snap = vm_snapshot(ns["__vm__"])      # 程式跑完之後：arena + 賬本 + steps
print(to_json(snap))                  # 決定性 JSON（sorted keys），可以 diff
```

一個 snapshot 有三部分：`heap`（`objects` 的圖）、`pinned`（host 持有的圖）、
`frames`（活 frame 的 `fn`／`pc`／`slots`／`stack`／`upvalues`／`pending`／`error_exit`），
外加 `stats`（`live`／`pinned`／`freed`／`collections`／`gc_threshold`）同 `steps`。

圖**唔係樹**：聚合按首次到訪次序編號，之後一律寫 `{"$":"ref","i":n}`。所以自指 struct、
兩處共用同一個 child、generator 停在自己 slots 入面，三者都只會描述一次而唔會無限遞歸
（`test_a_struct_that_contains_itself_encodes_as_a_reference`）。

`decode` 只重建 **data**（scalar、struct、enum、cell、list），碰到 closure 或 generator 會拋
`SnapshotError`——嗰兩樣係「code＋state」，而 code 唔在快照入面。呢個係刻意拒絕，唔係未做。

### 偵錯器：停止＝拍照後繼續

```bash
.venv/bin/python -m bytecode.debug prog.poly --break add:0 --break main:14 --trace --json
```

```python
from bytecode import Debugger
d = Debugger(ns["__vm__"], breakpoints=["add:0"], when=lambda s: s.frame.slots[0] == 2)
value = d.run()                       # 同 ns["main"]() 一樣的值
d.stops[0].event                      # Event(fn="add", pc=0, op="LOAD_SLOT", depth=2, steps=…)
d.stops[0].snapshot                   # 停嗰一刻的 vm_snapshot
d.ops()                               # trace=True 時：逐條 opcode 名
```

實作方式：`VM.on_step(vm, frames, frame, instr, steps)` 在每個指令邊界、**執行之前**被呼叫
（`pc` 已前移，所以 event 的 `pc` 係 `frame.pc - 1`，即「即將執行」嗰條）。off 的成本就係每步
一個 `is not None`。

- breakpoint 係 `"fn:pc"` 精確匹配，配 `when` predicate 做條件式探針；每圈各停一次，唔會吞
- stop 會帶 `frame`，所以測試可以直接檢查 slots，而 `str(stop)` 用語言格式印非 `None` 的 slot
- `trace=True` 記 `Event` 串（`event_limit` 預設 100 000），`ops()` 直接對得住 `disassemble`
- Phase 6c 當時**未做 pause／resume**：停止＝影快相再繼續。真正互動式 console 要能夠把 frame list
  拎出嚟再放返去，所以留待 phase 9 的可序列化 VM（見 §9）
- `detach()`／`with` 會把 `on_step` 還原成 `None`；`test_debugging_changes_neither_the_result_nor_the_output`
  確定開住偵錯跑出同一結果同一輸出

## 8. 已知差異（唔係 parity 宣稱）

| 情況 | reference（python lane） | bytecode VM |
|---|---|---|
| 有語句的 closure body（`|| { n = n + 1; n }`） | `E003`：a closure body with statements is not supported | 跑得到（VM 有完整 frame） |
| Block 表達式內含 `defer`（`let r = { defer ...; r };`） | `E003`：unsupported statement DeferStmt | 跑得到 |
| 巢狀 enum payload（`Some(E::Custom(3))`） | Python tuple repr：`Some((Custom, 3))` | `Some(Custom(3))` |
| 多參數 `print`（格式化） | 支援 | 指名拒絕 |
| `char` 的算術／同數字比大小（`'a' + 1`、`'z' < 100`） | `TypeError`（char 係 Python 字串） | 指名拒絕，唔會答一個數字 |
| 字面量 cast 越界（`println(300 as i8)`） | `OverflowError`，文字見 §3 | `VMError`，**同一段文字** |
| float 除零 | `inf`／`NaN`（IEEE） | 同 |
| `[T; n]` 與 `[a, b]` | 兩者都是 Python list | `[a, b]` 同 Vec 一個行為（見下） |
| `format!` 的 spec／索引洞／參數數不符 | spec 交 Python `str.format`；短參數表直接 ICE | 指名拒絕（見 §3） |
| 錯誤類別（`None.unwrap()`、`Err(..).expect()`） | `ValueError`／`RuntimeError`（訊息同下） | `VMError`，**訊息逐字相同** |
| `a.ok_or("g").map(|x| x - 1)`（鏈在 Result 上） | `TypeError: '_Result' object is not iterable`（其 `map` 係 `Option` 那個） | 跑得到，答 `Ok(2)`（見下） |
| 對捕獲的 upvalue 呼叫 Vec 方法（`|| v.push(9)`） | 視所有權而定，多數 `E009` | 指名拒絕（`method call`） |

聚合值的 print 已經對齊：struct 欄位照語言格式（`ok: true`、`name: "yo"`），
enum payload 照 reference 的 Python repr（`Some(True)`、`Err('boom')`），
向量照語言格式（`["a", "b"]`）。

`[1, 2]` 同 `vec![1, 2]` 係同一個 IR 節點，而 reference 把 `[T; n]` 都當 Python list，
所以本後端對 array literal 亦一律建 `VecVal`。呢個係**語言層面**兩邊共有的化簡，
唔係 VM 自己把固定長度陣列降格；`[value; n]`（repeat）仍然指名拒絕。

`ok_or(..).map(..)` 一項係本後端**刻意唔跟**的 reference 行為：reference 的 `ok_or` 交出
`_Result`，但 `map` 落到 `Option` 的實作，於是直接 `TypeError`。原始碼寫的係「先轉 `Result` 再 map」，
本後端照做，測試檔把該 case 標成 VM-only（`test_ok_or_then_map_is_vm_only`），唔算 parity 宣稱。

宿主（Python）拿到 closure 係 `ClosureVal`、generator 係 `GeneratorVal`、裸 host 名係 `HostFn`；`heap.objects` 見到同一個物件，
`vm.disassemble("<fn>$cl1")` 可以睇 closure body 的指令。第一行為差異（上表頭兩行）在測試檔內標成 VM-only，
唔當 parity 宣稱。

## 9. 可序列化 run 同互動式偵錯器（Phase 9）

Phase 6b 的快照**故意唔重建 code**（closure／generator 會拋 `SnapshotError`）。Phase 9 係另一半：
把整部機器寫低，再喺**全新 VM** 用同一份原始碼重建，然後由同一個 `pc` 續跑。

```python
from bytecode import Interactive, load_run, save_run, program_digest, to_json

session = Interactive(ns["__vm__"], breakpoints=["main:8"], source=src).start()
session.continue_()                       # 停喺 main:8 之前，指令尚未執行
doc = save_run(session.vm, session.frames, source=src)
to_json(doc)                              # 決定性 JSON：同位置同文字
run = load_run(json.loads(to_json(doc)))  # 新 VM，由 doc["source"] 重新 lower
run.resume()                              # 續跑，同一次直跑答案一樣
```

| 部分 | 內容 |
|---|---|
| `frames` | 每個 frame 的 `fn`／`pc`／`slots`／`stack`／`upvalues`／`pending`／`continuations`／`delegate`／`sent`／`yield_pc`／`error_exit` |
| `nodes` | 同快照一樣的平坦值圖，但 `closure`／`generator`／`frame` 係**可重建**的節點（唔再拒絕） |
| `program` | `program_digest()`：code＋slot 數＋upvalue spec＋defer 入口的 sha256 前 16 位 |
| `steps` | 已執行的指令數，續跑會照樣累加（`step_limit` 唔會被 reset 偷偷放寬） |
| `source` | 呼叫時傳入才有；冇就 `load_run` 要你另外交 `vm=` 或 `source=` |

`source=` 參數**優先於**文件內的一份：所以「程式改過之後再 load」會撞到 digest 而被拒
（`this run belongs to a different program`），唔會靜靜跑另一個程式。
digest **唔包行號**：加個註解唔會令舊 run 失效，改一條指令就會。

### 真 pause／resume

```bash
.venv/bin/python -m bytecode.debug prog.poly --interactive      # bc> 提示符
.venv/bin/python -m bytecode.debug prog.poly --steps 6 --save run.json
.venv/bin/python -m bytecode.debug prog.poly --load run.json --interactive
```

指令：`s [n]`、`c`、`bt`、`slots`、`p N`、`stack`、`dis [fn]`、`b FN:PC`、`heap`、`snap [FILE]`、
`save FILE`、`load FILE`、`q`。

機制：hook 喺指令邊界 `raise Pause`，`Pause` 帶住 frame list 離開 dispatch 迴圈——未入 handler、
未 pop frame、未 push 值，所以狀態係完整嘅。**pc 會回捲到該指令**，令續跑真係由它開始。

兩個踩過的坑，都係「唔回捲就錯，回捲得唔對就死循環」：

- `Pause.event` 要**凍結** `pc`：frame 一續跑 `pc` 就變，讀 live 值會報錯位置
- 續跑第一條指令唔可以再停：`_resume_skip` 令 resume 之後的第一次 hook 直接放行，
  否則同一個 pause 會自我重播無限次（測試 `test_the_instruction_the_pause_stopped_on_runs_once_not_twice`）

## 10. Fuzz 整合（Phase 12）

第七個後端而家係 `tools/fast_fuzz.py` 嘅**第三個意見**：

```bash
.venv/bin/python tools/fast_fuzz.py --cases 500 --bytecode-every 4 \
    --cache build/fuzz/coverage.json --bytecode-cache build/fuzz/coverage-bytecode.json
# 或者對一支 corpus
.venv/bin/python tools/fast_fuzz.py --corpus-dir build/fuzz/corpus --bytecode-every 1
```

問法同 `--c99-every` 唔同，所以兩個都留：C99 係「同一個 IR、第二個 emitter 讀成點」，
bytecode 係「**同一份 source**、另一個後端讀成點」——佢自己有一條 lowerer，唔經共用 IR。
只抽樣已經 agree 嘅個案（兩條 lane 未傾好之前，第三個答案只會模糊邊一對出錯）。

### 四種判定

| `compare()` 回 | 意思 | 報告點計 |
|---|---|---|
| `agree` | stdout（連回傳值那一行）同 reference 一樣 | 計入 sampled |
| `skipped` | `BytecodeUnsupportedError`：子集以外，訊息同 `phase` 一齊帶返嚟 | `bytecode_skipped`，**唔係** bug |
| `stdout_mismatch` / `runtime_crash` / `compile_crash` | 真係答錯、炸咗、或者拒得冇名 | `candidate`，kind `bytecode_<k>`，層數 5 |
| `budget_exceeded` | 撞到 VM 嘅 **step limit**（唔係 wall clock） | 記錄用，唔當 hang |

hang 用指令數而唔用秒：`VM(step_limit=)` 一直都有，抽樣用 `DEFAULT_STEP_LIMIT = 200_000`；
同一支程式同一份上限，答案就一樣，唔會因為 host 忙就變成 bug（C99 那邊就係要
`_confirm_hangs` 二次確認）。

### 標籤分檔

`bc:*` 係呢個後端自己嘅標籤（§5 的 38 個）。佢哋**唔入** `fuzz_cache` 嘅共用 hit set，
係寫去 `build/fuzz/coverage-bytecode.json`（`bytecode.trace.DEFAULT_CACHE`，
`--bytecode-cache` 可以改）。理由：共用賬本係用嚟比較其餘六條 lane 嘅覆蓋率，
一條只有第七個後端到得了嘅標籤放進去，會令「對齊」變成自欺。policy 層面
（`fuzz_oracles.evaluate(..., bytecode=True)`）都係同一條規矩：標籤只放
`verdict.extra["bytecode_hits"]`，唔碰 `verdict.hits`。

### 老實講嘅限制

子集仍然窄，一個隨機 campaign 抽樣多數會落 `skipped`（例如多參數 `print`、`if let`）。
所以 CLI 那條端到端測試用兩支在子集內嘅 corpus 程式（`a.poly`／`b.poly`），
唔用隨機個案：抽樣測試若果「有時先跑到」，就只係擲毫。skip 數係一個**度量**，
phases 落地時佢會跌，跌唔跌得落去就係下一個階段嘅進度。

### Smoke（Phase 15）

細而決定性的一次跑，用嚟釘住「wiring 仲work、VM 跑到的地方仍然 agree」：

```bash
.venv/bin/python tools/fast_fuzz.py --cases 120 --seed 20261230 --workers 2 \
    --bytecode-every 1 --no-global-record --bytecode-cache build/fuzz/cov-smoke.json
```

同一個 seed 同 case 數重跑兩次，答案一模一樣：**95 sampled（agree=40、skipped=55）、
23 個 `bc:*` 標籤**。`tests/test_bytecode_phase15.py` 就係釘這個：sampled > 0、
`agree=`／`skipped=` 兩邊都非零、`kinds:` 行冇 `bytecode_*`（即冇 VM 側 disagreement）、
ledger 係自己一份而且冇 `bc:op:*`（冇未登記 opcode 跑過）、
以及每個生成個案**只會因為指名而被拒**（唔會拋其他 exception）。

skip 的 55 支唔係缺陷，係子集邊界，理由可以逐個數得出來：對
`iter_cases(20261230, 120)` 逐支 lower，87 支落在子集外，最多係
`println!` 巨集 17、optional chain 9、不知名 method call 8、`if let` 6、`while let` 5、
let-else 4、`raise` 4，然後一條長尾。這條數字係下一階段該做邊個的依據。

## 11. 下一階段（未開始）

順序照設計共識：closure ✅ → `defer`／`yield` ✅ → `HOST_CALL`＋`std:time` seam ✅ →
`TRACE_LABEL`＋覆蓋賬本 ✅ → 堆可達性賬本 ✅ → 快照＋探針式偵錯器 ✅ → `match` ✅ → `Vec` ✅ →
可序列化 run＋pause／resume 偵錯器 ✅ → `format!` ✅ → `VecDeque`／`HashMap` ✅ →
fuzz 整合 ✅ → `Option`／`Result` 的方法 ✅ → 窄整數同 `f32`／`f64`／`char` ✅ →
differential fuzz smoke ✅。未做（按 smoke 的 skip 排序）：`println!` 巨集、optional chain、
`if let`／`while let`／let-else、`raise`／`catch` 的其餘形狀、多參數 `print`、`HashSet`、`m[0]`；
pause 只限指令邊界，host call 或 handler 中間唔可以停（決定性理由見上）。

`PHASE` 由 `phase 9` 起跳到 `phase 10`（`format!`），再升到 `phase 11`（兩個容器）；
Phase 12 冇改動任何構造，所以 `PHASE` 冇動；Phase 13 加了 `Option`／`Result` 的方法，升到
`phase 13`；Phase 14 加了窄整數、`f32`／`f64`、`char`，升到 `phase 14`——那個字串講的是**子集版本**，
唔係發佈編號，測試同拒絕訊息唔應該為工具鏈改動而跳版。「未支援」訊息講的就是當前子集版本。
測試讀 `PHASE` 而非硬編字串，之後每次升 phase 都唔需要改測試。
做完一階、測試綠、commit 之後，先開下一階。
