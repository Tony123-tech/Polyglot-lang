# Bytecode 後端（第七個後端）— Phase 1

狀態：**Phase 1 已完成，範圍刻意收窄**。呢個後端同 `python`／`native`／`wasm`／`jit`／`zig`／`c99` 並列，
但**未**列入 `docs/backend-matrix.md` 嘅對齊矩陣，亦**未**成為任何 lane 嘅 golden reference。
矩陣只覆蓋原本六個後端；要等 phase 1 穩定、parity 測試肯認之後，先值得加一欄。

## 1. 用法

```bash
.venv/bin/python -m api.cli run prog.poly --backend bytecode
```

```python
from backends import get_backend
ns = get_backend("bytecode", trusted=True).compile(program)
ns["add"](2, 3)          # -> 5
ns["__vm__"].disassemble("add")   # -> ["[0] LOAD_SLOT 0", ...]
```

模組位置：

| 檔案 | 內容 |
|---|---|
| `backends/bytecode/vm.py` | 值（`StructVal` / `EnumVal`）、`Heap`、`Frame`、opcode dispatch |
| `backends/bytecode/lower.py` | 共用 IR → 平坦指令，逐節點判斷支援與否 |
| `backends/bytecode/backend.py` | `BytecodeBackend`，交俾 registry |
| `tests/test_bytecode_phase1.py` | 40 個測試：math.poly、parity、拒絕路徑、VM 自身 |

## 2. Phase 1 支援範圍

- 值：`i64`（`usize`／`isize` 同 reference 一樣保持任意精度）、`bool`、`String`，
  以及 struct、enum、`Option`、`Result` 的聚合值（放喺 `Heap` arena）
- 執行：call frame 堆疊（每個 frame 自己的 operand stack 同 slot）、區域變數、賦值、
  二元／一元運算、`if`／`else`（含 block 尾值）、函數呼叫（含遞迴）、`return`
- 內建：`print`／`println`（單一純值）、`len`（`String`）

## 3. 明確拒絕（不會靜靜答錯）

| 語法 | 訊息 |
|---|---|
| closure、函數當值 | `a function used as a value (closure)` |
| `defer` / `errdefer` | `defer` |
| `yield` / `yield from` | `yield` |
| `while` / `for` / `loop` / `while let` | `while loop` 等 |
| `match`、`if let` | `match` |
| `?`、方法呼叫、cast、optional chain、index、tuple／array | 逐項指名 |
| 窄整數（`i8`／`u8`／`i16`…）與 `f32`／`f64`、`char` | `narrow integer `i8`` / `float `f64`` |
| 多參數 `print`（格式化） | `` `print` with 2 arguments (formatting) `` |

以上全部喺 **lower 時**以
`unsupported by bytecode backend (phase 1): <what> (at fn:line:col)` 拋出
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
| 子集內與 python reference 一致 | `test_parity_with_the_python_lane`（12 個程式 × 多組參數） |
| 子集外乾淨拒絕 | `test_unsupported_constructs_raise_the_phase_message`（10 項） |
| 不動其他後端與 parity 契約 | 只加 registry 分支、`run` 的 `--backend` 選項、新目錄與新測試 |

## 5. 下一階段（未開始）

順序照設計共識：closure → `defer`／`yield` → `HOST_CALL`＋`std:time` mock →
`TRACE_LABEL`＋fuzz coverage → GC／序列化／偵錯器。
在 phase 1 合併並驗證之前，唔應該開下一階段。
