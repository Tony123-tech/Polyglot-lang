# Bytecode 後端（第七個後端）— Phase 3

狀態：**Phase 1（值與 frame）、Phase 2（closure）、Phase 3（defer＋generator）已完成**，範圍仍然刻意收窄。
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
```

模組位置：

| 檔案 | 內容 |
|---|---|
| `bytecode/vm.py` | 值（`StructVal` / `EnumVal` / `ClosureVal` / `GeneratorVal`）、`Heap`、`Frame`、opcode dispatch |
| `bytecode/lower.py` | 共用 IR → 平坦指令，逐節點判斷支援與否 |
| `bytecode/backend.py` | `BytecodeBackend`，交俾 registry |
| `tests/test_bytecode_phase1.py` | 39 個測試：math.poly、parity、拒絕路徑、VM 自身 |
| `tests/test_bytecode_phase2.py` | 28 個測試：closure parity、capture 語意、code shape |
| `tests/test_bytecode_phase3.py` | 48 個測試：defer／loop／generator parity、出口次序、code shape |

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

## 3. 明確拒絕（不會靜靜答錯）

| 語法 | 訊息 |
|---|---|
| `match`、`if let`、`while let` | `match` / `if let` / `while let` |
| 標籤跳轉（`break 'a`）、`break value` | 逐項指名 |
| `yield`／`yield from` 喺非 generator 函數內 | `yield outside a generator` |
| 方法呼叫（receiver 唔係 struct、唔係 `Iterator` 的 `resume`/`send`） | `method call` |
| cast、optional chain、index、tuple／array／range／repeat、struct update、`asm` | 逐項指名 |
| 窄整數（`i8`／`u8`／`i16`…）與 `f32`／`f64`、`char` | `narrow integer `i8`` / `float `f64`` |
| 多參數 `print`（格式化） | `` `print` with 2 arguments (formatting) `` |

以上全部喺 **lower 時**以
`unsupported by bytecode backend (phase 3): <what> (at fn:line:col)` 拋出
（`BytecodeUnsupportedError`，承 `NotImplementedError`），程式未跑過一行。

窄整數同浮點之所以要拒：reference lane 對窄整數會 wrap、對 `f64` 用 IEEE 語意，
而 VM 呢一階段把整數留喺 Python 精度。與其靜靜答錯，不如指名拒絕。

另外一種錯誤唔屬「未支援」而係「程式本身錯」：對非 `mut` 綁定賦值會拋
`BytecodeCompileError`，訊息同 reference 的 `E003` 一致
（`cannot assign to immutable binding `b`; declare it with `let mut`）。

## 4. 驗收對應

| 驗收項 | 測試 |
|---|---|
| `math.poly` 的 `add(2, 3)` 回 5（namespace 入口） | `test_math_poly_add_returns_five` |
| CLI 跑出 `5` | `test_cli_run_prints_five_on_the_bytecode_backend` |
| 子集內與 python reference 一致 | `test_parity_with_the_python_lane`（phase 1 12 個、phase 2 12 個、phase 3 27 個程式） |
| 子集外乾淨拒絕 | 各 phase 的 `test_unsupported_constructs_raise_the_phase_message` |
| defer 出口次序（return／break／continue／error／LIFO／巢狀） | `test_defer_order_matches_the_reference_lane` |
| generator 協定（resume／send／yield from／完成後 defer） | `test_generators_match_the_reference_lane` |
| 不動其他後端與 parity 契約 | 只加 registry 分支、`run` 的 `--backend` 選項、新目錄與新測試 |

## 5. 已知差異（唔係 parity 宣稱）

| 情況 | reference（python lane） | bytecode VM |
|---|---|---|
| 有語句的 closure body（`|| { n = n + 1; n }`） | `E003`：a closure body with statements is not supported | 跑得到（VM 有完整 frame） |
| Block 表達式內含 `defer`（`let r = { defer ...; r };`） | `E003`：unsupported statement DeferStmt | 跑得到 |
| 聚合值內的字串 print（`Some("hi")`、`Err("neg")`） | Python repr，用單引號 `Some('hi')` | 用雙引號 `Some("hi")` |
| 多參數 `print`（格式化） | 支援 | 指名拒絕 |
| 窄整數、`f32`／`f64`、`char` | 支援 | 指名拒絕 |

宿主（Python）拿到 closure 係 `ClosureVal`、generator 係 `GeneratorVal`；`heap.objects` 見到同一個物件，
`vm.disassemble("<fn>$cl1")` 可以睇 closure body 的指令。第一行為差異（上表頭兩行）在測試檔內標成 VM-only，
唔當 parity 宣稱。

## 6. 下一階段（未開始）

順序照設計共識：closure ✅ → `defer`／`yield` ✅ → `HOST_CALL`＋`std:time` mock →
`TRACE_LABEL`＋fuzz coverage → GC／序列化／偵錯器。
做完一階、測試綠、commit 之後，先開下一階。
