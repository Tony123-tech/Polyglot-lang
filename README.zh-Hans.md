<!-- md-i18n-meta: source=README.md lang=zh-Hans sha=15061f0b4a02 -->
# polyglot-lang

<!-- md-i18n-switcher: begin -->
[English](README.md) · [繁體中文](README.zh-Hant.md) · [简体中文](README.zh-Hans.md) · [日本語](README.ja.md)
<!-- md-i18n-switcher: end -->

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Tests](https://img.shields.io/badge/tests-6534%20passing-brightgreen)
![Backends](https://img.shields.io/badge/backends-6-informational)
![License](https://img.shields.io/badge/license-MIT-green)

**写一个小而带类型、带内存检查的库——然后在原本的 runtime 里调用它。
Python、C99 和 Zig 是走出去的门，不是要你搬进去的目的地；不需要 Rust 工具链，
不需要 `Cargo.toml`，也没有构建步骤。**

## 标星历史

[![Star History Chart](https://api.star-history.com/chart?repos=tony123-tech/polyglot-lang&type=date&legend=top-left)](https://www.star-history.com/?repos=tony123-tech%2Fpolyglot-lang&type=date&legend=top-left)

## 快速开始

```sh
pip install polyglot-lang
polyglot new myapp
cd myapp && polyglot run main.poly     # hello / 2 words / fib(20) = 6765
```

第一次用？从[五分钟导览](docs/tour.md)开始——print、if let、迭代器和 GUI，每步一个文件。

`polyglot run` 只需要 Python 3.10 或更新，别的什么都不需要。`polyglot build`
另外需要 `cargo` 和 `rustc`；两个都没有就跳过它。

**这门语言适合谁：** 想给共享逻辑留一个安全落脚点——显式类型、用
`Option`/`Result` 代替 `None` 和异常、整数宽度可预期——又不想把整个应用搬进
另一门语言的开发者。

**（目前还）不适合谁：** 今天就要上线大型生产服务的团队。语言还年轻，标准库还
小，原生这条线还在定型。这个月就要生产级成熟度的话，请用 CPython、Numba 或
Polars。

> **之前：** 逻辑住在 Python，C 要用就再改写成 Rust。
> **之后：** 写一次 `math.poly`；`polyglot export --backends python,c99 --run`
> 写出 `math.py` 和 `math.c`／`math.h`，编译 C 再执行。两边调用同一个库。

## 在原有的技术栈里调用它

共享逻辑写一次；runtime、工具链和生态照旧保留：

```polyglot
// examples/ffi/math.poly
pub fn add(a: i64, b: i64) -> i64 {
    a + b
}
```

`pub fn` 就是导出面。哪些类型可以过界写在 [docs/ffi.md](docs/ffi.md) 里，而
`polyglot export examples/ffi/math.poly --out-dir build/ffi` 会写出
`math.py`、`math.c`／`math.h` 和 `math.zig`；`polyglot build
examples/ffi/math.poly --all` 一条命令做齐。Python 模块在测试里 import 并
真正调用；C 源码在测试里编译**并执行**，CLI 用 `polyglot export ... --backends
c99 --run` 做同一件事。C99 头文件带纯量、`String`、`Vec<i64>`、`Option<i64>`、
`Option<usize>`、`Result<i64, i64>`、`Result<i64, String>`，以及字段为纯量的
`#[repr(C)]` struct。能力矩阵——Python 带齐合约定型别，Zig 是源码但这台机器
没有 toolchain——写在 `docs/ffi.md`，所以这一页只声称 exporter 真的写得出
东西。

## 它的不同之处

- **所有权会拒绝，而且只拒绝一次。** `E009` 抓住 use-after-move、二次 drop 和
  借用与移动的冲突。判断在任何后端运行之前由同一趟共享 pass 做出，所以 Python
  和原生后端不可能对同一段程序有两种说法。
- **六个后端，一个 CLI。** Python 在哪都能跑，不需要工具链；原生编译成 PyO3
  扩展；WASM、Zig 和 C99 是要自己打开的研究模式，它们的限制写在文档里，而不是
  被一句「支持」带过去。
- **语言边界有测试，不是口头声明。** 标量 `&mut` 写回调用方、嵌套 struct
  pattern 和 or-pattern guard、`fn(A) -> R` 作为参数和局部值、`std::cmp` 两值
  比较、UTF-8 字节 `len`，都在声称支持的后端上真正运行；list/dictionary
  comprehension 也会在 Python 和 native 上 lower 成经过测试的 iterator chain。
  逐后端矩阵和拒绝清单在 [docs/language-edges.md](docs/language-edges.md)。
  [docs/language-edges.md](docs/language-edges.md)。
- **print 是语言的一部分。** `print(1, "hello", true)`、
  `print(1, 2, 3, sep = " | ", end = "!")`、`print("x = {x}")`、
  `print("sum = {a + b}")`、写往 stderr 的 `eprint`，以及查看结构的
  `print_debug`，都是内建调用形式，不是后端自己猜的 helper。`std:fmt` 的
  `Display` / `Debug` 提供自定义输出；`try_print` / `try_eprint` 返回
  `Result<(), IOError>`，可处理写入失败。参数以借用方式传入，所以同一个值打印两次
  合法；结尾没有换行的输出会在退出前 flush。Python、native、c99 和 wasm 对
  布尔、浮点和共同标量子集输出一致。见 [SPECIFICATION.md](SPECIFICATION.md) 8.27。
- **底层没有 toolkit 的 GUI stack。** `std:gui` 是 opt-in：packed-ARGB 软件
  raster、内嵌 8x8 bitmap 字体与外部 `.fnt`/XBM/BDF 字体加载器、panel/label/button/text-box 树，连 column/grid
  布局、拖拽手势、tween 动画、渐变、hit testing、focus、键盘路由和 PPM 截图。`polyglot window` 通过 C presenter 打开真正的 X11
  窗口；Win32 和 Cocoa presenter 是为各自平台准备的源码。见
  [docs/std-gui.md](docs/std-gui.md)。
- **有真实含义的布局属性和真正的 C ABI。** `#[repr(C)]` 和 `#[repr(packed)]` 在
  Rust、C99 和 Zig 上决定声明顺序；`union` 让一份存储有几种标量视图；`#[no_mangle]`
  和 `extern "C"` 导出和导入真正的 C 符号，测试用 `nm -D` 加第二个翻译单元守住这
  一点。Python 保留 dict 语义，WASM 拒绝它无法建模的东西，`#[repr(transparent)]`
  在任何原生后端输出之前先被验证。
- **借鉴来的设计，如实标注。** Gleam 式全 ADT、Elixir/OTP 式 actor、Mojo 式值语义
  都在纯 Python 里建模并测试。它们不会调用真正的 Gleam、Mojo 或 MLIR 工具链，
  文档写明了这一点。
- **一份会承认自己还没做什么的规格。** 第 13 节标为路线图，WASM 后端被称为「只做
  计算」，10.58 写明后端对等性在哪里停止。
- **默认英文，八个目录随叫随到。** 诊断区块和 `explain` 默认打印英文；`--lang
  zh-Hant`（或 `zh-Hans`、`ja`、`es`、`ru`、`hi`、`yue`）可以切换，翻译框下面
  仍然逐字保留编译器自己的那句话。
- 类型在编译期检查；绑定除非写了 `let mut`，否则不可变。稳定码 `E001`、`E002`、`E003`、`E004`、`E005`、`E006`、`E007`、`E008`、`E009`、`E010`、`E011`、`E012`、`E013`、`E014`、`E015`、`E016`、`E017`、`E018`、`E019`
  各带修复提示（`polyglot explain E001`），LSP 发布同一套诊断。FFI 检查
  `FFI001`-`FFI005` 是导出接口的发现，不是运行时错误。

> **如实说明的限制，放在最前**
> 只支持 Python `3.10`+，因为更旧的解释器没有那些语法 ·
> Python 后端跑递归 `fib` 比 CPython 慢约 15 倍 ·
> WASM 是 `i64`/`bool` 只做计算 · Zig 索引不做检查，越界读是未定义行为 ·
> 研究面不在 Tier 1 对等契约之内。每个限制为何存在、什么能抬高 Python 下限，
> 见 [docs/compatibility_plan.md](docs/compatibility_plan.md)；*tier*、*parity*
> 和 *bounded NLL* 等术语的定义在 [docs/glossary.md](docs/glossary.md)。

## 接下来读哪里

- [SECURITY.md](SECURITY.md) —— 采用任何东西之前先读：威胁模型、已知的不完整
  （有界借用检查、保守终止证明、后端宽度）、宿主语言泄漏，以及为什么内置沙箱
  不是隔离边界。
- [GUIDE.md](GUIDE.md) —— 从第一个文件到所有权，一步步的教程。
- [SPECIFICATION.md](SPECIFICATION.md) —— 语言规格。
- [docs/cli.md](docs/cli.md) —— 每个命令、它的旗标，以及验证命令。
- [docs/autofix-bot.md](docs/autofix-bot.md) —— 严格 pylint 审计与保守、经 AST 验证的修补器，以及所有它拒绝改动的路径。
- [docs/backends.md](docs/backends.md) —— 后端层级、对等表、Zig/C99 子集、
  平台边界、已知限制。
- [docs/generators.md](docs/generators.md) —— `yield`/`resume`/`send`、`yield from`、四条 lane 的运行时，以及 tuple 元素边界。
- [docs/architecture-boundaries.md](docs/architecture-boundaries.md) —— core 在哪
  结束、实验框架从哪开始、真正的拆分该按什么顺序做，以及 `make boundaries` 守住
  的 import 规则。
- [docs/r2/](docs/r2/README.md) —— Round 2 提案，写于写代码之前：computation
  expressions（已落地，SPEC 15）、structural conformance、lazy streams 和
  `#[tracing]`。
- [docs/round1/](docs/round1/README.md) —— 五个 Round 1 人机工学切片、已落地状态、各后端边界和唯一未收的 zig 缺口。
- [docs/triage.md](docs/triage.md) —— 标签分类法，以及比标签更要紧的四条规则。
- [docs/antibug/rules.md](docs/antibug/rules.md) —— 100 条防 bug 规则，每条标为
  `auto`（由 `make antibug` 强制）或 `review`（由审查者判断），每条都对应本
  项目真犯过的一个错。
- [docs/bug-records.md](docs/bug-records.md) —— 与每个 `NOTES.md` 缺陷并排的
  `<!-- BUG: id -->` 区块、`make bug-index` 验证什么，以及
  `tools/corner_cases.py` 如何把每个区块展开成原本就能抓到它的案例
  （`make corner-cases`）。
- [bench/README.md](bench/README.md) —— 四个 benchmark 工作负载、各自测量什么，
  以及为什么 checksum 比计时更重要。
- [docs/error-codes.md](docs/error-codes.md) —— `E001`–`E019`，附含义和 SPEC 条款。
- [docs/spec-16-region-gc.md](docs/spec-16-region-gc.md) —— 实验性的 Region-GC
  模型：两个 region、一条放置规则、它必须拒绝的反例，以及在 collector 出现之前
  守住这些规则的 `E018` 检查。
- [docs/cheatsheet.md](docs/cheatsheet.md) —— 一页纸，放在编辑器旁边。
- [examples/README.md](examples/README.md) —— 与测试并排的可运行示例。
- [NOTES.md](NOTES.md) —— 设计决定、逐批历史和 bug 教训（包括隔离级别和
  `X-Trusted-Token` 的 Security 一节）。

第一次来？先看[五分钟导览](docs/tour.md)，再读 [GUIDE.md](GUIDE.md) 走更长的路。

**当前测试状态：** 6534 passed, 5 skipped, 874 deselected
（`pytest -q`，收集 7431 个之中跑 6557 个，另有 3 个 `xfail`；2026-12-30 在
`5120e25` 一次全量跑过，
8 核 VM 上 `-n auto` 用时三十三分钟，`cargo` 能在 `PATH` 找到。
该树 6557 个里有 15 个失败，逐条列在 SPEC 12.1 的 known reds：
13 个在 Zig lane 和 native `std:path/time`，1 个在 fuzz 闸，1 个是
`docs/skipped-items.md` 记着的 `defer` 次序差异——所以 badge 只写 pass 数，不把闸当成绿）。由 bug 记录
生成的 63 个案例已计入：bug 开着时它们跑成 `xfail`，修好后即通过；探测 R1/R2
面时找到的六条记录，规则落地后在 `tests/test_probe_regressions.py` 跑成普通
测试。Slow lane 选 750 个案例；VM 上 `PATH` 里有 cargo 的那次报告
742 passed, 5734 deselected、5 skipped，其中三个案例是 native（cargo + pyo3）的缺口，记录在 NOTES 未修——rustc 1.97 改变
了某条消息的措辞，另外两个需要一个 VM 没装的 wasm 运行时。仅限平台的 JIT
（`-m jit`）和依赖宿主的（`-m integration`）套件默认 deselected，在各自的 job
里运行。

MIT 许可证 —— 见 [LICENSE](LICENSE)。
