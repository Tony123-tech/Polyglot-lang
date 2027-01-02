"""
AST -> Rust source code generator for the native backend.

Supports (v2 native, N2b):
- free functions with #[pyfunction]
- basic types: integers, floats, bool, String, &str
- Vec<T> with push / pop / len / index
- struct + #[pyclass]
- impl methods + #[pymethods] / #[new]
- expressions & control flow: if / while / for / loop / match
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import fields as dataclass_fields
from dataclasses import is_dataclass
from typing import ClassVar

from backends.errors import (
    HOST_CALL_ARITIES,
    InvalidIntegerParseLiteralError,
    LiteralTypeError,
    TranslateError,
    UnsupportedNativePatternError,
    check_host_call_arity,
    is_valid_i64_literal,
    literal_type_name,
    reject_pattern_macro,
    scalar_family_mismatch,
)
from compiler.analysis.match_diagnostics import warn_match_issues

# Names the python lane answers itself. `std` has no such member, so the
# native lane names the item instead of emitting a call rustc cannot resolve.
# Paths the python lane answers itself: `json::parse`, the byte buffers and
# the builtin error constructors have no `std` counterpart under that spelling.
PYTHON_LANE_ONLY_PATHS = frozenset(
    {
        ("json", "parse"),
        ("json", "stringify"),
        ("JSON", "parse"),
        ("JSON", "stringify"),
        ("ArrayBuffer", "new"),
        ("Buffer", "new"),
        ("DataView", "new"),
        ("Error", "new"),
        ("TypeError", "new"),
        ("RangeError", "new"),
        ("SyntaxError", "new"),
        ("ReferenceError", "new"),
        ("EvalError", "new"),
        ("URIError", "new"),
    }
)

PYTHON_LANE_ONLY_METHODS = frozenset(
    {
        "slice",
        "includes",
        "to_reversed",
        "to_sorted",
        "with_index",
        "char_at",
        "pad_start",
        "pad_end",
        "to_lower",
        "to_upper",
        "replace_all",
        "every",
        "find_last",
        "find_last_index",
        "reduce_right",
        "drop",
        "to_array",
        "to_string_base",
        "to_fixed",
        "to_exponential",
        "to_precision",
    }
)
from compiler.analysis.monomorph import monomorphize
from compiler.analysis.struct_order import order_struct_declarations
from compiler.core.asm_spec import AsmError, parse_asm, require_assembler

#: Round-1 collection surface that only the python lane implements. The
#: native lane rejects these by name instead of emitting a method rustc
#: cannot resolve, so the gap is loud rather than silent (SPEC 1.7).
ROUND1_PYTHON_ONLY_METHODS = frozenset(
    {
        "drop_while",
        "each_cons",
        "each_slice",
        "chunk_while",
        "group_by",
        "tally",
        "interleave",
    }
)


from compiler.core.ast_nodes import (
    ArrayExpr,
    Assign,
    Attr,
    Await,
    Binary,
    Block,
    Break,
    Call,
    Cast,
    CatchBlock,
    Closure,
    CompoundAssign,
    ConstDecl,
    Continue,
    EnumDecl,
    ExceptionDecl,
    Expr,
    ExprStmt,
    Field,
    FnDecl,
    FnParam,
    For,
    GuardCond,
    GuardLet,
    Ident,
    IfExpr,
    IfLet,
    ImplBlock,
    Index,
    Item,
    ItemStmt,
    LetStmt,
    LitBool,
    LitChar,
    LitFloat,
    LitInt,
    LitStr,
    Loop,
    MacroCall,
    MatchArm,
    MatchExpr,
    MethodCall,
    ModDecl,
    Node,
    OptChain,
    OptionNone,
    OptionSome,
    Paren,
    PatBinding,
    PatBox,
    PatConst,
    PatEnum,
    Path,
    PatIdent,
    PatLiteral,
    PatMacro,
    PatOr,
    PatPath,
    PatRange,
    PatRef,
    PatRest,
    PatSlice,
    PatStruct,
    Pattern,
    PatTuple,
    PatWildcard,
    Program,
    Raise,
    Range,
    RepeatArray,
    ResultErr,
    ResultOk,
    Return,
    Stmt,
    StructDecl,
    StructLiteral,
    StructUpdate,
    TraitDecl,
    Try,
    TryBlock,
    TupleExpr,
    Type,
    TypeAlias,
    TypeArray,
    TypeBoundFn,
    TypeFn,
    TypeHigherRanked,
    TypeMask,
    TypeName,
    TypeRef,
    TypeSlice,
    TypeTuple,
    TypeUnit,
    TypeVector,
    Unary,
    UnionDecl,
    UnitDecl,
    UseDecl,
    While,
    WhileLet,
    Yield,
    YieldFrom,
    is_i64_type,
    is_isize_type,
    is_usize_type,
)
from runtime.feature_gates import validate_program_features


class InvalidCastError(RuntimeError):
    def __init__(self, message, line, col):
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _is_unit_type(ty: Type) -> bool:
    return isinstance(ty, TypeUnit) or (
        isinstance(ty, TypeTuple) and len(ty.elems) == 0
    )


def _attr_to_rust(attr: Attr) -> str:
    """Render a parsed attribute back into Rust source."""
    if getattr(attr, "keyed", False):
        return f'#[{attr.name} = "{attr.args}"]'
    if attr.args:
        return f"#[{attr.name}({attr.args})]"
    return f"#[{attr.name}]"


_COMPARISON_OPS = frozenset({"==", "!=", "<", "<=", ">", ">="})


def _literal_value(expr: Expr) -> tuple[str, object] | None:
    """Return a comparable literal kind/value, or ``None`` for other expressions."""
    if isinstance(expr, LitInt):
        raw = expr.raw.replace("_", "")
        match = re.match(r"^(0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+|[0-9]+)", raw)
        if match is None:
            return None
        try:
            return ("number", int(match.group(1), 0))
        except ValueError:
            return None
    if isinstance(expr, LitFloat):
        try:
            return ("number", float(expr.raw.replace("_", "")))
        except ValueError:
            return None
    if isinstance(expr, LitStr):
        return ("text", expr.value)
    if isinstance(expr, LitChar):
        return ("char", expr.value)
    if isinstance(expr, LitBool):
        return ("bool", expr.value)
    if isinstance(expr, Unary) and expr.op == "-" and isinstance(expr.operand, LitInt):
        return ("number", -int(expr.operand.raw.replace("_", ""), 0))
    return None


def _fold_literal_comparison(expr: Binary) -> str | None:
    if expr.op not in _COMPARISON_OPS:
        return None
    left = _literal_value(expr.left)
    right = _literal_value(expr.right)
    if left is None or right is None or left[0] != right[0]:
        return None
    a, b = left[1], right[1]
    if expr.op == "==":
        result = a == b
    elif expr.op == "!=":
        result = a != b
    elif expr.op == "<":
        result = a < b
    elif expr.op == "<=":
        result = a <= b
    elif expr.op == ">":
        result = a > b
    else:
        result = a >= b
    return "true" if result else "false"


def _is_immutable_ref_to(ty: Type | None, name: str) -> bool:
    return (
        isinstance(ty, TypeRef)
        and not ty.mutable
        and isinstance(ty.inner, TypeName)
        and ty.inner.name == name
    )


#: polyglot's ``f64::NAME`` -> the name Rust's ``std::f64::consts`` uses.
_RUST_F64_CONSTANTS = {
    "PI": "PI",
    "E": "E",
    "TAU": "TAU",
    "SQRT2": "SQRT_2",
    "SQRT1_2": "FRAC_1_SQRT_2",
    "LN2": "LN_2",
    "LN10": "LN_10",
    "LOG2E": "LOG2_E",
    "LOG10E": "LOG10_E",
    "EPSILON": "EPSILON",
    "MAX": "MAX",
    "MIN": "MIN",
}

_RUNTIME_PREFIX = r"""
use std::future::Future;
use pyo3::IntoPyObjectExt;
use std::pin::Pin;
use std::sync::Mutex;
use std::task::{Context, Poll, RawWaker, RawWakerVTable, Waker};

use std::collections::{BinaryHeap, VecDeque};
use std::fs;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering as AtomicOrdering};
use std::sync::{Arc, Condvar, OnceLock};
use std::time::{Duration as StdDuration, Instant as StdInstant, SystemTime, UNIX_EPOCH};

// The text queries answer -1 when the needle is absent, which is what the
// python lane does; Rust's `find` answers Option<usize>.
#[allow(dead_code)]
fn __poly_str_index_of(hay: &str, needle: &str) -> i64 {
    match hay.find(needle) {
        Some(index) => index as i64,
        None => -1,
    }
}

#[allow(dead_code)]
fn __poly_str_last_index_of(hay: &str, needle: &str) -> i64 {
    match hay.rfind(needle) {
        Some(index) => index as i64,
        None => -1,
    }
}

#[allow(dead_code)]
fn __chr(code: i64) -> char {
    if code < 0 || code > 0x10FFFF {
        return '\0';
    }
    match char::from_u32(code as u32) {
        Some(c) if !(0xD800..=0xDFFF).contains(&(code as u32)) => c,
        _ => '\0',
    }
}

// Numeric methods polyglot spells the same way for every width. The trait
// keeps one spelling working on both integers and floats, which is what the
// python lane does; without it `pow`/`sign` would have to be refused on
// receivers whose type the generator cannot name.
#[allow(dead_code)]
trait __PolyNumeric {
    fn pow(self, exponent: Self) -> Self;
    fn sign(self) -> Self;
}

#[allow(dead_code)]
impl __PolyNumeric for f64 {
    fn pow(self, exponent: f64) -> f64 {
        self.powf(exponent)
    }
    fn sign(self) -> f64 {
        self.signum()
    }
}

#[allow(dead_code)]
impl __PolyNumeric for i64 {
    fn pow(self, exponent: i64) -> i64 {
        i64::pow(self, exponent.max(0) as u32)
    }
    fn sign(self) -> i64 {
        self.signum()
    }
}

// Compiler-reserved host seam for std:fs. These helpers return the
// language-level Result<T, String> so user code can propagate Err(String)
// directly; the generated function boundary converts that to PyResult<T>.
#[allow(dead_code)]
fn __fs_py_repr(value: &str) -> String {
    let quote = if value.contains('\'') && !value.contains('"') { '"' } else { '\'' };
    let mut out = String::new();
    out.push(quote);
    for ch in value.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            c if c == quote => { out.push('\\'); out.push(c); }
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

#[allow(dead_code)]
fn __fs_error(operation: &str, path: &str, error: &std::io::Error) -> String {
    format!("{} {}: {}", operation, __fs_py_repr(path), error)
}

// Compiler-reserved host seam for std:time. Wall time in
// milliseconds/nanoseconds, and a blocking sleep. A negative sleep is a no-op.
#[allow(dead_code)]
fn __time_now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or(StdDuration::ZERO)
        .as_millis() as i64
}

#[allow(dead_code)]
fn __time_now_ns() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or(StdDuration::ZERO)
        .as_nanos() as i64
}

#[allow(dead_code)]
fn __time_monotonic_ms() -> i64 {
    __time_monotonic_ns() / 1_000_000
}

#[allow(dead_code)]
fn __time_monotonic_ns() -> i64 {
    static START: OnceLock<StdInstant> = OnceLock::new();
    START.get_or_init(StdInstant::now).elapsed().as_nanos() as i64
}

#[allow(dead_code)]
fn __time_sleep_ms(millis: i64) {
    if millis > 0 {
        std::thread::sleep(StdDuration::from_millis(millis as u64));
    }
}

#[allow(dead_code)]
fn __fs_read_text(path: String) -> Result<String, String> {
    fs::read_to_string(&path).map_err(|e| __fs_error("read", &path, &e))
}

#[allow(dead_code)]
fn __fs_write_text(path: String, contents: String) -> Result<(), String> {
    fs::write(&path, contents).map_err(|e| __fs_error("write", &path, &e))
}

#[allow(dead_code)]
fn __fs_read_bytes(path: String, offset: i64, size: i64) -> Result<Vec<u8>, String> {
    use std::io::{Read, Seek, SeekFrom};
    if offset < 0 || size < 0 {
        return Err("E003 InvalidInput: negative byte range".to_string());
    }
    let mut file = fs::File::open(&path).map_err(|e| __fs_error("read", &path, &e))?;
    file.seek(SeekFrom::Start(offset as u64))
        .map_err(|e| __fs_error("read", &path, &e))?;
    let mut buffer = vec![0u8; size as usize];
    let mut read = 0usize;
    while read < buffer.len() {
        let count = file
            .read(&mut buffer[read..])
            .map_err(|e| __fs_error("read", &path, &e))?;
        if count == 0 {
            break;
        }
        read += count;
    }
    buffer.truncate(read);
    Ok(buffer)
}

#[allow(dead_code)]
fn __fs_write_bytes(path: String, offset: i64, contents: Vec<u8>) -> Result<(), String> {
    use std::io::{Seek, SeekFrom, Write};
    if offset < 0 {
        return Err("E003 InvalidInput: negative byte offset".to_string());
    }
    let mut options = fs::OpenOptions::new();
    options.create(true).write(true);
    if offset == 0 {
        options.truncate(true);
    }
    let mut file = options.open(&path).map_err(|e| __fs_error("write", &path, &e))?;
    file.seek(SeekFrom::Start(offset as u64))
        .map_err(|e| __fs_error("write", &path, &e))?;
    file.write_all(&contents)
        .map_err(|e| __fs_error("write", &path, &e))
}

#[allow(dead_code)]
fn __fs_append_text(path: String, contents: String) -> Result<(), String> {
    use std::io::Write;
    fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
        .and_then(|mut file| file.write_all(contents.as_bytes()))
        .map_err(|e| __fs_error("append", &path, &e))
}

#[allow(dead_code)]
fn __fs_exists(path: String) -> bool {
    std::path::Path::new(&path).exists()
}

#[allow(dead_code)]
fn __fs_remove(path: String) -> Result<(), String> {
    fs::remove_file(&path).map_err(|e| __fs_error("remove", &path, &e))
}

#[allow(dead_code)]
fn __fs_create_dir(path: String) -> Result<(), String> {
    fs::create_dir_all(&path).map_err(|e| __fs_error("create_dir", &path, &e))
}

#[allow(dead_code)]
fn __http_send(
    method: String,
    url: String,
    headers: String,
    body: String,
    timeout_ms: i64,
) -> Result<String, String> {
    let _ = (method, url, headers, body, timeout_ms);
    Err("the native lane has no http transport".to_string())
}

#[allow(dead_code)]
fn __tcp_exchange(
    host: String,
    port: i64,
    request: String,
    timeout_ms: i64,
) -> Result<String, String> {
    let _ = (host, port, request, timeout_ms);
    Err("the native lane has no tcp seam".to_string())
}

#[allow(dead_code)]
fn __fs_metadata_size(path: String) -> Result<i64, String> {
    fs::metadata(&path)
        .map(|meta| meta.len() as i64)
        .map_err(|e| __fs_error("metadata", &path, &e))
}

#[allow(dead_code)]
fn __fs_is_file(path: String) -> bool {
    std::path::Path::new(&path).is_file()
}

#[allow(dead_code)]
fn __fs_is_dir(path: String) -> bool {
    std::path::Path::new(&path).is_dir()
}

#[allow(dead_code)]
fn __polyglot_err_text(err: &pyo3::PyErr) -> String {
    pyo3::Python::with_gil(|py| {
        err.value(py)
            .str()
            .map(|s| s.to_string())
            .unwrap_or_else(|_| err.to_string())
    })
}

/// A heap slot addressed by a pointer handle. Copies of the handle alias the
/// same slot, `read`/`write` go through it, and `free` drops the slot.
#[allow(dead_code)]
struct PolyglotRawPtr<T> {
    raw: *mut T,
}

#[allow(dead_code)]
impl<T> PolyglotRawPtr<T> {
    fn alloc(value: T) -> Self {
        Self {
            raw: Box::into_raw(Box::new(value)),
        }
    }

    fn read(self) -> T
    where
        T: Copy,
    {
        unsafe { *self.raw }
    }

    fn write(self, value: T) {
        unsafe {
            *self.raw = value;
        }
    }

    fn free(self) {
        unsafe {
            drop(Box::from_raw(self.raw));
        }
    }
}

impl<T> Clone for PolyglotRawPtr<T> {
    fn clone(&self) -> Self {
        Self { raw: self.raw }
    }
}

impl<T> Copy for PolyglotRawPtr<T> {}

/// `Barrier::new(n)`: threads meet here; the last one gets `true`.
#[allow(dead_code)]
struct PolyglotBarrier {
    inner: std::sync::Barrier,
}

#[allow(dead_code)]
impl PolyglotBarrier {
    fn new(count: i64) -> Self {
        Self {
            inner: std::sync::Barrier::new(count as usize),
        }
    }

    fn wait(&self) -> bool {
        self.inner.wait().is_leader()
    }
}

/// `thread::spawn` as the language exposes it: a real thread plus a join that
/// returns the closure's value instead of a `Result`.
#[allow(dead_code)]
struct PolyglotJoinHandle<T> {
    inner: std::sync::Mutex<Option<std::thread::JoinHandle<T>>>,
}

#[allow(dead_code)]
impl<T> PolyglotJoinHandle<T> {
    fn new(handle: std::thread::JoinHandle<T>) -> Self {
        Self {
            inner: std::sync::Mutex::new(Some(handle)),
        }
    }

    fn join(&self) -> T {
        let handle = self
            .inner
            .lock()
            .unwrap()
            .take()
            .expect("thread already joined");
        match handle.join() {
            Ok(value) => value,
            Err(_) => panic!("the spawned thread panicked"),
        }
    }
}

/// `MaybeUninit<T>`: storage that starts without a value.
#[allow(dead_code)]
struct PolyglotMaybeUninit<T> {
    value: Option<T>,
}

#[allow(dead_code)]
impl<T> PolyglotMaybeUninit<T> {
    fn new(value: T) -> Self {
        Self { value: Some(value) }
    }

    fn uninit() -> Self {
        Self { value: None }
    }

    fn write(&mut self, value: T) {
        self.value = Some(value);
    }

    fn assume_init(&mut self) -> T {
        self.value
            .take()
            .expect("read of uninitialised MaybeUninit")
    }
}

/// `mpsc::Sender` / `mpsc::Receiver` over `i64`. The language-level calls are
/// `send`, which reports whether the value was queued, and `recv` / `try_recv`,
/// which return `Option` instead of a `RecvError`.
#[allow(dead_code)]
struct PolyglotSenderI64(std::sync::mpsc::Sender<i64>);

#[allow(dead_code)]
impl PolyglotSenderI64 {
    fn send(&self, value: i64) -> bool {
        self.0.send(value).is_ok()
    }
}

#[allow(dead_code)]
struct PolyglotReceiverI64(std::sync::mpsc::Receiver<i64>);

#[allow(dead_code)]
impl PolyglotReceiverI64 {
    fn recv(&self) -> Option<i64> {
        // One thread cannot wait for a sender that is itself, so the language
        // defines `recv` as "take what is queued".
        self.0.try_recv().ok()
    }

    fn try_recv(&self) -> Option<i64> {
        self.0.try_recv().ok()
    }
}

#[allow(dead_code)]
struct PolyglotChannelI64;

#[allow(dead_code)]
impl PolyglotChannelI64 {
    fn new() -> (PolyglotSenderI64, PolyglotReceiverI64) {
        let (sender, receiver) = std::sync::mpsc::channel();
        (PolyglotSenderI64(sender), PolyglotReceiverI64(receiver))
    }
}

/// `Mutex<T>` in a single-threaded language: one exclusive guard. A second
/// lock while a guard lives reports a conflict instead of blocking.
#[allow(dead_code)]
struct PolyglotMutex<T> {
    cell: std::sync::Mutex<T>,
}

#[allow(dead_code)]
impl<T> PolyglotMutex<T> {
    fn new(value: T) -> Self {
        Self {
            cell: std::sync::Mutex::new(value),
        }
    }

    fn lock(&self) -> PolyglotMutexGuard<'_, T> {
        PolyglotMutexGuard {
            guard: Some(self.take()),
            owner: self,
        }
    }

    fn take(&self) -> std::sync::MutexGuard<'_, T> {
        match self.cell.try_lock() {
            Ok(guard) => guard,
            Err(_) => panic!("already locked"),
        }
    }
}

/// The exclusive guard `Mutex::lock` hands out. It remembers the lock so
/// `Condvar::wait` can hand the mutex back while the thread parks and take it
/// again before returning (SPEC 10.257).
#[allow(dead_code)]
struct PolyglotMutexGuard<'a, T> {
    guard: Option<std::sync::MutexGuard<'a, T>>,
    owner: &'a PolyglotMutex<T>,
}

#[allow(dead_code)]
impl<T> PolyglotMutexGuard<'_, T> {
    fn release(&mut self) {
        self.guard = None;
    }

    fn reacquire(&mut self) {
        self.guard = Some(self.owner.take());
    }
}

impl<T> std::ops::Deref for PolyglotMutexGuard<'_, T> {
    type Target = T;

    fn deref(&self) -> &T {
        match self.guard.as_ref() {
            Some(guard) => guard,
            None => panic!("guard released"),
        }
    }
}

impl<T> std::ops::DerefMut for PolyglotMutexGuard<'_, T> {
    fn deref_mut(&mut self) -> &mut T {
        match self.guard.as_mut() {
            Some(guard) => guard,
            None => panic!("guard released"),
        }
    }
}

/// `Condvar`: a sticky notification a parked thread can consume.
///
/// `notify_one`/`notify_all` never go missing: a notification that arrives
/// before any thread waits is kept, and the next `wait` returns without
/// parking. That is the difference from `std::sync::Condvar`, and it is what
/// makes the backends agree without modelling a real scheduler (SPEC 10.257).
#[allow(dead_code)]
struct PolyglotCondvar {
    pending: std::sync::Mutex<usize>,
    signal: std::sync::Condvar,
}

#[allow(dead_code)]
impl PolyglotCondvar {
    fn new() -> Self {
        Self {
            pending: std::sync::Mutex::new(0),
            signal: std::sync::Condvar::new(),
        }
    }

    fn wait<'a, T>(&self, mut guard: PolyglotMutexGuard<'a, T>) -> PolyglotMutexGuard<'a, T> {
        guard.release();
        let mut pending = match self.pending.lock() {
            Ok(pending) => pending,
            Err(error) => error.into_inner(),
        };
        while *pending == 0 {
            pending = match self.signal.wait(pending) {
                Ok(pending) => pending,
                Err(error) => error.into_inner(),
            };
        }
        *pending -= 1;
        drop(pending);
        guard.reacquire();
        guard
    }

    fn notify_one(&self) {
        match self.pending.lock() {
            Ok(mut pending) => *pending += 1,
            Err(error) => *error.into_inner() += 1,
        }
        self.signal.notify_one();
    }

    fn notify_all(&self) {
        match self.pending.lock() {
            Ok(mut pending) => *pending += 1,
            Err(error) => *error.into_inner() += 1,
        }
        self.signal.notify_all();
    }
}

/// `RwLock<T>`: any number of readers or one writer.
#[allow(dead_code)]
struct PolyglotRwLock<T> {
    cell: std::sync::RwLock<T>,
}

#[allow(dead_code)]
impl<T> PolyglotRwLock<T> {
    fn new(value: T) -> Self {
        Self {
            cell: std::sync::RwLock::new(value),
        }
    }

    fn read(&self) -> std::sync::RwLockReadGuard<'_, T> {
        match self.cell.try_read() {
            Ok(guard) => guard,
            Err(_) => panic!("already locked"),
        }
    }

    fn write(&self) -> std::sync::RwLockWriteGuard<'_, T> {
        match self.cell.try_write() {
            Ok(guard) => guard,
            Err(_) => panic!("already locked"),
        }
    }
}

/// `RefCell<T>` with a runtime borrow state. The native class must stay
/// `Send`, so the state is a `RwLock`; a conflicting borrow reports the same
/// message as the Python backend instead of blocking.
#[allow(dead_code)]
struct PolyglotRefCell<T> {
    cell: std::sync::RwLock<T>,
}

#[allow(dead_code)]
impl<T> PolyglotRefCell<T> {
    fn new(value: T) -> Self {
        Self {
            cell: std::sync::RwLock::new(value),
        }
    }

    fn borrow(&self) -> std::sync::RwLockReadGuard<'_, T> {
        match self.cell.try_read() {
            Ok(guard) => guard,
            Err(_) => panic!("already mutably borrowed"),
        }
    }

    fn borrow_mut(&self) -> std::sync::RwLockWriteGuard<'_, T> {
        match self.cell.try_write() {
            Ok(guard) => guard,
            Err(_) => panic!("already borrowed"),
        }
    }
}

/// `UnsafeCell<T>`: one value, no borrow state, no checks.
#[allow(dead_code)]
struct PolyglotUnsafeCell<T> {
    cell: std::cell::UnsafeCell<T>,
}

#[allow(dead_code)]
impl<T> PolyglotUnsafeCell<T> {
    fn new(value: T) -> Self {
        Self {
            cell: std::cell::UnsafeCell::new(value),
        }
    }

    fn get(&self) -> PolyglotUnsafeRef<'_, T> {
        PolyglotUnsafeRef {
            ptr: self.cell.get(),
            marker: std::marker::PhantomData,
        }
    }
}

/// A guard that aliases the cell without checking: two `get()` calls may be
/// live at once, which is what `UnsafeCell` means. The caller owns the
/// aliasing rules, exactly as with `UnsafeCell::get` in Rust.
#[allow(dead_code)]
struct PolyglotUnsafeRef<'a, T> {
    ptr: *mut T,
    marker: std::marker::PhantomData<&'a mut T>,
}

impl<T> std::ops::Deref for PolyglotUnsafeRef<'_, T> {
    type Target = T;

    fn deref(&self) -> &T {
        unsafe { &*self.ptr }
    }
}

impl<T> std::ops::DerefMut for PolyglotUnsafeRef<'_, T> {
    fn deref_mut(&mut self) -> &mut T {
        unsafe { &mut *self.ptr }
    }
}

/// `ManuallyDrop<T>`: the value is leaked when the wrapper drops; `take`
/// moves it out and gives ownership back.
#[allow(dead_code)]
struct PolyglotManualDrop<T> {
    value: Option<T>,
}

#[allow(dead_code)]
impl<T> PolyglotManualDrop<T> {
    fn new(value: T) -> Self {
        Self { value: Some(value) }
    }

    fn take(&mut self) -> T {
        self.value.take().expect("ManuallyDrop value already taken")
    }
}

impl<T> Drop for PolyglotManualDrop<T> {
    fn drop(&mut self) {
        if let Some(value) = self.value.take() {
            std::mem::forget(value);
        }
    }
}

impl<T> std::ops::Deref for PolyglotManualDrop<T> {
    type Target = T;

    fn deref(&self) -> &T {
        self.value.as_ref().expect("ManuallyDrop value already taken")
    }
}

/// `Pin<T>`: a value read in place, never moved out of.
///
/// The language models it as `Pin<Box<T>>`: the wrapper itself moves like any
/// other owned value (`let q = p;` is fine), while `*p` reads a `Copy` value
/// and is refused for anything else — the same line Rust draws with E0507.
#[allow(dead_code)]
struct PolyglotPin<T> {
    value: Box<T>,
}

#[allow(dead_code)]
impl<T> PolyglotPin<T> {
    fn new(value: T) -> Self {
        Self {
            value: Box::new(value),
        }
    }
}

impl<T> std::ops::Deref for PolyglotPin<T> {
    type Target = T;

    fn deref(&self) -> &T {
        &self.value
    }
}

/// `PhantomData<T>` as the language exposes it: a marker that carries no
/// value. `Debug` prints one word so `{:?}` reads the same on both backends
/// instead of exposing a fully-qualified Rust type path.
#[allow(dead_code)]
struct PolyglotPhantom<T> {
    marker: std::marker::PhantomData<T>,
}

// `PhantomData<T>` is Copy for every `T`, including `T` that is not, so the
// derives (which would add a `T: Copy` bound) cannot be used here.
impl<T> Clone for PolyglotPhantom<T> {
    fn clone(&self) -> Self {
        PolyglotPhantom::new()
    }
}

impl<T> Copy for PolyglotPhantom<T> {}

#[allow(dead_code)]
impl<T> PolyglotPhantom<T> {
    fn new() -> Self {
        Self {
            marker: std::marker::PhantomData,
        }
    }
}

impl<T> std::fmt::Debug for PolyglotPhantom<T> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "PhantomData")
    }
}

#[allow(dead_code)]
fn __polyglot_recover<F, T>(body: F) -> PyResult<T>
where
    F: FnOnce() -> T,
{
    // A recovered panic is part of the program's control flow, so the default
    // hook must not print a message that the program itself will report.
    let previous = std::panic::take_hook();
    std::panic::set_hook(Box::new(|_| {}));
    let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(body));
    std::panic::set_hook(previous);
    match outcome {
        Ok(value) => Ok(value),
        Err(payload) => {
            let text = payload
                .downcast_ref::<String>()
                .cloned()
                .or_else(|| payload.downcast_ref::<&str>().map(|s| s.to_string()))
                .unwrap_or_else(|| "panic".to_string());
            Err(pyo3::exceptions::PyRuntimeError::new_err(text))
        }
    }
}

// Number of times a native future has been polled. Tests reset this to prove
// that a pending future makes progress through the reactor instead of being
// busy-polled from Python.
static POLYGLOT_ASYNC_POLLS: AtomicU64 = AtomicU64::new(0);

#[allow(dead_code)]
fn polyglot_async_poll_reset() {
    POLYGLOT_ASYNC_POLLS.store(0, AtomicOrdering::SeqCst);
}

#[allow(dead_code)]
fn polyglot_async_poll_count() -> i64 {
    POLYGLOT_ASYNC_POLLS.load(AtomicOrdering::SeqCst) as i64
}

type PolyglotBoxFuture =
    Pin<Box<dyn Future<Output = PyResult<PyObject>> + Send + 'static>>;

struct PolyglotTask {
    id: u64,
    future: Mutex<PolyglotBoxFuture>,
    result: Mutex<Option<PyResult<PyObject>>>,
    waiter: Mutex<Option<Py<PyAny>>>,
    poll_lock: Mutex<()>,
    done: AtomicBool,
    scheduled: AtomicBool,
    active: AtomicBool,
    woken: AtomicBool,
    cancelled: AtomicBool,
}

impl PolyglotTask {
    fn take_result(&self) -> Option<PyResult<PyObject>> {
        self.result.lock().unwrap().take()
    }

    fn waker(self: &Arc<Self>) -> Waker {
        unsafe {
            let raw = RawWaker::new(
                Arc::into_raw(self.clone()) as *const (),
                &POLYGLOT_TASK_WAKER_VTABLE,
            );
            Waker::from_raw(raw)
        }
    }

    fn notify_python(&self) {
        let waiter = self.waiter.lock().unwrap().take();
        if let Some(waiter) = waiter {
            Python::with_gil(|py| {
                let future = waiter.bind(py);
                let loop_obj = future.call_method0("get_loop").ok();
                let set_result = future.getattr("set_result").ok();
                if let (Some(loop_obj), Some(set_result)) = (loop_obj, set_result) {
                    // Python futures must be resolved on their own event-loop
                    // thread, so schedule the callback thread-safely.
                    let _ = loop_obj.call_method1(
                        "call_soon_threadsafe",
                        (set_result, py.None()),
                    );
                }
            });
        }
    }
}

#[allow(dead_code)]
fn polyglot_wake_task(task: &Arc<PolyglotTask>) {
    // Before the task is handed to the reactor the wake is recorded locally.
    // This closes the race between the first synchronous poll and activation.
    if task.active.load(AtomicOrdering::SeqCst) {
        polyglot_reactor().enqueue(task);
    } else {
        task.woken.store(true, AtomicOrdering::SeqCst);
    }
}

#[allow(dead_code)]
unsafe fn polyglot_task_waker_clone(data: *const ()) -> RawWaker {
    Arc::increment_strong_count(data as *const PolyglotTask);
    RawWaker::new(data, &POLYGLOT_TASK_WAKER_VTABLE)
}

#[allow(dead_code)]
unsafe fn polyglot_task_waker_wake(data: *const ()) {
    let task = Arc::from_raw(data as *const PolyglotTask);
    polyglot_wake_task(&task);
}

#[allow(dead_code)]
unsafe fn polyglot_task_waker_wake_by_ref(data: *const ()) {
    Arc::increment_strong_count(data as *const PolyglotTask);
    let task = Arc::from_raw(data as *const PolyglotTask);
    polyglot_wake_task(&task);
}

#[allow(dead_code)]
unsafe fn polyglot_task_waker_drop(data: *const ()) {
    drop(Arc::from_raw(data as *const PolyglotTask));
}

static POLYGLOT_TASK_WAKER_VTABLE: RawWakerVTable = RawWakerVTable::new(
    polyglot_task_waker_clone,
    polyglot_task_waker_wake,
    polyglot_task_waker_wake_by_ref,
    polyglot_task_waker_drop,
);

struct PolyglotTimer {
    deadline: StdInstant,
    waker: Waker,
}

impl PartialEq for PolyglotTimer {
    fn eq(&self, other: &Self) -> bool {
        self.deadline == other.deadline
    }
}

impl Eq for PolyglotTimer {}

impl PartialOrd for PolyglotTimer {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for PolyglotTimer {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        // Reverse ordering so BinaryHeap becomes a min-heap by deadline.
        other.deadline.cmp(&self.deadline)
    }
}

#[cfg(unix)]
struct PolyglotIoSlot {
    token: mio::Token,
    fd: std::os::fd::RawFd,
    ready: AtomicBool,
    waker: Mutex<Option<Waker>>,
}

struct PolyglotReactorState {
    next_id: u64,
    tasks: HashMap<u64, Arc<PolyglotTask>>,
    queue: VecDeque<u64>,
    timers: BinaryHeap<PolyglotTimer>,
    #[cfg(unix)]
    next_io_token: usize,
    #[cfg(unix)]
    io: HashMap<mio::Token, Arc<PolyglotIoSlot>>,
}

struct PolyglotReactor {
    poll: Mutex<mio::Poll>,
    registry: mio::Registry,
    wake_handle: mio::Waker,
    state: Mutex<PolyglotReactorState>,
}

static POLYGLOT_REACTOR: OnceLock<Arc<PolyglotReactor>> = OnceLock::new();

#[allow(dead_code)]
fn polyglot_reactor() -> Arc<PolyglotReactor> {
    POLYGLOT_REACTOR
        .get_or_init(PolyglotReactor::start)
        .clone()
}

impl PolyglotReactor {
    fn start() -> Arc<Self> {
        let poll = mio::Poll::new().expect("failed to create async reactor");
        let registry = poll
            .registry()
            .try_clone()
            .expect("failed to clone async reactor registry");
        let wake_handle = mio::Waker::new(&registry, mio::Token(0))
            .expect("failed to create async reactor waker");
        let reactor = Arc::new(Self {
            poll: Mutex::new(poll),
            registry,
            wake_handle,
            state: Mutex::new(PolyglotReactorState {
                next_id: 0,
                tasks: HashMap::new(),
                queue: VecDeque::new(),
                timers: BinaryHeap::new(),
                #[cfg(unix)]
                next_io_token: 1,
                #[cfg(unix)]
                io: HashMap::new(),
            }),
        });
        let runner = reactor.clone();
        std::thread::Builder::new()
            .name("polyglot-async".to_string())
            .spawn(move || runner.run())
            .expect("failed to spawn async reactor");
        reactor
    }

    fn add_task(&self, future: PolyglotBoxFuture) -> Arc<PolyglotTask> {
        let mut state = self.state.lock().unwrap();
        let id = state.next_id;
        state.next_id += 1;
        let task = Arc::new(PolyglotTask {
            id,
            future: Mutex::new(future),
            result: Mutex::new(None),
            waiter: Mutex::new(None),
            poll_lock: Mutex::new(()),
            done: AtomicBool::new(false),
            scheduled: AtomicBool::new(false),
            active: AtomicBool::new(false),
            woken: AtomicBool::new(false),
            cancelled: AtomicBool::new(false),
        });
        state.tasks.insert(id, task.clone());
        task
    }

    fn remove_task(&self, id: u64) {
        self.state.lock().unwrap().tasks.remove(&id);
    }

    fn enqueue(&self, task: &Arc<PolyglotTask>) {
        if !task.scheduled.swap(true, AtomicOrdering::SeqCst) {
            self.state.lock().unwrap().queue.push_back(task.id);
            let _ = self.wake_handle.wake();
        }
    }

    fn add_timer(&self, deadline: StdInstant, waker: Waker) {
        self.state
            .lock()
            .unwrap()
            .timers
            .push(PolyglotTimer { deadline, waker });
        let _ = self.wake_handle.wake();
    }

    fn fire_timers(&self) {
        loop {
            let now = StdInstant::now();
            let waker = {
                let mut state = self.state.lock().unwrap();
                match state.timers.peek() {
                    Some(timer) if timer.deadline <= now => {
                        state.timers.pop().map(|timer| timer.waker)
                    }
                    _ => None,
                }
            };
            match waker {
                Some(waker) => waker.wake(),
                None => break,
            }
        }
    }

    fn poll_task(&self, task: &Arc<PolyglotTask>) {
        if task.cancelled.load(AtomicOrdering::SeqCst) {
            self.remove_task(task.id);
            return;
        }
        let waker = task.waker();
        let mut cx = Context::from_waker(&waker);
        let polled = {
            let _guard = task.poll_lock.lock().unwrap();
            let mut future = task.future.lock().unwrap();
            POLYGLOT_ASYNC_POLLS.fetch_add(1, AtomicOrdering::SeqCst);
            future.as_mut().poll(&mut cx)
        };
        if let Poll::Ready(result) = polled {
            task.done.store(true, AtomicOrdering::SeqCst);
            *task.result.lock().unwrap() = Some(result);
            self.remove_task(task.id);
            task.notify_python();
        }
    }

    #[cfg(unix)]
    fn register_io(
        &self,
        fd: std::os::fd::RawFd,
        waker: Waker,
    ) -> Option<Arc<PolyglotIoSlot>> {
        let (token, slot) = {
            let mut state = self.state.lock().unwrap();
            let token = mio::Token(state.next_io_token);
            state.next_io_token += 1;
            let slot = Arc::new(PolyglotIoSlot {
                token,
                fd,
                ready: AtomicBool::new(false),
                waker: Mutex::new(Some(waker)),
            });
            state.io.insert(token, slot.clone());
            (token, slot)
        };
        let mut source = mio::unix::SourceFd(&fd);
        match self
            .registry
            .register(&mut source, token, mio::Interest::READABLE)
        {
            Ok(()) => Some(slot),
            Err(_) => {
                self.state.lock().unwrap().io.remove(&token);
                None
            }
        }
    }

    #[cfg(unix)]
    fn deregister_io(&self, token: mio::Token) {
        let slot = self.state.lock().unwrap().io.remove(&token);
        if let Some(slot) = slot {
            let mut source = mio::unix::SourceFd(&slot.fd);
            let _ = self.registry.deregister(&mut source);
        }
    }

    fn run(self: Arc<Self>) {
        let mut events = mio::Events::with_capacity(64);
        loop {
            let ready: Vec<u64> = {
                let mut state = self.state.lock().unwrap();
                state.queue.drain(..).collect()
            };
            for id in ready {
                let task = {
                    let state = self.state.lock().unwrap();
                    state.tasks.get(&id).cloned()
                };
                if let Some(task) = task {
                    task.scheduled.store(false, AtomicOrdering::SeqCst);
                    self.poll_task(&task);
                }
            }

            self.fire_timers();

            let timeout = {
                let state = self.state.lock().unwrap();
                if !state.queue.is_empty() {
                    Some(StdDuration::ZERO)
                } else {
                    state.timers.peek().map(|timer| {
                        timer
                            .deadline
                            .saturating_duration_since(StdInstant::now())
                    })
                }
            };

            if timeout == Some(StdDuration::ZERO) {
                continue;
            }

            let mut poll = self.poll.lock().unwrap();
            let _ = poll.poll(&mut events, timeout);

            #[cfg(unix)]
            for event in events.iter() {
                if event.token() == mio::Token(0) {
                    continue;
                }
                let slot = {
                    let state = self.state.lock().unwrap();
                    state.io.get(&event.token()).cloned()
                };
                if let Some(slot) = slot {
                    slot.ready.store(true, AtomicOrdering::SeqCst);
                    let waker = slot.waker.lock().unwrap().take();
                    if let Some(waker) = waker {
                        waker.wake();
                    }
                }
            }
        }
    }
}

struct PolyglotSleep {
    delay: StdDuration,
    deadline: Option<StdInstant>,
}

impl Future for PolyglotSleep {
    type Output = ();

    fn poll(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<()> {
        let this = self.get_mut();
        let now = StdInstant::now();
        if let Some(deadline) = this.deadline {
            if now >= deadline {
                return Poll::Ready(());
            }
        } else {
            let deadline = now + this.delay;
            this.deadline = Some(deadline);
            polyglot_reactor().add_timer(deadline, cx.waker().clone());
        }
        Poll::Pending
    }
}

#[allow(dead_code)]
fn polyglot_sleep_ms(ms: i64) -> impl Future<Output = ()> + Send {
    let millis = ms.max(0) as u64;
    PolyglotSleep {
        delay: StdDuration::from_millis(millis),
        deadline: None,
    }
}

#[cfg(unix)]
struct PolyglotReadable {
    fd: std::os::fd::RawFd,
    slot: Option<Arc<PolyglotIoSlot>>,
}

#[cfg(unix)]
impl Future for PolyglotReadable {
    type Output = ();

    fn poll(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<()> {
        let this = self.get_mut();
        if let Some(slot) = &this.slot {
            if slot.ready.swap(false, AtomicOrdering::SeqCst) {
                polyglot_reactor().deregister_io(slot.token);
                this.slot = None;
                return Poll::Ready(());
            }
            *slot.waker.lock().unwrap() = Some(cx.waker().clone());
            return Poll::Pending;
        }
        match polyglot_reactor().register_io(this.fd, cx.waker().clone()) {
            Some(slot) => {
                this.slot = Some(slot);
                Poll::Pending
            }
            None => Poll::Ready(()),
        }
    }
}

#[cfg(unix)]
#[allow(dead_code)]
fn polyglot_readable(fd: i64) -> impl Future<Output = ()> + Send {
    PolyglotReadable {
        fd: fd as std::os::fd::RawFd,
        slot: None,
    }
}

struct PolyglotSyncWake {
    flag: Mutex<bool>,
    condvar: Condvar,
}

#[allow(dead_code)]
unsafe fn polyglot_sync_waker_clone(data: *const ()) -> RawWaker {
    Arc::increment_strong_count(data as *const PolyglotSyncWake);
    RawWaker::new(data, &POLYGLOT_SYNC_WAKER_VTABLE)
}

#[allow(dead_code)]
unsafe fn polyglot_sync_waker_wake(data: *const ()) {
    let wake = Arc::from_raw(data as *const PolyglotSyncWake);
    *wake.flag.lock().unwrap() = true;
    wake.condvar.notify_all();
}

#[allow(dead_code)]
unsafe fn polyglot_sync_waker_wake_by_ref(data: *const ()) {
    Arc::increment_strong_count(data as *const PolyglotSyncWake);
    let wake = Arc::from_raw(data as *const PolyglotSyncWake);
    *wake.flag.lock().unwrap() = true;
    wake.condvar.notify_all();
}

#[allow(dead_code)]
unsafe fn polyglot_sync_waker_drop(data: *const ()) {
    drop(Arc::from_raw(data as *const PolyglotSyncWake));
}

static POLYGLOT_SYNC_WAKER_VTABLE: RawWakerVTable = RawWakerVTable::new(
    polyglot_sync_waker_clone,
    polyglot_sync_waker_wake,
    polyglot_sync_waker_wake_by_ref,
    polyglot_sync_waker_drop,
);

#[allow(dead_code)]
fn polyglot_sync_waker(wake: Arc<PolyglotSyncWake>) -> Waker {
    unsafe {
        let raw = RawWaker::new(
            Arc::into_raw(wake) as *const (),
            &POLYGLOT_SYNC_WAKER_VTABLE,
        );
        Waker::from_raw(raw)
    }
}

// M3: HashSet has no `get_mut` in std. At the Python boundary the value is
// an owned copy anyway, so return the present element unchanged.
#[allow(dead_code)]
fn polyglot_hashset_get_mut<T: Clone + Eq + std::hash::Hash>(
    set: &HashSet<T>,
    value: &T,
) -> Option<T> {
    if set.contains(value) {
        Some(value.clone())
    } else {
        None
    }
}

#[pyclass]
pub struct PyFuture {
    future: Mutex<Option<PolyglotBoxFuture>>,
}

#[pymethods]
impl PyFuture {
    fn __await__(mut slf: PyRefMut<'_, Self>) -> PyResult<Py<PyFutureIterator>> {
        let py = slf.py();
        let future = slf.future.lock().unwrap().take();
        Py::new(
            py,
            PyFutureIterator {
                inner: Mutex::new(PolyglotIteratorInner {
                    future,
                    task: None,
                }),
            },
        )
    }

    fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }
}

struct PolyglotIteratorInner {
    future: Option<PolyglotBoxFuture>,
    task: Option<Arc<PolyglotTask>>,
}

/// Cancellation is drop-based: dropping a `PyFuture` before it is awaited, or
/// dropping the iterator before it is exhausted, drops (or unregisters) the
/// boxed future so it is never polled again.
#[pyclass]
pub struct PyFutureIterator {
    inner: Mutex<PolyglotIteratorInner>,
}

impl Drop for PyFutureIterator {
    fn drop(&mut self) {
        if let Ok(inner) = self.inner.get_mut() {
            if let Some(task) = inner.task.take() {
                task.cancelled.store(true, AtomicOrdering::SeqCst);
                polyglot_reactor().remove_task(task.id);
            }
        }
    }
}

#[allow(dead_code)]
fn polyglot_future_result(result: PyResult<PyObject>) -> PyResult<PyObject> {
    match result {
        Ok(value) => Err(pyo3::exceptions::PyStopIteration::new_err(value)),
        Err(err) => Err(err),
    }
}

#[allow(dead_code)]
fn polyglot_pending_waiter(
    py: Python<'_>,
    task: &Arc<PolyglotTask>,
) -> PyResult<PyObject> {
    if let Some(result) = task.take_result() {
        return polyglot_future_result(result);
    }

    let mut waiter_guard = task.waiter.lock().unwrap();
    if waiter_guard.is_some() {
        // Python is asking for another iteration while the waiter future is
        // still pending; yielding to the loop is the only sane response.
        return Ok(py.None());
    }

    let waiter = py
        .import("asyncio")
        .and_then(|module| module.call_method0("get_running_loop"))
        .and_then(|loop_obj| loop_obj.call_method0("create_future"));
    let waiter = match waiter {
        Ok(waiter) => {
            // Mark the future as yielded via `yield from`, matching what
            // `Future.__await__` does. Without this flag asyncio treats the
            // value as a plain `yield` and refuses to wait on the task.
            let _ = waiter.setattr("_asyncio_future_blocking", true);
            waiter.unbind()
        }
        // Without an asyncio loop, fall back to cooperative yielding. The
        // caller can keep calling __next__ until the future is ready.
        Err(_) => return Ok(py.None()),
    };
    *waiter_guard = Some(waiter.clone_ref(py));
    drop(waiter_guard);

    // The reactor may have completed the task while the waiter was being
    // installed. Check once more so that wakeups are never lost.
    if let Some(result) = task.take_result() {
        return polyglot_future_result(result);
    }
    Ok(waiter)
}

#[pymethods]
impl PyFutureIterator {
    fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    fn __next__(mut slf: PyRefMut<'_, Self>) -> PyResult<PyObject> {
        let py = slf.py();
        let mut inner = slf.inner.lock().unwrap();

        if let Some(task) = inner.task.as_ref() {
            if let Some(result) = task.take_result() {
                return polyglot_future_result(result);
            }
            return polyglot_pending_waiter(py, task);
        }

        let Some(future) = inner.future.take() else {
            return Err(pyo3::exceptions::PyStopIteration::new_err(()));
        };

        let task = polyglot_reactor().add_task(future);
        let waker = task.waker();
        let mut cx = Context::from_waker(&waker);
        let polled = {
            let _guard = task.poll_lock.lock().unwrap();
            let mut future = task.future.lock().unwrap();
            POLYGLOT_ASYNC_POLLS.fetch_add(1, AtomicOrdering::SeqCst);
            future.as_mut().poll(&mut cx)
        };

        match polled {
            Poll::Ready(result) => {
                task.done.store(true, AtomicOrdering::SeqCst);
                *task.result.lock().unwrap() = Some(result);
                polyglot_reactor().remove_task(task.id);
                let result = task
                    .take_result()
                    .expect("future result disappeared after completion");
                polyglot_future_result(result)
            }
            Poll::Pending => {
                inner.task = Some(task.clone());
                task.active.store(true, AtomicOrdering::SeqCst);
                if task.woken.swap(false, AtomicOrdering::SeqCst) {
                    polyglot_reactor().enqueue(&task);
                }
                polyglot_pending_waiter(py, &task)
            }
        }
    }
}

#[allow(dead_code)]
fn py_future<F>(future: F) -> PyFuture
where
    F: Future<Output = PyResult<PyObject>> + Send + 'static,
{
    PyFuture {
        future: Mutex::new(Some(Box::pin(future))),
    }
}

pyo3::create_exception!(polyglot_native, PyTimeoutError, pyo3::exceptions::PyException);

/// A future that never becomes ready. Internal helper used to exercise the
/// timeout path without an event loop or external I/O.
#[allow(dead_code)]
fn polyglot_pending_future() -> PyFuture {
    py_future(std::future::pending::<PyResult<PyObject>>())
}

struct PolyglotBorrowGuard {
    state: std::sync::Arc<std::sync::atomic::AtomicU8>,
}

impl PolyglotBorrowGuard {
    fn acquire_mut(
        state: &std::sync::Arc<std::sync::atomic::AtomicU8>,
        type_name: &str,
    ) -> pyo3::PyResult<Self> {
        if state
            .compare_exchange(
                0,
                2,
                std::sync::atomic::Ordering::Acquire,
                std::sync::atomic::Ordering::Relaxed,
            )
            .is_err()
        {
            return Err(pyo3::exceptions::PyRuntimeError::new_err(format!(
                "{} is already borrowed by an active async method",
                type_name
            )));
        }
        Ok(Self {
            state: state.clone(),
        })
    }
}

impl Drop for PolyglotBorrowGuard {
    fn drop(&mut self) {
        self.state.store(0, std::sync::atomic::Ordering::Release);
    }
}


/// Poll `future` until it is ready or `seconds` elapse.
///
/// Readiness is delivered by the reactor waker to a condition variable, so the
/// helper sleeps until the future makes progress (or the deadline expires)
/// instead of repeatedly polling. The GIL is released while waiting. Dropping
/// the future on timeout or error provides drop-based cancellation.
#[allow(dead_code)]
fn await_with_timeout(
    py: Python<'_>,
    future: PyFuture,
    seconds: f64,
) -> PyResult<PyObject> {
    let mut fut = match future.future.lock().unwrap().take() {
        Some(fut) => fut,
        None => {
            return Err(pyo3::exceptions::PyRuntimeError::new_err(
                "future has already been consumed",
            ))
        }
    };
    let seconds = if seconds.is_finite() && seconds > 0.0 {
        seconds
    } else {
        0.0
    };
    let deadline = StdInstant::now() + StdDuration::from_secs_f64(seconds);
    let wake = Arc::new(PolyglotSyncWake {
        flag: Mutex::new(false),
        condvar: Condvar::new(),
    });
    let waker = polyglot_sync_waker(wake.clone());
    let mut cx = Context::from_waker(&waker);
    loop {
        *wake.flag.lock().unwrap() = false;
        POLYGLOT_ASYNC_POLLS.fetch_add(1, AtomicOrdering::SeqCst);
        match fut.as_mut().poll(&mut cx) {
            Poll::Ready(Ok(value)) => return Ok(value),
            Poll::Ready(Err(e)) => return Err(e),
            Poll::Pending => {
                let now = StdInstant::now();
                if now >= deadline {
                    return Err(PyTimeoutError::new_err(format!(
                        "future did not complete within {seconds} seconds"
                    )));
                }
                let remaining = deadline - now;
                let timed_out = py.allow_threads(|| {
                    let flag = wake.flag.lock().unwrap();
                    if *flag {
                        return false;
                    }
                    let (_flag, result) = wake
                        .condvar
                        .wait_timeout(flag, remaining)
                        .expect("async waiter mutex poisoned");
                    result.timed_out()
                });
                if timed_out {
                    return Err(PyTimeoutError::new_err(format!(
                        "future did not complete within {seconds} seconds"
                    )));
                }
            }
        }
    }
}

/// `Vector<T, N>` is N lanes of T, and `Mask<N>` is N booleans: the lane count
/// is part of the type, so a mismatched pair is a type error rather than a
/// truncated loop. Ops are lane loops here; the point of the construct is the
/// masking contract, not which instruction the optimiser picks (SPEC 8.23.17).
#[allow(dead_code)]
fn pg_vec_splat<const N: usize, T: Copy>(value: T) -> [T; N] {
    [value; N]
}

#[allow(dead_code)]
fn pg_vec_map2<const N: usize, T: Copy, U: Copy, F: Fn(T, T) -> U>(
    a: [T; N],
    b: [T; N],
    f: F,
) -> [U; N] {
    let mut out = [f(a[0], b[0]); N];
    let mut i = 0;
    while i < N {
        out[i] = f(a[i], b[i]);
        i += 1;
    }
    out
}

#[allow(dead_code)]
fn pg_vec_add<const N: usize, T>(a: [T; N], b: [T; N]) -> [T; N]
where
    T: Copy + std::ops::Add<Output = T>,
{
    pg_vec_map2(a, b, |x, y| x + y)
}

#[allow(dead_code)]
fn pg_vec_sub<const N: usize, T>(a: [T; N], b: [T; N]) -> [T; N]
where
    T: Copy + std::ops::Sub<Output = T>,
{
    pg_vec_map2(a, b, |x, y| x - y)
}

#[allow(dead_code)]
fn pg_vec_mul<const N: usize, T>(a: [T; N], b: [T; N]) -> [T; N]
where
    T: Copy + std::ops::Mul<Output = T>,
{
    pg_vec_map2(a, b, |x, y| x * y)
}

#[allow(dead_code)]
fn pg_vec_lt<const N: usize, T: Copy + PartialOrd>(a: [T; N], b: [T; N]) -> [bool; N] {
    pg_vec_map2(a, b, |x, y| x < y)
}

#[allow(dead_code)]
fn pg_vec_gt<const N: usize, T: Copy + PartialOrd>(a: [T; N], b: [T; N]) -> [bool; N] {
    pg_vec_map2(a, b, |x, y| x > y)
}

#[allow(dead_code)]
fn pg_vec_eq<const N: usize, T: Copy + PartialEq>(a: [T; N], b: [T; N]) -> [bool; N] {
    pg_vec_map2(a, b, |x, y| x == y)
}

#[allow(dead_code)]
fn pg_mask_select<const N: usize, T: Copy>(m: [bool; N], a: [T; N], b: [T; N]) -> [T; N] {
    let mut out = b;
    let mut i = 0;
    while i < N {
        if m[i] {
            out[i] = a[i];
        }
        i += 1;
    }
    out
}

#[allow(dead_code)]
fn pg_mask_any<const N: usize>(m: [bool; N]) -> bool {
    let mut i = 0;
    while i < N {
        if m[i] {
            return true;
        }
        i += 1;
    }
    false
}

#[allow(dead_code)]
fn pg_mask_all<const N: usize>(m: [bool; N]) -> bool {
    let mut i = 0;
    while i < N {
        if !m[i] {
            return false;
        }
        i += 1;
    }
    true
}

#[allow(dead_code)]
fn pg_mask_count<const N: usize>(m: [bool; N]) -> i64 {
    let mut n = 0;
    let mut i = 0;
    while i < N {
        if m[i] {
            n += 1;
        }
        i += 1;
    }
    n
}

#[allow(dead_code)]
struct PolyglotGenerator<T> {
    out: std::cell::RefCell<Option<std::sync::mpsc::Receiver<Option<T>>>>,
    input: std::cell::RefCell<Option<std::sync::mpsc::SyncSender<Option<T>>>>,
    handle: std::cell::RefCell<Option<std::thread::JoinHandle<()>>>,
    started: std::cell::Cell<bool>,
    finished: std::cell::Cell<bool>,
}

#[allow(dead_code)]
impl<T: Default + Send + 'static> PolyglotGenerator<T> {
    fn __poly_receive(&self) -> Option<T> {
        let received = {
            let out = self.out.borrow();
            match out.as_ref() {
                Some(receiver) => receiver.recv().ok().flatten(),
                None => None,
            }
        };
        if received.is_none() {
            self.finished.set(true);
            self.out.borrow_mut().take();
            self.input.borrow_mut().take();
        }
        received
    }

    fn resume(&self) -> Option<T> {
        if self.finished.get() {
            return None;
        }
        if self.started.get() {
            let sent = {
                let input = self.input.borrow();
                match input.as_ref() {
                    Some(sender) => sender.send(None).is_ok(),
                    None => false,
                }
            };
            if !sent {
                self.finished.set(true);
                return None;
            }
        } else {
            self.started.set(true);
        }
        self.__poly_receive()
    }

    fn send(&self, value: T) -> Option<T> {
        if self.finished.get() {
            return None;
        }
        if self.started.get() {
            let sent = {
                let input = self.input.borrow();
                match input.as_ref() {
                    Some(sender) => sender.send(Some(value)).is_ok(),
                    None => false,
                }
            };
            if !sent {
                self.finished.set(true);
                return None;
            }
        } else {
            self.started.set(true);
        }
        self.__poly_receive()
    }
}

impl<T> Drop for PolyglotGenerator<T> {
    fn drop(&mut self) {
        self.input.borrow_mut().take();
        self.out.borrow_mut().take();
        if let Some(handle) = self.handle.borrow_mut().take() {
            let _ = handle.join();
        }
    }
}

impl<T: Default + Send + 'static> std::iter::Iterator for PolyglotGenerator<T> {
    type Item = T;

    fn next(&mut self) -> Option<T> {
        self.resume()
    }
}

#[allow(dead_code)]
fn __poly_generator<T, F>(body: F) -> PolyglotGenerator<T>
where
    T: Default + Send + 'static,
    F: FnOnce(
            std::sync::mpsc::SyncSender<Option<T>>,
            std::sync::mpsc::Receiver<Option<T>>,
        ) + Send
        + 'static,
{
    let (out_tx, out_rx) = std::sync::mpsc::sync_channel::<Option<T>>(0);
    let (in_tx, in_rx) = std::sync::mpsc::sync_channel::<Option<T>>(0);
    let handle = std::thread::spawn(move || {
        body(out_tx, in_rx);
    });
    PolyglotGenerator {
        out: std::cell::RefCell::new(Some(out_rx)),
        input: std::cell::RefCell::new(Some(in_tx)),
        handle: std::cell::RefCell::new(Some(handle)),
        started: std::cell::Cell::new(false),
        finished: std::cell::Cell::new(false),
    }
}
"""


def _iterator_receiver_names(root: object) -> set[str]:
    """Names bound to an iterator: `it.next()` needs a mutable receiver."""
    names: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if (
            isinstance(node, MethodCall)
            and node.method in {"next", "next_back"}
            and isinstance(node.receiver, Ident)
        ):
            names.add(node.receiver.name)
        if is_dataclass(node):
            for field_info in dataclass_fields(node):
                stack.append(getattr(node, field_info.name))
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return names


_ORDERED_FIELD_TYPES = frozenset({"i64", "bool", "String"})

_DERIVE_TRAITS = frozenset({"Copy", "Debug", "Clone", "PartialEq", "Eq", "Hash", "Ord"})

# A struct may only derive `Copy` when every field is itself `Copy`. These are
# the scalar types both backends spell identically when rendered.
_COPY_FIELD_TYPES = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "i128",
        "u8",
        "u16",
        "u32",
        "u64",
        "u128",
        "isize",
        "usize",
        "f32",
        "f64",
        "bool",
        "char",
    }
)


_ATOMIC_TYPE_NAMES = frozenset(
    {
        "AtomicBool",
        "AtomicI32",
        "AtomicI64",
        "AtomicU32",
        "AtomicU64",
        "AtomicUsize",
    }
)


def _written_traits(program: Program) -> dict[str, set[str]]:
    """Trait names a struct implements by hand, keyed by the struct's name.

    A hand-written impl and the same name in `#[derive(...)]` would be two
    implementations of one trait: Rust refuses that outright, and the language
    rule is that the written one wins, so the derive drops the name.
    """
    out: dict[str, set[str]] = {}
    for item in program.items:
        if not isinstance(item, ImplBlock):
            continue
        trait = getattr(item, "trait", None)
        target = getattr(item, "ty", None)
        if isinstance(trait, TypeName) and isinstance(target, TypeName):
            out.setdefault(target.name, set()).add(trait.name)
    return out


_COLLECTION_ANNOTATIONS = frozenset(
    {"Vec", "HashMap", "BTreeMap", "HashSet", "Option", "Result"}
)


class RustCodegen:
    """Generate Rust source (with PyO3) from a Polyglot Program."""

    def __init__(self, module_name: str = "polyglot_native") -> None:
        self.module_name = module_name
        self.lines: list[str] = []
        self.indent_level = 0
        self.exported_fns: list[str] = []
        self.exported_classes: list[str] = []
        self.struct_names: set[str] = set()
        self.union_names: set[str] = set()
        self.foreign_fns: dict[str, tuple[list[str], str | None]] = {}
        self._foreign_decls: set[tuple] = set()
        self.pyclass_names: set[str] = set()
        self.generic_struct_names: set[str] = set()
        self.generic_type_names: set[str] = set()
        self.string_bindings: set[str] = set()
        self.string_array_bindings: set[str] = set()
        self.vec_bindings: set[str] = set()
        self.slice_bindings: set[str] = set()
        self.binding_types: dict[str, str] = {}
        # Names declared with a container type; `print` needs `{:?}` for them.
        self.container_bindings: set[str] = set()
        self.vec_element_types: dict[str, str] = {}
        self._function_signatures: dict[str, list[str | None]] = {}
        self._function_param_names: dict[str, list[str]] = {}
        self._function_defaults: dict[str, list[Expr | None]] = {}
        self._method_param_names: dict[tuple[str, str], list[str]] = {}
        self._method_defaults: dict[tuple[str, str], list[Expr | None]] = {}
        self._function_return_types: dict[str, str | None] = {}
        self._method_return_types: dict[tuple[str, str], str | None] = {}
        self.struct_field_types: dict[str, dict[str, str]] = {}
        self._current_impl_type: str | None = None
        self.line_map: dict[int, tuple[int, int]] = {}
        self.line_map_nodes: dict[int, Node] = {}
        self.source_line_text_map: dict[int, str] = {}
        self.source_lines: dict[int, str] = {}
        self._origin: tuple[int, int] | None = None
        self._origin_node: Node | None = None
        self._in_pymethods = False
        self._result_types: tuple[str, str] | None = None
        #: True while an array literal is being emitted for an `[T; N]` binding,
        #: where the length comes from the annotation and `vec![..]` would not unify.
        self._want_array_value = False
        self._current_return_type: str | None = None
        self._self_field_aliases: dict[str, str] | None = None
        self._payload_enum_names: set[str] = set()
        #: Every enum name, payload or not. A `Result<T, E>` whose `E` is one of
        #: these needs an explicit `PyErr` conversion, because pyo3 has no
        #: `PyErrArguments` impl for a generated enum.
        self._enum_names: set[str] = set()
        #: Functions whose `Result<T, E>` keeps its enum `E` in Rust instead of
        #: collapsing to `PyResult<T>`. Name -> emitted inner name.
        self._typed_result_names: dict[str, str] = {}
        #: Top-level functions whose `&Vec<T>` parameter gets a slice wrapper;
        #: internal calls must target the inner slice function by name.
        self._slice_wrapper_names: dict[str, str] = {}
        #: Function name -> the enum it reports as its `Result` error.
        self._typed_result_errors: dict[str, str] = {}
        #: Set while emitting the arms of a `match` whose subject is a typed
        #: `Result`: the enum the `Err` arm binds, or None when the subject
        #: collapsed to `PyResult` and the error is already a message.
        self._match_error_type: str | None = None
        #: Binding name -> enum error of the typed `Result` it holds.
        self._typed_result_vars: dict[str, str] = {}
        #: "pyerr" while emitting a function whose Result is `PyResult<T>`,
        #: "enum" while the error type is a generated enum and stays one.
        self._result_mode = "pyerr"
        self.borrow_state_types: set[str] = set()
        self.copy_struct_names: set[str] = set()
        # Content-addressed top-level fragments. ``fragments`` maps a stable
        # key such as ``fn:add`` to the Rust text that implements it.
        self.fragments: dict[str, str] = {}
        self.fragment_hashes: dict[str, str] = {}
        self.fragment_spans: dict[str, tuple[int, int]] = {}
        self.header_source = ""

    # ---- helpers ----------------------------------------------------------

    def emit(self, line: str = "") -> None:
        self.lines.append("    " * self.indent_level + line)
        if self._origin is not None:
            self.line_map[len(self.lines)] = self._origin
            if self._origin_node is not None:
                self.line_map_nodes[len(self.lines)] = self._origin_node
            source_text = self.source_lines.get(self._origin[0])
            if source_text is not None:
                self.source_line_text_map[len(self.lines)] = source_text

    def set_origin(self, node: Node) -> None:
        self._origin = (node.line, node.col)
        self._origin_node = node

    def indent(self) -> None:
        self.indent_level += 1

    def dedent(self) -> None:
        self.indent_level = max(0, self.indent_level - 1)

    # ---- fragments --------------------------------------------------------

    def _begin_fragment(self) -> int:
        """Return the line index where the next top-level fragment starts."""
        return len(self.lines)

    def _end_fragment(self, key: str, start: int) -> None:
        """Record ``self.lines[start:]`` as a named, content-addressed fragment."""
        unique = key
        suffix = 2
        while unique in self.fragment_spans:
            unique = f"{key}#{suffix}"
            suffix += 1
        end = len(self.lines)
        text = "\n".join(self.lines[start:end])
        self.fragment_spans[unique] = (start, end)
        self.fragments[unique] = text
        self.fragment_hashes[unique] = hashlib.sha256(text.encode()).hexdigest()[:16]

    def _item_fragment_key(self, item: Item) -> str:
        if isinstance(item, FnDecl):
            return f"fn:{item.name}"
        if isinstance(item, StructDecl):
            return f"struct:{item.name}"
        if isinstance(item, ImplBlock):
            return f"impl:{self.type_to_rust(item.ty)}"
        if isinstance(item, EnumDecl):
            return f"enum:{item.name}"
        if isinstance(item, ConstDecl):
            return f"const:{item.name}"
        if isinstance(item, UseDecl):
            return f"use:{item.path}"
        if isinstance(item, ModDecl):
            return f"mod:{item.name}"
        if isinstance(item, TypeAlias):
            return f"type:{item.name}"
        if isinstance(item, TraitDecl):
            return f"trait:{item.name}"
        return type(item).__name__

    def generate(self, program: Program) -> str:
        self._with_counter = 0
        self._opt_counter = 0
        # R1-4: the unit checker runs before any lowering so a mismatch is
        # reported once, with the same code as the python lane.
        from compiler.units import check_units

        check_units(program)
        validate_program_features(program)
        program = monomorphize(program)
        self.static_mut_names = {
            item.name
            for item in program.items
            if isinstance(item, ConstDecl) and item.is_static and item.is_mut
        }
        self._written_traits = _written_traits(program)
        self._hash_struct_names: set[str] = set()
        self._ord_struct_names: set[str] = set()
        # `check_moves` is the one ownership entry point (host arity scan ->
        # borrow/drop pass -> move pass), so a direct call to the borrow pass
        # here would let E009 preempt the E003 arity diagnostic. Re-running it
        # is idempotent and keeps the order identical to the Python backend.
        from backends.move_check import check_moves

        check_moves(program)
        self.lines = []
        self.fragments = {}
        self.fragment_hashes = {}
        self.fragment_spans = {}
        self.header_source = ""
        self.exported_fns = []
        self.exported_classes = []
        self._module_depth = 0
        self.struct_names = set()
        self.union_names = set()
        self.foreign_fns = {}
        self._foreign_decls = set()
        self.iterator_types: set[str] = set()
        # Types with `impl IntoIterator`: `for` must call `into_iter()` once
        # and drain the returned iterator, not iterate the container itself.
        self.into_iter_types: set[str] = set()
        self._iter_temps = 0
        self.pyclass_names = set()
        self.generic_struct_names = set()
        self.generic_type_names = set()
        self.iterator_bindings = _iterator_receiver_names(program)
        self.string_bindings = set()
        self.string_array_bindings = set()
        self.vec_bindings = set()
        self.slice_bindings = set()
        self.binding_types = {}
        self._char_vec_bindings = set()
        self._function_signatures = {}
        self._function_param_names = {}
        self._function_defaults = {}
        self._method_param_names = {}
        self._method_defaults = {}
        self._function_return_types = {}
        self._method_return_types = {}
        self.struct_field_types = {}
        self._current_impl_type = None
        self.line_map = {}
        self.line_map_nodes = {}
        self.source_line_text_map = {}
        self.source_lines = program.source_lines
        self._origin = None
        self._origin_node = None
        self.indent_level = 0
        self._in_pymethods = False
        self._result_types = None
        self._current_return_type = None
        self._self_field_aliases = None
        self._payload_enum_names = set()
        self._enum_names = set()
        self._typed_result_names = {}
        self._slice_wrapper_names = {}
        self._typed_result_errors = {}
        self._result_mode = "pyerr"
        self._match_error_type = None
        self._typed_result_vars = {}
        self.borrow_state_types = set()
        self._generator_element_type = None

        from compiler.analysis.termination import check_program

        # A Copy struct may name another Copy struct declared later in the file;
        # resolve transitively before any single struct is validated.
        declared = {
            item.name: item
            for item in program.items
            if isinstance(item, StructDecl)
            and any(
                attr.name == "derive"
                and "Copy" in {part.strip() for part in attr.args.split(",")}
                for attr in item.attributes
            )
        }
        changed = True
        while changed:
            changed = False
            for name, item in declared.items():
                if name in self.copy_struct_names:
                    continue
                if all(
                    (isinstance(ty, TypeName) and ty.name == "PhantomData")
                    or self.type_to_rust(ty) in _COPY_FIELD_TYPES
                    or (isinstance(ty, TypeName) and ty.name in self.copy_struct_names)
                    for _n, ty, _p in item.fields
                ):
                    self.copy_struct_names.add(name)
                    changed = True

        self._proven_terminating = check_program(program)
        for item in program.items:
            if isinstance(item, StructDecl):
                self.struct_names.add(item.name)
                self.pyclass_names.add(item.name)
                self.struct_field_types[item.name] = {
                    name: ty.name
                    for name, ty, _is_pub in item.fields
                    if isinstance(ty, TypeName)
                }
                if item.generics:
                    self.generic_struct_names.add(item.name)
                    self.generic_type_names.update(
                        param.name for param in item.generics
                    )
            elif isinstance(item, UnionDecl):
                self.union_names.add(item.name)
                self.struct_field_types[item.name] = {
                    name: ty.name
                    for name, ty, _is_pub in item.fields
                    if isinstance(ty, TypeName)
                }
            elif isinstance(item, FnDecl):
                self._function_param_names[item.name] = [
                    param.pattern.name
                    if isinstance(param.pattern, PatIdent)
                    else f"arg{index}"
                    for index, param in enumerate(item.params)
                ]
                self._function_defaults[item.name] = [
                    param.default for param in item.params
                ]
                self._function_signatures[item.name] = [
                    self._binding_type_name(param.ty) for param in item.params
                ]
                self._function_return_types[item.name] = self._binding_type_name(
                    item.ret
                )
            elif isinstance(item, ImplBlock):
                target = self._binding_type_name(item.ty)
                if (
                    target is not None
                    and isinstance(item.trait, TypeName)
                    and item.trait.name == "Iterator"
                ):
                    self.iterator_types.add(target)
                if (
                    target is not None
                    and isinstance(item.trait, TypeName)
                    and item.trait.name == "IntoIterator"
                ):
                    self.into_iter_types.add(target)
                if target is not None:
                    for method in item.items:
                        if isinstance(method, FnDecl):
                            params = [
                                param
                                for param in method.params
                                if not self._is_self_param(param)
                            ]
                            self._method_param_names[(target, method.name)] = [
                                param.pattern.name
                                if isinstance(param.pattern, PatIdent)
                                else f"arg{index}"
                                for index, param in enumerate(params)
                            ]
                            self._method_defaults[(target, method.name)] = [
                                param.default for param in params
                            ]
                            self._method_return_types[(target, method.name)] = (
                                self._binding_type_name(method.ret)
                            )
                            if (
                                method.is_async
                                and self._async_receiver_kind(method) == "mut"
                            ):
                                self.borrow_state_types.add(target)
            elif isinstance(item, EnumDecl):
                self._enum_names.add(item.name)
                if all(variant.fields is None for variant in item.variants):
                    self.pyclass_names.add(item.name)
                else:
                    # Payload enums are generated without a Clone derive, so an
                    # async &self method cannot clone such a field.
                    self._payload_enum_names.add(item.name)

        self._collect_typed_result_names(program)
        for item in getattr(program, "items", []) or []:
            if not isinstance(item, FnDecl) or item.is_async:
                continue
            if any(
                isinstance(param.pattern, PatIdent)
                and _is_immutable_ref_to(param.ty, "Vec")
                for param in item.params
            ):
                self._slice_wrapper_names[item.name] = f"__polyglot_slice_{item.name}"

        # A `#[pyclass]` must only contain fields pyo3 can convert. Structs
        # that carry a non-convertible payload (such as `Json`) stay ordinary
        # Rust structs: they are still usable inside the module but are not
        # exposed to Python, matching the Python lane's behaviour.
        _PY_BASE_CONVERTIBLE = {
            "i64", "bool", "String", "f64", "f32", "i32", "i16", "i8",
            "u64", "u32", "u16", "u8", "usize", "isize", "char",
        }

        def _convertible(ty) -> bool:
            if isinstance(ty, (TypeRef, TypeSlice, TypeArray)):
                return _convertible(ty.inner)
            if isinstance(ty, TypeTuple):
                return all(_convertible(elem) for elem in ty.elems)
            if isinstance(ty, TypeName):
                if ty.name in {"Vec", "Option", "HashMap", "BTreeMap", "HashSet", "Result"}:
                    return all(_convertible(arg) for arg in (ty.args or []))
                return ty.name in self.pyclass_names or ty.name in _PY_BASE_CONVERTIBLE
            return False

        changed = True
        while changed:
            changed = False
            for item in program.items:
                if isinstance(item, StructDecl) and item.name in self.pyclass_names:
                    if not all(_convertible(field_ty) for _, field_ty, _ in item.fields):
                        self.pyclass_names.discard(item.name)
                        changed = True

        # A `#[pyclass]` method must also have Python-convertible parameters
        # and return type. Structs whose methods take Rust-only values such as
        # function pointers (the LLM provider transports) stay plain Rust
        # structs: the native lane calls them through ordinary Rust dispatch.
        for item in program.items:
            if isinstance(item, ImplBlock) and isinstance(item.ty, TypeName):
                target = item.ty.name
                if target not in self.pyclass_names:
                    continue
                for method in item.items:
                    if not isinstance(method, FnDecl):
                        continue
                    params = [
                        param for param in method.params
                        if not self._is_self_param(param)
                    ]
                    if not all(_convertible(param.ty) for param in params):
                        self.pyclass_names.discard(target)
                        break
                    if method.ret is not None and not _convertible(method.ret):
                        self.pyclass_names.discard(target)
                        break

        # Suppress warnings from aggressive `mut` / stub bodies.
        self.emit("#![allow(unused_mut, unused_variables, dead_code, unused_imports)]")
        self.emit()
        self.header_source = "\n".join(self.lines)

        runtime_start = self._begin_fragment()
        self.emit("use pyo3::prelude::*;")
        self.emit("use std::collections::{BTreeMap, HashMap, HashSet};")
        self.emit("use std::fmt::Write as FmtWrite;")
        self.emit()
        for line in _RUNTIME_PREFIX.strip().splitlines():
            self.emit(line)
        self.emit()
        if self.static_mut_names:
            # A mutable static lives behind a Mutex so two threads cannot race
            # it. Reads copy out under a short lock; writes take the lock for
            # the assignment only (Tier 2.1).
            self.emit(
                "fn __poly_static_read<T: Copy>(cell: &std::sync::Mutex<T>) -> T {"
            )
            self.indent()
            self.emit("*cell.lock().unwrap()")
            self.dedent()
            self.emit("}")
            self.emit()
        self._end_fragment("runtime", runtime_start)

        # Python treats a repeated top-level function name as shadowing:
        # the last definition wins and earlier ones are unreachable. Keep
        # only the last definition for each duplicate name so the Rust lane
        # matches that behaviour instead of emitting two symbols.
        _fn_name_counts = {}
        for _item in program.items:
            if isinstance(_item, FnDecl):
                _fn_name_counts[_item.name] = _fn_name_counts.get(_item.name, 0) + 1
        _duplicate_fn_names = {
            name for name, count in _fn_name_counts.items() if count > 1
        }
        _last_fn_index = {}
        for _idx, _item in enumerate(program.items):
            if isinstance(_item, FnDecl) and _item.name in _duplicate_fn_names:
                _last_fn_index[_item.name] = _idx
        _skip_duplicate_fn_ids = {
            id(_item)
            for _idx, _item in enumerate(program.items)
            if isinstance(_item, FnDecl)
            and _item.name in _duplicate_fn_names
            and _idx != _last_fn_index.get(_item.name)
        }

        structs = [item for item in program.items if isinstance(item, StructDecl)]
        for struct in order_struct_declarations(structs):
            start = self._begin_fragment()
            self.generate_struct(struct)
            self._end_fragment(f"struct:{struct.name}", start)
        emitted_impls: set[str] = set()
        self._proven_terminating = check_program(program)
        for item in program.items:
            if id(item) in _skip_duplicate_fn_ids:
                continue
            if not isinstance(item, StructDecl):
                if isinstance(item, ImplBlock):
                    target = self.type_to_rust(item.ty)
                    if target in emitted_impls:
                        continue
                    impls = [
                        candidate
                        for candidate in program.items
                        if isinstance(candidate, ImplBlock)
                        and self.type_to_rust(candidate.ty) == target
                    ]
                    start = self._begin_fragment()
                    self.generate_impls(impls)
                    self._end_fragment(f"impl:{target}", start)
                    emitted_impls.add(target)
                else:
                    start = self._begin_fragment()
                    self.generate_item(item)
                    self._end_fragment(self._item_fragment_key(item), start)

        start = self._begin_fragment()
        self.emit()
        self.emit("#[pymodule]")
        self.emit(f"fn {self.module_name}(m: &Bound<'_, PyModule>) -> PyResult<()> {{")
        self.indent()
        for name in self.exported_fns:
            self.emit(f"m.add_function(wrap_pyfunction!({name}, m)?)?;")
        for name in self.exported_classes:
            self.emit(f"m.add_class::<{name}>()?;")
        self.emit("Ok(())")
        self.dedent()
        self.emit("}")
        self._end_fragment(f"module:{self.module_name}", start)

        return "\n".join(self.lines)

    # ---- items ------------------------------------------------------------

    def generate_item(self, item: Item) -> None:
        self.set_origin(item)
        if isinstance(item, UnitDecl):
            # R1-4: units are erased before code generation; nothing is emitted.
            return
        if isinstance(item, ExceptionDecl):
            raise UnsupportedNativePatternError(
                "`exception` declarations are python-lane only: stable Rust has "
                "no exception type to raise or catch",
                item.line,
                item.col,
                getattr(item, "span", None),
            )
        if isinstance(item, FnDecl):
            self.generate_fn(item, as_method=False)
        elif isinstance(item, UnionDecl):
            self.generate_union(item)
        elif isinstance(item, StructDecl):
            self.generate_struct(item)
        elif isinstance(item, EnumDecl):
            self.generate_enum(item)
        elif isinstance(item, ImplBlock):
            self.generate_impl(item)
        elif isinstance(item, ConstDecl):
            self.generate_const(item)
        elif isinstance(item, UseDecl):
            leaf = item.path.split("::")[-1]
            if not (
                item.path.startswith("std::collections::")
                and leaf in {"BTreeMap", "HashMap", "HashSet"}
            ) and not item.path.startswith("std::sync::atomic"):
                # Atomic scalars are always emitted fully qualified; importing
                # them again collides with the prelude's own atomic imports.
                self.emit(f"use {item.path};")
        elif isinstance(item, ModDecl):
            if item.items is not None:
                self.emit(f"mod {item.name} {{")
                self.indent()
                self._module_depth += 1
                try:
                    for sub in item.items:
                        self.generate_item(sub)
                finally:
                    self._module_depth -= 1
                self.dedent()
                self.emit("}")
        elif isinstance(item, TypeAlias):
            self.emit(f"type {item.name} = {self.type_to_rust(item.ty)};")
        elif isinstance(item, TraitDecl):
            pass

    def _async_receiver_kind(self, fn: FnDecl) -> str | None:
        """Classify the receiver of `fn` as ``shared``, ``mut`` or ``value``."""
        if not fn.params:
            return None
        pattern = fn.params[0].pattern
        if (
            isinstance(pattern, PatRef)
            and isinstance(pattern.inner, PatIdent)
            and pattern.inner.name == "self"
        ):
            return "mut" if pattern.mutable else "shared"
        if isinstance(pattern, PatIdent) and pattern.name == "self":
            return "value"
        return None

    def _collect_async_self_usage(
        self,
        node: Node | list | tuple | None,
        fields: set[str],
        bare: list[Node],
    ) -> None:
        """Collect ``self.<field>`` reads and bare ``self`` uses in ``node``."""
        if isinstance(node, Field):
            if isinstance(node.receiver, Ident) and node.receiver.name == "self":
                fields.add(node.name)
            else:
                self._collect_async_self_usage(node.receiver, fields, bare)
            return
        if isinstance(node, Ident):
            if node.name == "self":
                bare.append(node)
            return
        if is_dataclass(node):
            for info in dataclass_fields(node):
                self._collect_async_self_usage(getattr(node, info.name), fields, bare)
        elif isinstance(node, (list, tuple)):
            for item in node:
                self._collect_async_self_usage(item, fields, bare)

    def _prepare_async_mut_fields(self, fn: FnDecl) -> dict[str, str]:
        struct_name = self._current_impl_type
        if not struct_name:
            return {}
        fields = self.struct_field_types.get(struct_name, {})
        return {name: f"__self_mut_{name}" for name in fields}

    def _prepare_async_self_fields(self, fn: FnDecl) -> dict[str, str]:
        """Return field aliases to clone before an async ``&self`` body runs."""
        fields: set[str] = set()
        bare: list[Node] = []
        if fn.body is not None:
            self._collect_async_self_usage(fn.body, fields, bare)
        if bare:
            raise TranslateError(
                f"async method '{fn.name}' uses `self` directly; "
                "async &self methods may only access fields such as "
                "`self.<field>`"
            )
        field_types = self.struct_field_types.get(self._current_impl_type or "", {})
        aliases: dict[str, str] = {}
        for name in sorted(fields):
            ty = field_types.get(name)
            if ty is None:
                raise TranslateError(
                    f"async method '{fn.name}' reads field '{name}', but the "
                    "native backend cannot prove the field type is Clone"
                )
            if ty in self._payload_enum_names:
                raise TranslateError(
                    f"async method '{fn.name}' reads field '{name}' whose type "
                    f"'{ty}' is not Clone; async &self methods cannot capture it"
                )
            aliases[name] = f"__self_{name}"
        return aliases

    def _asm_to_rust(self, e: MacroCall) -> str:
        """One `asm!` statement, with the operand contract from `asm_spec`."""
        try:
            require_assembler()
            form = parse_asm(e)
        except AsmError as exc:
            raise TranslateError(exc.message, exc.line or e.line, e.col) from None
        parts = [f'"{form.template}"']
        for operand in form.outputs:
            parts.append(f"inout(reg) {self.expr_to_rust(operand)}")
        for operand in form.inputs:
            parts.append(f"in(reg) {self.expr_to_rust(operand)}")
        # AT&T syntax is the dialect the c99 and zig backends speak natively,
        # so the same template means the same instruction on all three.
        parts.append("options(att_syntax)")
        return "unsafe { core::arch::asm!(" + ", ".join(parts) + ") }"

    #: `Vector::op` / `Mask::op` name the helper that implements it.
    _LANE_OPS: ClassVar[dict[tuple[str, str], tuple[str, int]]] = {
        ("Vector", "splat"): ("pg_vec_splat", 1),
        ("Vector", "add"): ("pg_vec_add", 2),
        ("Vector", "sub"): ("pg_vec_sub", 2),
        ("Vector", "mul"): ("pg_vec_mul", 2),
        ("Vector", "lt"): ("pg_vec_lt", 2),
        ("Vector", "gt"): ("pg_vec_gt", 2),
        ("Vector", "eq"): ("pg_vec_eq", 2),
        ("Mask", "select"): ("pg_mask_select", 3),
        ("Mask", "any"): ("pg_mask_any", 1),
        ("Mask", "all"): ("pg_mask_all", 1),
        ("Mask", "count"): ("pg_mask_count", 1),
    }

    def _lane_call(self, e: Call) -> str | None:
        """Fold a `Vector::`/`Mask::` call into its lane helper."""
        assert isinstance(e.func, Path)
        key = (e.func.segments[0], e.func.segments[1])
        entry = self._LANE_OPS.get(key)
        if entry is None:
            return None
        helper, arity = entry
        if len(e.args) != arity:
            raise TranslateError(
                f"`{key[0]}::{key[1]}` takes {arity} argument(s), but "
                f"{len(e.args)} were given",
                e.line,
                e.col,
            )
        args = ", ".join(self.expr_to_rust(a) for a in e.args)
        return f"{helper}({args})"

    def _typed_result_error(self, fn: FnDecl) -> str | None:
        """The enum error type this function keeps as a Rust type, if any.

        A `Result<T, E>` normally collapses to `PyResult<T>`, because a Python
        caller can only receive an exception. When `E` is an enum the program
        declared, that collapse throws away the variant and its payload, and a
        caller that matches on the error has nothing left to match on — the
        error arrives as a message string. Such a function therefore keeps
        `std::result::Result<T, E>` internally, and only the exported wrapper
        converts to `PyErr` (see `_generate_result_wrapper`).

        A function is left in the collapsed form when its signature would not
        survive the two-name wrapper: a method, an async fn, a C-ABI export, or
        a by-reference parameter.
        """
        if fn.ret is None or not isinstance(fn.ret, TypeName):
            return None
        if fn.ret.name != "Result" or len(fn.ret.args) != 2:
            return None
        if fn.is_async or fn.abi is not None:
            return None
        error = fn.ret.args[1]
        if not isinstance(error, TypeName) or error.args:
            return None
        if error.name not in self._enum_names:
            return None
        for param in fn.params:
            if isinstance(param.ty, (TypeRef, TypeSlice)):
                return None
        return error.name

    def _collect_typed_result_names(self, program: object) -> None:
        """Record every function that keeps a typed enum `Result` error."""

        def walk(items: list[object]) -> None:
            for item in items:
                if isinstance(item, FnDecl):
                    error = self._typed_result_error(item)
                    if error is not None:
                        self._typed_result_names[item.name] = (
                            f"__polyglot_result_{item.name}"
                        )
                        self._typed_result_errors[item.name] = error
                elif isinstance(item, ModDecl) and item.items is not None:
                    walk(item.items)

        walk(getattr(program, "items", []) or [])

    def generate_fn(self, fn: FnDecl, *, as_method: bool) -> None:
        from compiler.analysis.termination import check_function

        if not as_method and self._module_depth == 0 and self.union_names:
            # pyo3 cannot convert a Rust union: it has no `FromPyObject` and no
            # `IntoPyObject` impl, and a union is not a `#[pyclass]`. The value
            # stays usable inside the program; the signature is where it stops
            # (SPEC 8.23.14).
            signature = [self._binding_type_name(param.ty) for param in fn.params]
            signature.append(self._binding_type_name(fn.ret))
            for union in sorted(self.union_names):
                if union in signature:
                    raise TranslateError(
                        f"function '{fn.name}' passes union '{union}' across the "
                        "module boundary, which the native backend cannot do; "
                        "read a field and return that instead",
                        fn.line,
                        fn.col,
                    )
        check_function(
            fn, proven_terminating=getattr(self, "_proven_terminating", None)
        )
        self.set_origin(fn)
        if (
            fn.ret is not None
            and isinstance(fn.ret, TypeName)
            and fn.ret.name in {"Iterator", "Generator"}
        ):
            if as_method:
                raise UnsupportedNativePatternError(
                    f"generator method '{fn.name}' is not supported on the native lane",
                    fn.line,
                    fn.col,
                    getattr(fn, "span", None),
                )
            self._generate_generator_fn(fn)
            return
        if fn.body is None and fn.abi is not None and not as_method:
            # A foreign declaration (SPEC 8.23.15): declare the symbol, do not
            # define it. Resolution is the linker's business.
            params = ", ".join(
                f"{param.pattern.name}: {self.type_to_rust(param.ty)}"
                for param in fn.params
                if isinstance(param.pattern, PatIdent)
            )
            ret_type = self.type_to_rust(fn.ret) if fn.ret is not None else "()"
            signature = (fn.name, params, ret_type)
            if signature in self._foreign_decls:
                # Two modules may declare the same C function; one Rust
                # `extern` block is enough, and two would not compile.
                self.foreign_fns[fn.name] = (
                    [self.type_to_rust(param.ty) for param in fn.params],
                    ret_type,
                )
                return
            self._foreign_decls.add(signature)
            ret = "" if fn.ret is None else f" -> {ret_type}"
            self.emit(f'unsafe extern "{fn.abi}" {{')
            self.indent()
            self.emit(f"pub fn {fn.name}({params}){ret};")
            self.dedent()
            self.emit("}")
            self.emit()
            self.foreign_fns[fn.name] = (
                [self.type_to_rust(param.ty) for param in fn.params],
                ret_type,
            )
            return
        previous_string_bindings = self.string_bindings
        previous_string_array_bindings = getattr(self, "string_array_bindings", set())
        self.string_bindings = set(previous_string_bindings)
        self.string_array_bindings = set(previous_string_array_bindings)
        previous_binding_types = self.binding_types
        self.binding_types = {
            param.pattern.name: name
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            for name in [self._binding_type_name(param.ty)]
            if name is not None
        }
        previous_vec_bindings = self.vec_bindings
        self.vec_bindings = set(previous_vec_bindings)
        previous_slice_bindings = self.slice_bindings
        self.slice_bindings = set(previous_slice_bindings)
        self.string_bindings.update(
            param.pattern.name
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            and (
                (isinstance(param.ty, TypeName) and param.ty.name == "String")
                or _is_immutable_ref_to(param.ty, "String")
            )
        )
        self.vec_bindings.update(
            param.pattern.name
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            and isinstance(param.ty, TypeName)
            and param.ty.name == "Vec"
        )
        for param in fn.params:
            if (
                isinstance(param.pattern, PatIdent)
                and isinstance(param.ty, TypeName)
                and param.ty.name == "Vec"
                and param.ty.args
            ):
                self.vec_element_types[param.pattern.name] = self.type_to_rust(
                    param.ty.args[0]
                )
        self.slice_bindings.update(
            param.pattern.name
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            and _is_immutable_ref_to(param.ty, "Vec")
        )
        previous_result_types = self._result_types
        previous_return_type = self._current_return_type
        self._current_return_type = (
            self._binding_type_name(fn.ret) if fn.ret is not None else None
        )
        previous_result_mode = self._result_mode
        self._result_mode = "pyerr"
        if (
            fn.ret is not None
            and isinstance(fn.ret, TypeName)
            and fn.ret.name == "Result"
            and len(fn.ret.args) == 2
        ):
            self._result_types = (
                self.type_to_rust(fn.ret.args[0]),
                self.type_to_rust(fn.ret.args[1]),
            )
            if self._typed_result_error(fn) is not None:
                self._result_mode = "enum"
            else:
                pass
        else:
            self._result_types = None

        is_ctor = as_method and fn.name == "new"
        is_result_return = (
            fn.ret is not None
            and isinstance(fn.ret, TypeName)
            and fn.ret.name == "Result"
            and len(fn.ret.args) == 2
        )
        slice_params = [
            param
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            and _is_immutable_ref_to(param.ty, "Vec")
        ]
        # PyO3 cannot extract a generic `&[T]`. Exported functions therefore
        # keep an owned-`Vec<T>` boundary and forward references to an inner
        # slice implementation; calls inside Rust can pass `&vector` directly.
        exported_slice_wrapper = (
            not as_method
            and not fn.is_async
            and self._module_depth == 0
            and bool(slice_params)
        )
        impl_name = f"__polyglot_slice_{fn.name}" if exported_slice_wrapper else fn.name
        if self._result_mode == "enum" and not as_method:
            impl_name = self._typed_result_names.get(fn.name, fn.name)

        params = [self.param_to_rust(p, as_method=as_method) for p in fn.params]
        param_str = ", ".join(params)
        generic_sig, where_sig = self._generic_signature(fn)

        ret = ""
        if fn.ret is not None:
            if (
                isinstance(fn.ret, TypeName)
                and fn.ret.name == "Result"
                and len(fn.ret.args) == 2
            ):
                ok_ty = self.type_to_rust(fn.ret.args[0])
                if self._result_mode == "enum":
                    err_ty = self.type_to_rust(fn.ret.args[1])
                    ret = f" -> std::result::Result<{ok_ty}, {err_ty}>"
                else:
                    ret = f" -> PyResult<{ok_ty}>"
            else:
                ret = f" -> {self.type_to_rust(fn.ret)}"
        elif is_ctor:
            ret = " -> Self"

        unsafe_prefix = "unsafe " if fn.is_unsafe else ""
        visibility = "pub " if fn.is_pub and self._module_depth > 0 else ""

        if exported_slice_wrapper:
            wrapper_params: list[str] = []
            call_args: list[str] = []
            for param in fn.params:
                name = (
                    param.pattern.name
                    if isinstance(param.pattern, PatIdent)
                    else self.pattern_to_rust(param.pattern)
                )
                if isinstance(param.pattern, PatIdent) and _is_immutable_ref_to(
                    param.ty, "Vec"
                ):
                    inner = param.ty.inner
                    wrapper_params.append(
                        f"{name}: {self.type_to_rust(inner) if inner is not None else 'Vec<i64>'}"
                    )
                    call_args.append(f"&{name}")
                else:
                    wrapper_params.append(
                        self.param_to_rust(param, as_method=as_method)
                    )
                    call_args.append(name)
            if self._exportable(fn):
                self.emit("#[pyfunction]")
                self.exported_fns.append(fn.name)
                self.emit(f"fn {fn.name}({', '.join(wrapper_params)}){ret} {{")
                self.indent()
                call = f"{impl_name}({', '.join(call_args)})"
                self.emit(f"unsafe {{ {call} }}" if fn.is_unsafe else call)
                self.dedent()
                self.emit("}")
                self.emit()

        for attr in fn.attributes:
            if (
                attr.name in {"inline", "cold", "track_caller", "deprecated", "doc"}
                or (attr.name == "must_use" and (is_result_return or bool(attr.args)))
                or (attr.name == "allow" and attr.args)
            ):
                self.emit(_attr_to_rust(attr))

        if not exported_slice_wrapper:
            if not as_method:
                if self._module_depth == 0 and not generic_sig and self._exportable(fn):
                    if self._result_mode == "enum":
                        # The exported name belongs to the wrapper emitted after
                        # the body; this function keeps the typed `Result`.
                        pass
                    else:
                        self.emit("#[pyfunction]")
                        self.exported_fns.append(fn.name)
            elif is_ctor and (self._current_impl_type in self.pyclass_names):
                self.emit("#[new]")
            elif (not any(self._is_self_param(p) for p in fn.params)
                  and self._current_impl_type in self.pyclass_names):
                # Associated function without a receiver, e.g. `Vec::new()`-style
                # constructors on user structs: expose it as a static method.
                self.emit("#[staticmethod]")

        receiver_kind = self._async_receiver_kind(fn) if as_method else None
        if fn.is_async and receiver_kind == "value":
            raise TranslateError(
                f"async method '{fn.name}' takes `self` by value; async methods "
                "must take `&self`, `&mut self`, or no receiver"
            )

        if fn.is_async:
            aliases: dict[str, str] = {}
            if receiver_kind == "shared" and fn.body is not None:
                aliases = self._prepare_async_self_fields(fn)
            elif receiver_kind == "mut" and fn.body is not None:
                aliases = self._prepare_async_mut_fields(fn)
                other_params = [
                    p for p in param_str.split(", ") if "&mut self" not in p
                ]
                sig_parts = [
                    "slf: pyo3::Py<Self>",
                    "py: pyo3::Python<'_>",
                    *other_params,
                ]
                param_str = ", ".join(sig_parts)

            self.emit(f"{visibility}fn {fn.name}({param_str}) -> PyResult<PyFuture> {{")
            self.indent()
            previous_aliases = self._self_field_aliases
            self._self_field_aliases = aliases

            if receiver_kind == "mut":
                owner_name = self._current_impl_type or "Self"
                self.emit(
                    "let __borrow_state = slf.borrow(py).__polyglot_borrow_state.clone();"
                )
                self.emit(
                    f'let __borrow_guard = PolyglotBorrowGuard::acquire_mut(&__borrow_state, "{owner_name}")?;'
                )
                # Each field is cloned in its own short-lived read borrow so the
                # aliases stay in the enclosing scope for the `async move`
                # body; wrapping them in a block made them invisible there.
                for name, alias in aliases.items():
                    self.emit(f"let mut {alias} = {{")
                    self.indent()
                    self.emit("let __this = slf.borrow(py);")
                    self.emit(f"__this.{name}.clone()")
                    self.dedent()
                    self.emit("};")
            else:
                for name, alias in aliases.items():
                    self.emit(f"let {alias} = self.{name}.clone();")

            self.emit("Ok(py_future(async move {")
            self.indent()
            if receiver_kind == "mut":
                self.emit("let _guard = __borrow_guard;")
                self.emit("let __async_res = async {")
                self.indent()

            if fn.body is not None:
                self.generate_block_body(
                    fn.body,
                    as_fn_body=True,
                    async_wrap=True,
                )
            else:
                self.emit("Err(pyo3::exceptions::PyRuntimeError::new_err(")
                self.emit('    "async function has no body",')
                self.emit("))")

            if receiver_kind == "mut":
                self.dedent()
                self.emit("}.await;")
                self.emit("if __async_res.is_ok() {")
                self.indent()
                self.emit("let __write_result = pyo3::Python::with_gil(")
                self.indent()
                self.emit("|py| -> pyo3::PyResult<()> {")
                self.indent()
                self.emit("let mut __this = slf.try_borrow_mut(py).map_err(|_| {")
                self.emit(
                    f'    pyo3::exceptions::PyRuntimeError::new_err("{owner_name} is already borrowed; async mutations were not applied")'
                )
                self.emit("})?;")
                for name, alias in aliases.items():
                    self.emit(f"__this.{name} = {alias};")
                self.emit("Ok(())")
                self.dedent()
                self.emit("},")
                self.dedent()
                self.emit(");")
                self.emit("if let Err(error) = __write_result {")
                self.indent()
                self.emit("return Err(error);")
                self.dedent()
                self.emit("}")
                self.dedent()
                self.emit("}")
                self.emit("__async_res")

            self.dedent()
            self.emit("}))")
            self._self_field_aliases = previous_aliases
            self.dedent()
            self.emit("}")
            self.emit()
        else:
            c_abi = not as_method and (
                fn.abi is not None or any(a.name == "no_mangle" for a in fn.attributes)
            )
            if c_abi:
                if generic_sig or where_sig:
                    raise TranslateError(
                        f"function '{fn.name}' is exported with a C symbol, so it "
                        "cannot be generic: the symbol has one layout",
                        fn.line,
                        fn.col,
                    )
                if fn.is_async:
                    raise TranslateError(
                        f"function '{fn.name}' is exported with a C symbol, so it "
                        "cannot be async",
                        fn.line,
                        fn.col,
                    )
                if (
                    fn.ret is not None
                    and not _is_unit_type(fn.ret)
                    and self._binding_type_name(fn.ret) == "String"
                ):
                    raise TranslateError(
                        f"function '{fn.name}' is exported with a C symbol but "
                        "returns String; a C symbol cannot own a Rust String",
                        fn.line,
                        fn.col,
                    )
                # `#[no_mangle] pub extern "C"` is the Rust spelling of "this
                # symbol is part of the C ABI" (SPEC 8.23.15).
                self.emit("#[no_mangle]")
                self.emit(f'pub extern "C" fn {fn.name}({param_str}){ret} {{')
            else:
                # `const fn` in the source is `const fn` here: the body is the
                # same, and a constant context (a `const` item) needs the
                # qualifier to compile. A body Rust rejects as const is a
                # native-lane failure at the source line, not a silent
                # downgrade to a plain `fn`.
                const_prefix = "const " if fn.is_const else ""
                self.emit(
                    f"{visibility}{const_prefix}{unsafe_prefix}fn {impl_name}"
                    f"{generic_sig}({param_str}){ret}{where_sig} {{"
                )
            self.indent()
            if fn.body is not None:
                self.generate_block_body(fn.body, as_fn_body=True)
                if (
                    fn.ret is not None
                    and not _is_unit_type(fn.ret)
                    and not fn.body.stmts
                    and fn.body.tail is None
                ):
                    self.emit("unreachable!()")
            else:
                self.emit("unreachable!()")
            self.dedent()
            self.emit("}")
            self.emit()
        if (
            self._result_mode == "enum"
            and not as_method
            and self._module_depth == 0
            and not exported_slice_wrapper
            and not generic_sig
            and fn.abi is None
            and self._exportable(fn)
        ):
            self._generate_result_wrapper(fn)
        self.string_bindings = previous_string_bindings
        self.string_array_bindings = previous_string_array_bindings
        self.vec_bindings = previous_vec_bindings
        self.slice_bindings = previous_slice_bindings
        self.binding_types = previous_binding_types
        self._result_types = previous_result_types
        self._result_mode = previous_result_mode
        self._current_return_type = previous_return_type

    def _generate_result_wrapper(self, fn: FnDecl) -> None:
        """Export a typed-`Result` function as a `PyResult` one.

        The inner function keeps `Result<T, E>` so a caller inside the program
        still sees the variant; the Python-visible name returns `PyResult<T>`
        through the `From<E> for PyErr` impl, which is the same text the
        collapsed form would have produced.
        """
        inner = self._typed_result_names[fn.name]
        ok_ty = self._result_types[0] if self._result_types else "i64"
        params = ", ".join(
            self.param_to_rust(param, as_method=False) for param in fn.params
        )
        args = ", ".join(
            param.pattern.name
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
        )
        self.emit("#[pyfunction]")
        self.exported_fns.append(fn.name)
        self.emit(f"fn {fn.name}({params}) -> PyResult<{ok_ty}> {{")
        self.indent()
        self.emit(f"{inner}({args}).map_err(pyo3::PyErr::from)")
        self.dedent()
        self.emit("}")
        self.emit()

    def generate_union(self, u: UnionDecl) -> None:
        """Emit a C-layout union.

        A union cannot be a `#[pyclass]`, and pyo3 cannot convert one across
        the module boundary, so the type stays Rust-side: it is usable inside a
        program and refused at an exported signature (SPEC 8.23.14).
        """
        self.set_origin(u)
        for _name, ty, _is_pub in u.fields:
            rust_type = self.type_to_rust(ty)
            if rust_type not in _COPY_FIELD_TYPES:
                raise TranslateError(
                    f"union {u.name}: field `{_name}` lowers to `{rust_type}`, "
                    "which a Rust union cannot hold; union fields must be "
                    "integers, floats or bool",
                    u.line,
                    u.col,
                )
        self.emit("#[repr(C)]")
        self.emit("#[derive(Clone, Copy)]")
        self.emit(f"pub union {u.name} {{")
        self.indent()
        for name, ty, _is_pub in u.fields:
            self.emit(f"pub {name}: {self.type_to_rust(ty)},")
        self.dedent()
        self.emit("}")

    def generate_struct(self, s: StructDecl) -> None:
        self.set_origin(s)
        is_pyclass = s.name in self.pyclass_names
        if is_pyclass:
            self.exported_classes.append(s.name)
        reprs = {
            part.strip()
            for attr in s.attributes
            if attr.name == "repr"
            for part in (attr.args or "").split(",")
            if part.strip()
        }
        if "transparent" in reprs:
            if len(s.fields) != 1 or s.name in self.borrow_state_types:
                raise TranslateError(
                    "#[repr(transparent)] requires exactly one field and no "
                    "compiler-inserted borrow state",
                    s.line,
                    s.col,
                )
            self.emit("#[repr(transparent)]")
        elif "packed" in reprs:
            if s.generics:
                raise TranslateError(
                    "#[repr(packed)] requires a concrete struct; generic layout "
                    "depends on the instantiation",
                    s.line,
                    s.col,
                )
            self.emit("#[repr(C, packed)]")
        elif "C" in reprs:
            if s.generics:
                raise TranslateError(
                    "#[repr(C)] requires a concrete struct; generic layout "
                    "depends on the instantiation",
                    s.line,
                    s.col,
                )
            self.emit("#[repr(C)]")
        if is_pyclass:
            self.emit("#[pyclass]")
        derives = {"Clone", "Debug"}
        for attr in s.attributes:
            if attr.name != "derive":
                continue
            names = {part.strip() for part in attr.args.split(",") if part.strip()}
            unknown = names - _DERIVE_TRAITS
            if unknown:
                raise TranslateError(
                    "derive supports Copy, Debug, Clone, PartialEq, Eq, Hash "
                    "and Ord on every backend; unsupported: "
                    + ", ".join(sorted(unknown)),
                    attr.line,
                    attr.col,
                )
            for trait, known in (
                ("Hash", self._hash_struct_names),
                ("Ord", self._ord_struct_names),
            ):
                if trait not in names:
                    continue
                bad = [
                    (name, ty)
                    for name, ty, _is_pub in s.fields
                    if not (isinstance(ty, TypeName) and ty.name == "PhantomData")
                    and self.type_to_rust(ty) not in _ORDERED_FIELD_TYPES
                    and not (isinstance(ty, TypeName) and ty.name in known)
                ]
                if bad:
                    raise TranslateError(
                        f"#[derive({trait})] requires every field to be "
                        f"{trait}-able; "
                        + ", ".join(
                            f"`{name}` is {self.type_to_rust(ty)}" for name, ty in bad
                        ),
                        attr.line,
                        attr.col,
                    )
                known.add(s.name)
            derives |= names
        # A written impl wins: the derive drops the name it would duplicate,
        # and a trait that depends on one of those names drops with it.
        manual = self._written_traits.get(s.name, set())
        derives -= manual
        if "PartialEq" in manual:
            derives -= {"Eq", "Ord", "PartialOrd"}
        if "Eq" in manual:
            derives -= {"Ord", "PartialOrd"}
        if "Ord" in derives:
            derives |= {"PartialOrd", "Eq", "PartialEq"}
        if "Eq" in derives:
            derives.add("PartialEq")
        if "Copy" in derives:
            self.copy_struct_names.add(s.name)
            derives.add("Clone")
            bad = [
                name
                for name, ty, _is_pub in s.fields
                if not (isinstance(ty, TypeName) and ty.name == "PhantomData")
                and self.type_to_rust(ty) not in _COPY_FIELD_TYPES
                and not (isinstance(ty, TypeName) and ty.name in self.copy_struct_names)
            ]
            if bad:
                raise TranslateError(
                    "#[derive(Copy)] requires every field to be Copy; "
                    + ", ".join(
                        f"`{name}` is {self.type_to_rust(ty)}"
                        for name, ty, _p in s.fields
                        if name in bad
                    ),
                    s.line,
                    s.col,
                )
        self.emit("#[derive(" + ", ".join(sorted(derives)) + ")]")
        self.emit(f"struct {s.name} {{")
        self.indent()
        for name, ty, _is_pub in s.fields:
            is_marker = isinstance(ty, TypeName) and ty.name == "PhantomData"
            # An owning pointer is a Rust-side value; pyo3 cannot convert
            # `Box<T>` either, and the language only reaches it through `*`.
            is_owned_ptr = isinstance(ty, TypeName) and ty.name in {
                "Box",
                "Rc",
                "Arc",
                "RefCell",
                "UnsafeCell",
                "ManuallyDrop",
                "AtomicBool",
                "AtomicI32",
                "AtomicI64",
                "AtomicU32",
                "AtomicU64",
                "AtomicUsize",
                "Mutex",
                "RwLock",
                "MaybeUninit",
            }
            if is_pyclass and not is_marker and not is_owned_ptr:
                self.emit("#[pyo3(get, set)]")
            self.emit(f"{name}: {self.type_to_rust(ty)},")
        if s.name in self.borrow_state_types:
            self.emit(
                "__polyglot_borrow_state: std::sync::Arc<std::sync::atomic::AtomicU8>,"
            )
        self.dedent()
        self.emit("}")
        self.emit()

    def generate_enum(self, e: EnumDecl) -> None:
        self.set_origin(e)
        if any(attr.name == "non_exhaustive" for attr in e.attributes):
            self.emit("#[non_exhaustive]")
        if any(
            attr.name == "repr" and (attr.args or "").strip().lower() == "c"
            for attr in e.attributes
        ):
            self.emit("#[repr(C)]")
        is_unit_enum = all(variant.fields is None for variant in e.variants)
        written = self._written_traits.get(e.name, set())
        if is_unit_enum:
            self.exported_classes.append(e.name)
            self.emit("#[pyclass(eq, eq_int)]")
            self.emit("#[derive(Debug, PartialEq, Eq, Clone)]")
        elif "Clone" not in written:
            # A payload enum travels through `Result` values now, and copying a
            # `Result<_, E>` is ordinary code (`match outcome.clone()`). The
            # payloads are owned values whose types derive `Clone` themselves,
            # so the derive reaches them; a written `impl Clone` wins.
            self.emit("#[derive(Clone)]")
        self.emit(f"enum {e.name} {{")
        self.indent()
        for v in e.variants:
            if v.fields is None:
                self.emit(f"{v.name},")
            else:
                fields = ", ".join(self.type_to_rust(t) for t in v.fields)
                self.emit(f"{v.name}({fields}),")
        self.dedent()
        self.emit("}")
        self.emit()
        self._generate_error_conversion(e)

    # Scalar payload types whose `Display` output is the value itself. Anything
    # else (a struct, a `Vec`, another enum) has no `Display`, and its variant
    # renders as its name alone rather than as a wrong string.
    _DISPLAY_PAYLOAD_TYPES = frozenset(
        {
            "String",
            "i8",
            "i16",
            "i32",
            "i64",
            "i128",
            "isize",
            "u8",
            "u16",
            "u32",
            "u64",
            "u128",
            "usize",
            "f32",
            "f64",
            "bool",
            "char",
        }
    )

    def _payload_renders(self, ty: object) -> bool:
        if isinstance(ty, TypeName):
            return ty.name in self._DISPLAY_PAYLOAD_TYPES
        return False

    def _generate_error_conversion(self, e: EnumDecl) -> None:
        """Make a generated enum usable as a `Result` error on this lane.

        pyo3's function boundary is `PyResult<T>`, and `?` on a
        `Result<T, E>` needs `From<E> for PyErr`. A generated enum has neither
        that impl nor `PyErrArguments`, so before this a program whose error
        type was its own enum did not compile: `the trait bound E:
        PyErrArguments is not satisfied`.

        The text is `Variant` or `Variant(payload)`, matching how the reference
        lane prints the value, and it goes through `PyRuntimeError` because the
        language has no exception hierarchy of its own. A payload whose type has
        no `Display` renders as the bare variant name: dropping information is
        better than printing a debug representation nobody can rely on.
        """
        text_fn = f"__poly_{e.name}_text"
        self.emit(f"fn {text_fn}(value: &{e.name}) -> String {{")
        self.indent()
        self.emit("match value {")
        self.indent()
        for variant in e.variants:
            if variant.fields is None:
                self.emit(
                    f'{e.name}::{variant.name} => "{e.name}::{variant.name}".to_string(),'
                )
                continue
            if all(self._payload_renders(ty) for ty in variant.fields):
                bindings = [f"field{index}" for index in range(len(variant.fields))]
                holes = ", ".join("{}" for _ in bindings)
                self.emit(
                    f"{e.name}::{variant.name}({', '.join(bindings)}) => "
                    f'format!("{e.name}::{variant.name}({holes})", {", ".join(bindings)}),'
                )
                continue
            self.emit(
                f'{e.name}::{variant.name}(..) => "{e.name}::{variant.name}".to_string(),'
            )
        self.dedent()
        self.emit("}")
        self.dedent()
        self.emit("}")
        self.emit()
        written = self._written_traits.get(e.name, set())
        has_payload = any(v.fields is not None for v in e.variants)
        if has_payload and "Debug" not in written:
            # A `Result<_, E>` keeps `E` on this lane, so `unwrap`/`expect`
            # ask for `Debug`. Deriving it would need every payload to be
            # `Debug`; the text the error already renders is the honest answer.
            self.emit(f"impl std::fmt::Debug for {e.name} {{")
            self.indent()
            self.emit(
                "fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {"
            )
            self.indent()
            self.emit(f"f.write_str(&{text_fn}(self))")
            self.dedent()
            self.emit("}")
            self.dedent()
            self.emit("}")
            self.emit()

        self.emit(f"impl From<{e.name}> for pyo3::PyErr {{")
        self.indent()
        self.emit(f"fn from(value: {e.name}) -> pyo3::PyErr {{")
        self.indent()
        self.emit(f"pyo3::exceptions::PyRuntimeError::new_err({text_fn}(&value))")
        self.dedent()
        self.emit("}")
        self.dedent()
        self.emit("}")
        self.emit()

    def generate_impl(self, impl: ImplBlock) -> None:
        self.generate_impls([impl])

    def generate_impls(self, impls: list[ImplBlock]) -> None:
        if not impls:
            return
        self.set_origin(impls[0])
        target = self.type_to_rust(impls[0].ty)
        use_pymethods = target in self.pyclass_names

        if use_pymethods:
            self.emit("#[pymethods]")
            self._in_pymethods = True

        previous_impl_type = self._current_impl_type
        self._current_impl_type = (
            impls[0].ty.name if isinstance(impls[0].ty, TypeName) else None
        )
        self.emit(f"impl {target} {{")
        self.indent()
        seen_methods: set[str] = set()
        for impl in impls:
            for item in impl.items:
                if isinstance(item, FnDecl):
                    if item.name in seen_methods:
                        # A method provided by an inherent impl wins over the
                        # same-named default coming from a trait impl; emitting
                        # both would make rustc reject the generated crate.
                        continue
                    seen_methods.add(item.name)
                    self.generate_fn(item, as_method=True)
        self.dedent()
        self.emit("}")
        self.emit()
        # A written `impl Debug` supplies the `{:?}` text: the language method
        # returns the string, so the trait implementation only forwards it. A
        # derived `Debug` is dropped for such a struct (see `_written_traits`),
        # which is what keeps the two from colliding.
        trait_name = (
            impls[0].trait.name if isinstance(impls[0].trait, TypeName) else None
        )
        if trait_name in {"Debug", "Display"}:
            rust_trait = (
                "core::fmt::Debug" if trait_name == "Debug" else "core::fmt::Display"
            )
            self.emit(f"impl {rust_trait} for {target} {{")
            self.indent()
            self.emit(
                "fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {"
            )
            self.indent()
            method = "to_debug" if trait_name == "Debug" else "to_display"
            self.emit(f'write!(f, "{{}}", self.{method}())')
            self.dedent()
            self.emit("}")
            self.dedent()
            self.emit("}")
            self.emit()
        owner = impls[0].ty.name if isinstance(impls[0].ty, TypeName) else None
        has_drop = any(
            isinstance(item, FnDecl) and item.name == "drop"
            for impl in impls
            for item in impl.items
        )
        if has_drop:
            if owner in self.copy_struct_names:
                raise TranslateError(
                    "a type with a drop method cannot derive Copy",
                    impls[0].line,
                    impls[0].col,
                )
            # The user method is the language's destructor; Rust has to call it
            # when the value leaves scope, after which the fields drop normally.
            self.emit(f"impl Drop for {target} {{")
            self.indent()
            self.emit("fn drop(&mut self) {")
            self.indent()
            self.emit("self.drop();")
            self.dedent()
            self.emit("}")
            self.dedent()
            self.emit("}")
            self.emit()
        self._current_impl_type = previous_impl_type
        self._in_pymethods = False

    def generate_const(self, c: ConstDecl) -> None:
        ty = self.type_to_rust(c.ty) if c.ty else "_"
        val = self.expr_to_rust(c.value)
        if c.is_static and c.is_mut:
            self.emit(
                f"static {c.name}: std::sync::Mutex<{ty}> = "
                f"std::sync::Mutex::new({val});"
            )
            return
        keyword = "static" if c.is_static else "const"
        self.emit(f"{keyword} {c.name}: {ty} = {val};")

    # ---- statements / blocks ----------------------------------------------

    def generate_block_body(
        self,
        block: Block,
        *,
        as_fn_body: bool = False,
        async_wrap: bool = False,
    ) -> None:
        for stmt in block.stmts:
            self.generate_stmt(stmt)
        if block.tail is not None:
            self.set_origin(block.tail)
            if as_fn_body and isinstance(block.tail, IfLet):
                self._check_type_boundary(
                    self._expr_type(block.tail),
                    self._current_return_type,
                    block.tail,
                )
                self._emit_if_let(block.tail)
                return
            if as_fn_body:
                self._check_type_boundary(
                    self._expr_type(block.tail),
                    self._current_return_type,
                    block.tail,
                )
            tail = (
                self._return_expr_to_rust(block.tail)
                if as_fn_body
                else self.expr_to_rust(block.tail)
            )
            if async_wrap:
                self.emit(f"pyo3::Python::with_gil(|py| {tail}.into_py_any(py))")
            else:
                self.emit(tail)
        elif as_fn_body:
            if async_wrap:
                self.emit("pyo3::Python::with_gil(|py| ().into_py_any(py))")
            elif not block.stmts:
                self.emit("()")

    def _emit_guard_let(self, stmt: GuardLet) -> None:
        """`guard let` on the native lane is Rust's own `let ... else`."""
        from backends.errors import GuardError
        from compiler.core.divergence import block_diverges

        if not block_diverges(stmt.else_block):
            raise GuardError(
                "the else block of `guard` must return, break, continue or panic!",
                stmt.line,
                stmt.col,
                getattr(stmt, "span", None),
            )
        subject = self.expr_to_rust(stmt.value)
        pattern = self.pattern_to_rust(stmt.pattern)
        from compiler.core.ast_nodes import PatIdent

        if isinstance(stmt.pattern, PatIdent):
            # `guard let u = opt` binds the unwrapped value, so the refutable
            # pattern is `Some(u)`; a bare name would be irrefutable.
            pattern = f"Some({pattern})"
        self.emit(f"let {pattern} = {subject} else {{")
        self.indent()
        self.generate_block_body(stmt.else_block)
        self.dedent()
        self.emit("};")

    def _emit_guard_cond(self, stmt: GuardCond) -> None:
        """`guard cond else { ... }` negates the condition."""
        from backends.errors import GuardError
        from compiler.core.divergence import block_diverges

        if not block_diverges(stmt.else_block):
            raise GuardError(
                "the else block of `guard` must return, break, continue or panic!",
                stmt.line,
                stmt.col,
                getattr(stmt, "span", None),
            )
        self.emit(f"if !({self.expr_to_rust(stmt.cond)}) {{")
        self.indent()
        self.generate_block_body(stmt.else_block)
        self.dedent()
        self.emit("}")

    def generate_stmt(self, stmt: Stmt) -> None:
        self.set_origin(stmt)
        if isinstance(stmt, CatchBlock):
            raise UnsupportedNativePatternError(
                "`catch ... handle ...` is python-lane only: stable Rust has no "
                "exception unwinding for a generated crate to catch",
                stmt.line,
                stmt.col,
                getattr(stmt, "span", None),
            )
        if isinstance(stmt, GuardLet):
            self._emit_guard_let(stmt)
            return
        if isinstance(stmt, GuardCond):
            self._emit_guard_cond(stmt)
            return
        if isinstance(stmt, LetStmt):
            self.emit_let(stmt)
        elif isinstance(stmt, ExprStmt):
            expr = stmt.expr
            if isinstance(expr, Yield):
                self.emit(self._gen_yield_expr(expr, statement=True) + ";")
            elif isinstance(expr, IfExpr):
                self._emit_if(expr, as_stmt=True)
            elif isinstance(expr, IfLet):
                self._emit_if_let(expr)
            elif isinstance(expr, While):
                self._emit_while(expr)
            elif isinstance(expr, WhileLet):
                self._emit_while_let(expr)
            elif isinstance(expr, For):
                self._emit_for(expr)
            elif isinstance(expr, Loop):
                self._emit_loop(expr)
            elif isinstance(expr, MatchExpr):
                self._emit_match(expr, as_stmt=True)
            elif isinstance(expr, Assign):
                if isinstance(expr.target, Ident) and expr.target.name in getattr(
                    self, "static_mut_names", set()
                ):
                    self.emit(
                        f"*{expr.target.name}.lock().unwrap() = "
                        f"{self.expr_to_rust(expr.value)};"
                    )
                else:
                    if isinstance(expr.target, Ident):
                        self._check_type_boundary(
                            self._expr_type(expr.value),
                            self.binding_types.get(expr.target.name),
                            expr.value,
                        )
                    target = expr.target
                    value = self.expr_to_rust(expr.value)
                    place = self._union_place(target)
                    if place is not None:
                        self.emit(f"unsafe {{ {place} = {value}; }}")
                    else:
                        self.emit(f"{self.expr_to_rust(target)} = {value};")
            elif isinstance(expr, CompoundAssign):
                if isinstance(expr.target, Ident) and expr.target.name in getattr(
                    self, "static_mut_names", set()
                ):
                    self.emit(
                        f"*{expr.target.name}.lock().unwrap() {expr.op} "
                        f"{self.expr_to_rust(expr.value)};"
                    )
                else:
                    self.emit(
                        f"{self.expr_to_rust(expr.target)} {expr.op} "
                        f"{self.expr_to_rust(expr.value)};"
                    )
            elif isinstance(expr, Return):
                if expr.label_id is not None:
                    value = (
                        f" {self.expr_to_rust(expr.value)}"
                        if expr.value is not None
                        else ""
                    )
                    self.emit(f"break '{expr.label_id}{value};")
                elif expr.value is None:
                    self.emit("return;")
                else:
                    self._check_type_boundary(
                        self._expr_type(expr.value),
                        self._current_return_type,
                        expr.value,
                    )
                    self.emit(f"return {self._return_expr_to_rust(expr.value)};")
            elif isinstance(expr, Break):
                label = f" '{expr.label}" if expr.label else ""
                value = (
                    f" {self.expr_to_rust(expr.value)}"
                    if expr.value is not None
                    else ""
                )
                self.emit(f"break{label}{value};")
            elif isinstance(expr, Continue):
                label = f" '{expr.label}" if expr.label else ""
                self.emit(f"continue{label};")
            elif isinstance(expr, Block):
                self.emit("{")
                self.indent()
                self.generate_block_body(expr)
                self.dedent()
                self.emit("}")
            else:
                self.emit(f"{self.expr_to_rust(expr)};")
        elif isinstance(stmt, ItemStmt):
            self.generate_item(stmt.item)
        else:
            self.emit(f"/* unsupported stmt {type(stmt).__name__} */")

    def infer_type(self, expr: Expr) -> str | None:
        if isinstance(expr, LitStr):
            return "String"
        if isinstance(expr, Block) and expr.label_id is not None:
            return self._labeled_block_type(expr, expr.label_id)
        if isinstance(expr, MethodCall):
            if expr.method == "to_string":
                return "String"
            if expr.method in {"to_owned", "clone"}:
                return self._expr_type(expr.receiver)
            receiver_type = self._expr_type(expr.receiver)
            if expr.method == "len":
                if receiver_type in {"Vec", "String", "HashMap", "BTreeMap", "HashSet"}:
                    return "usize"
                return self._method_return_types.get(
                    (receiver_type, expr.method),
                )
            if expr.method in {"get", "get_mut"} and self._map_kind(expr.receiver):
                return "Option"
            if expr.method == "unwrap" and isinstance(expr.receiver, MethodCall):
                inner = expr.receiver
                if inner.method == "get":
                    kind = self._map_kind(inner.receiver)
                    if kind in {"HashMap", "BTreeMap"}:
                        return kind
            return self._method_return_types.get(
                (receiver_type, expr.method),
            )
        if isinstance(expr, Cast) and isinstance(expr.ty, TypeName):
            return expr.ty.name
        if isinstance(expr, ResultOk):
            if self._result_types is not None:
                return self._result_types[0]
            return self._expr_type(expr.value)
        if isinstance(expr, Range):
            return (self._expr_type(expr.end) if expr.end is not None else None) or (
                self._expr_type(expr.start) if expr.start is not None else None
            )
        if isinstance(expr, Binary):
            left_type = self._expr_type(expr.left)
            right_type = self._expr_type(expr.right)
            if left_type is not None and right_type is not None:
                self._check_type_boundary(
                    right_type,
                    left_type,
                    expr,
                )
            if expr.op in _COMPARISON_OPS:
                return "bool"
            return left_type or right_type
        return None

    def _adapt_host_result(self, expr: Expr, emitted: str) -> str:
        """Convert a bare std:fs host result to the generated PyResult type.

        A function returning ``Result<T, String>`` compiles to
        ``PyResult<T>``. Explicit Ok/Err nodes already emit PyResult, but a
        host call returns the language-level Result; convert only those bare
        calls here.
        """
        if (
            self._current_return_type == "Result"
            and isinstance(expr, Call)
            and isinstance(expr.func, Ident)
            and expr.func.name in HOST_CALL_ARITIES
        ):
            if self._result_mode == "enum":
                err_ty = self._result_types[1] if self._result_types else "the error"
                raise TranslateError(
                    f"'{expr.func.name}' fails with a message, but this function "
                    f"declares '{err_ty}' as its error type; the native lane has "
                    "no implicit message-to-enum conversion. Match on the result "
                    "and build the variant you mean",
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                )
            return (
                f"({emitted}).map_err(|e| pyo3::exceptions::PyRuntimeError::new_err(e))"
            )
        return emitted

    def _return_expr_to_rust(self, expr: Expr) -> str:
        emitted = self.expr_to_rust(expr)
        emitted = self._adapt_host_result(expr, emitted)
        if (
            self._current_return_type == "Option"
            and isinstance(expr, MethodCall)
            and expr.method == "get_mut"
            and self._map_kind(expr.receiver) in {"HashMap", "BTreeMap"}
        ):
            return f"({emitted}).map(|value| (*value).clone())"
        return emitted

    def emit_cast(self, node: Cast) -> str:
        target = self.type_to_rust(node.ty)
        source = self._expr_type(node.expr)
        if target == "bool":
            if source != "bool":
                raise InvalidCastError(
                    f"cannot cast `{source or 'unknown'}` as `bool`",
                    node.line,
                    node.col,
                )
        elif target == "char" and source != "u8":
            raise InvalidCastError(
                f"only `u8` can be cast as `char`, not `{source or 'unknown'}`",
                node.line,
                node.col,
            )
        return f"({self.expr_to_rust(node.expr)} as {target})"

    def _emit_usize_arg(self, expr: Expr) -> str:
        self._check_type_boundary(self._expr_type(expr), "usize", expr)
        return self.expr_to_rust(expr)

    @staticmethod
    def _ordering_from_int(value: str) -> str:
        """Bridge Polyglot's numeric comparator convention to ``Ordering``."""

        return (
            "{ let order = "
            + value
            + "; if order < 0 { std::cmp::Ordering::Less } "
            + "else if order == 0 { std::cmp::Ordering::Equal } "
            + "else { std::cmp::Ordering::Greater } }"
        )

    def _inline_closure_body(self, closure: Closure, sources: tuple[str, ...]) -> str:
        """Inline a closure body with typed Rust parameters."""

        if len(closure.params) != len(sources):
            raise TranslateError(
                f"closure expects {len(sources)} parameter(s)",
                closure.line,
                closure.col,
            )
        bindings = []
        for (pattern, _ty), source in zip(closure.params, sources):
            if not isinstance(pattern, PatIdent):
                raise TranslateError(
                    "closure parameters must be identifiers",
                    pattern.line,
                    pattern.col,
                )
            bindings.append(f"let {pattern.name} = {source};")
        return "{" + " ".join(bindings) + " " + self.expr_to_rust(closure.body) + "}"

    def _numeric_comparator_body(
        self, closure: Closure, sources: tuple[str, ...]
    ) -> str:
        """Inline a numeric comparator closure with typed Rust parameters."""

        if len(closure.params) != len(sources):
            raise TranslateError(
                f"comparator expects {len(sources)} parameter(s)",
                closure.line,
                closure.col,
            )
        bindings = []
        for (pattern, _ty), source in zip(closure.params, sources):
            if not isinstance(pattern, PatIdent):
                raise TranslateError(
                    "comparator parameters must be identifiers",
                    pattern.line,
                    pattern.col,
                )
            bindings.append(f"let {pattern.name} = {source};")
        body = self.expr_to_rust(closure.body)
        return "{" + " ".join(bindings) + " " + self._ordering_from_int(body) + "}"

    def _labeled_block_type(self, block: Block, label_id: str) -> str | None:
        """Best-effort value type of a labelled block for Rust bindings."""
        if block.tail is not None:
            return self._expr_type(block.tail)
        return self._label_return_type(block, label_id)

    def _label_return_type(self, node: object, label_id: str) -> str | None:
        if isinstance(node, Return) and node.label_id == label_id:
            return self._expr_type(node.value) if node.value is not None else None
        if isinstance(node, Block):
            for stmt in node.stmts:
                found = self._label_return_type(stmt, label_id)
                if found is not None:
                    return found
            if node.tail is not None:
                return self._label_return_type(node.tail, label_id)
            return None
        if isinstance(node, ExprStmt):
            return self._label_return_type(node.expr, label_id)
        if isinstance(node, IfExpr):
            found = self._label_return_type(node.then_block, label_id)
            if found is not None:
                return found
            return (
                self._label_return_type(node.else_branch, label_id)
                if node.else_branch is not None
                else None
            )
        if isinstance(node, (For, While)):
            return self._label_return_type(node.body, label_id)
        if isinstance(node, MatchExpr):
            for arm in node.arms:
                found = self._label_return_type(arm.body, label_id)
                if found is not None:
                    return found
        return None

    def _expr_type(self, expr: Expr) -> str | None:
        inferred = self.infer_type(expr)
        if inferred is not None:
            return inferred
        if isinstance(expr, Ident):
            return self.binding_types.get(expr.name)
        if isinstance(expr, StructLiteral):
            return expr.path.split("::")[-1]
        if isinstance(expr, Field):
            receiver_type = self._expr_type(expr.receiver)
            return self.struct_field_types.get(receiver_type or "", {}).get(
                expr.name,
            )
        if isinstance(expr, Index):
            receiver = expr.receiver
            if isinstance(receiver, MethodCall) and receiver.method == "chars" and not receiver.args:
                return "char"
            if isinstance(receiver, Ident) and receiver.name in getattr(
                self, "_char_vec_bindings", set()
            ):
                return "char"
            return None
        if isinstance(expr, Call):
            if isinstance(expr.func, Ident):
                return self._function_return_types.get(expr.func.name)
            if isinstance(expr.func, Path) and len(expr.func.segments) == 1:
                return self._function_return_types.get(expr.func.segments[0])
        if isinstance(expr, Call) and isinstance(expr.func, Path):
            segments = expr.func.segments
            if len(segments) >= 2:
                target = segments[-2]
                if target == "Self" and self._current_impl_type is not None:
                    target = self._current_impl_type
                return self._method_return_types.get((target, segments[-1]))
        if isinstance(expr, MatchExpr):
            known: list[str] = []
            for arm in expr.arms:
                arm_type = self._expr_type(arm.body)
                if arm_type is not None and arm_type not in known:
                    known.append(arm_type)
            if len(known) == 1:
                return known[0]
        return literal_type_name(expr)

    @staticmethod
    def _call_name(call: Call) -> str | None:
        if isinstance(call.func, Ident):
            return call.func.name
        if isinstance(call.func, Path):
            return call.func.segments[-1]
        return None

    def _order_call_arguments(self, call: Call, name: str) -> list[Expr]:
        """Put named and omitted-default arguments into parameter order."""
        names = self._function_param_names.get(name)
        if names is None:
            if any(call.arg_names):
                raise TranslateError(
                    f"`{name}` does not accept named arguments",
                    call.line,
                    call.col,
                    getattr(call, "span", None),
                )
            return call.args
        got: dict[str, Expr] = {}
        positional: list[Expr] = []
        for index, argument in enumerate(call.args):
            label = call.arg_names[index] if index < len(call.arg_names) else None
            if label is None:
                positional.append(argument)
                continue
            if label not in names:
                from compiler.core.suggest import did_you_mean

                raise TranslateError(
                    f"`{name}` has no parameter `{label}`",
                    argument.line,
                    argument.col,
                    getattr(argument, "span", None),
                    suggestions=did_you_mean(label, names),
                    name=label,
                )
            if label in got:
                raise TranslateError(
                    f"`{name}` got parameter `{label}` more than once",
                    argument.line,
                    argument.col,
                    getattr(argument, "span", None),
                )
            got[label] = argument
        if len(positional) > len(names):
            expected = len(names)
            plural = "" if expected == 1 else "s"
            raise TranslateError(
                f"{name} expects {expected} argument{plural}, got {len(positional)}",
                call.line,
                call.col,
                getattr(call, "span", None),
            )
        ordered: list[Expr] = []
        defaults = self._function_defaults.get(name, [])
        for index, parameter in enumerate(names):
            if index < len(positional):
                if parameter in got:
                    raise TranslateError(
                        f"`{parameter}` is both positional and named",
                        call.line,
                        call.col,
                        getattr(call, "span", None),
                    )
                ordered.append(positional[index])
            elif parameter in got:
                ordered.append(got[parameter])
            elif index < len(defaults) and defaults[index] is not None:
                ordered.append(defaults[index])
            else:
                raise TranslateError(
                    f"`{name}` is missing argument `{parameter}`",
                    call.line,
                    call.col,
                    getattr(call, "span", None),
                )
        return ordered

    def _order_method_arguments(
        self, call: MethodCall, key: tuple[str, str]
    ) -> list[Expr]:
        """Fill a method's trailing defaults in the native lowering."""
        names = self._method_param_names.get(key)
        if names is None:
            return call.args
        defaults = self._method_defaults.get(key, [])
        if len(call.args) > len(names):
            expected = len(names)
            plural = "" if expected == 1 else "s"
            raise TranslateError(
                f"{call.method} expects {expected} argument{plural}, got "
                f"{len(call.args)}",
                call.line,
                call.col,
                getattr(call, "span", None),
            )
        ordered = list(call.args)
        for index in range(len(ordered), len(names)):
            default = defaults[index] if index < len(defaults) else None
            if default is None:
                raise TranslateError(
                    f"`{call.method}` is missing argument `{names[index]}`",
                    call.line,
                    call.col,
                    getattr(call, "span", None),
                )
            ordered.append(default)
        return ordered

    def _check_call_arguments(self, call: Call) -> None:
        name = self._call_name(call)
        if name is None:
            return
        check_host_call_arity(
            name,
            call.args,
            line=call.line,
            col=call.col,
            span=call.span,
        )
        parameter_types = self._function_signatures.get(name)
        if parameter_types is None:
            return
        arguments = self._order_call_arguments(call, name)
        if len(arguments) != len(parameter_types):
            expected = len(parameter_types)
            plural = "" if expected == 1 else "s"
            raise TranslateError(
                f"{name} expects {expected} argument{plural}, got {len(arguments)}",
                call.line,
                call.col,
                getattr(call, "span", None),
            )
        for argument, expected_type in zip(arguments, parameter_types):
            self._check_type_boundary(
                self._expr_type(argument),
                expected_type,
                argument,
            )

    def _check_type_boundary(
        self,
        source_type: str | None,
        expected_type: str | None,
        node: Node,
    ) -> None:
        if source_type is None or expected_type is None:
            return
        # M4: implicit conversion between different integer types requires `as`
        _INT_TYPE_NAMES = {
            "i8",
            "i16",
            "i32",
            "i64",
            "i128",
            "u8",
            "u16",
            "u32",
            "u64",
            "u128",
            "usize",
            "isize",
        }
        if source_type in _INT_TYPE_NAMES and expected_type in _INT_TYPE_NAMES:
            if source_type != expected_type:
                from backends.rust.compiler import TypeErrorForBoundary

                raise TypeErrorForBoundary(
                    source_type,
                    expected_type,
                    node.line,
                    node.col,
                    self.source_lines.get(node.line),
                    span=getattr(node, "span", None),
                )
            return
        source_ty = TypeName(node.line, node.col, source_type)
        expected_ty = TypeName(node.line, node.col, expected_type)
        source_is_pointer_sized = is_usize_type(source_ty) or is_isize_type(source_ty)
        expected_is_pointer_sized = is_usize_type(expected_ty) or is_isize_type(
            expected_ty
        )
        if (
            source_is_pointer_sized
            and is_i64_type(expected_ty)
            or expected_is_pointer_sized
            and is_i64_type(source_ty)
            or (
                source_is_pointer_sized
                and expected_is_pointer_sized
                and source_type != expected_type
            )
        ):
            from backends.rust.compiler import TypeErrorForBoundary

            raise TypeErrorForBoundary(
                source_type,
                expected_type,
                node.line,
                node.col,
                self.source_lines.get(node.line),
                span=getattr(node, "span", None),
            )
        if scalar_family_mismatch(source_type, expected_type):
            raise LiteralTypeError(
                source_type,
                expected_type,
                node.line,
                node.col,
                span=getattr(node, "span", None),
            )

    def emit_let(self, stmt: LetStmt) -> None:
        bound = stmt.pattern.name if isinstance(stmt.pattern, PatIdent) else None
        needs_mut = stmt.mutable or bound in self.iterator_bindings
        if (
            bound is not None
            and isinstance(stmt.value, MethodCall)
            and stmt.value.method == "chars"
            and not stmt.value.args
        ):
            self._char_vec_bindings.add(bound)
        mut = "mut " if needs_mut else ""
        pat = self.pattern_to_rust(stmt.pattern)
        ty = f": {self.type_to_rust(stmt.ty)}" if stmt.ty else ""
        inferred_type = self._expr_type(stmt.value) if stmt.value is not None else None
        expected_type = self._binding_type_name(stmt.ty)
        # Mirror the Python lane: a scalar literal bound to a collection
        # annotation is an E001 at the annotation, not a runtime failure later.
        if expected_type in _COLLECTION_ANNOTATIONS and isinstance(
            stmt.value, (LitInt, LitFloat)
        ):
            literal = "integer literal" if isinstance(stmt.value, LitInt) else "f64"
            raise LiteralTypeError(
                literal,
                expected_type,
                stmt.line,
                stmt.col,
                span=getattr(stmt.value, "span", None),
            )
        self._check_type_boundary(inferred_type, expected_type, stmt)
        previous_result_types = self._result_types
        if (
            stmt.ty is not None
            and isinstance(stmt.ty, TypeName)
            and stmt.ty.name == "Result"
            and len(stmt.ty.args) == 2
        ):
            self._result_types = (
                self.type_to_rust(stmt.ty.args[0]),
                self.type_to_rust(stmt.ty.args[1]),
            )
        if stmt.value is not None:
            previous_want_array = self._want_array_value
            self._want_array_value = isinstance(stmt.ty, TypeArray)
            try:
                value = self.expr_to_rust(stmt.value)
            finally:
                self._want_array_value = previous_want_array
            if stmt.else_branch is not None:
                self.emit(f"let {mut}{pat}{ty} = {value} else {{")
                self.indent()
                self.generate_block_body(stmt.else_branch)
                self.dedent()
                self.emit("};")
            else:
                self.emit(f"let {mut}{pat}{ty} = {value};")
            if isinstance(stmt.pattern, PatIdent):
                binding_type = (
                    expected_type
                    or inferred_type
                    or self._expr_variant_type(stmt.value)
                )
                if binding_type is not None:
                    self.binding_types[stmt.pattern.name] = binding_type
                held = self._expr_result_error(stmt.value)
                if held is not None:
                    self._typed_result_vars[stmt.pattern.name] = held
                else:
                    self._typed_result_vars.pop(stmt.pattern.name, None)
                if isinstance(stmt.ty, TypeName) and stmt.ty.name in {
                    "Vec",
                    "VecDeque",
                    "LinkedList",
                    "BTreeMap",
                    "HashMap",
                    "HashSet",
                    "BTreeSet",
                    "BinaryHeap",
                }:
                    self.container_bindings.add(stmt.pattern.name)
                if (
                    isinstance(stmt.ty, TypeName)
                    and stmt.ty.name == "Vec"
                    and stmt.ty.args
                ):
                    self.vec_element_types[stmt.pattern.name] = self.type_to_rust(
                        stmt.ty.args[0]
                    )
                elif (
                    isinstance(stmt.value, ArrayExpr)
                    and stmt.value.elems
                    and all(isinstance(e, LitFloat) for e in stmt.value.elems)
                ):
                    self.vec_element_types[stmt.pattern.name] = "f64"
            if isinstance(stmt.pattern, PatIdent) and (
                self._is_string_expr(stmt.value)
                or _is_immutable_ref_to(stmt.ty, "String")
            ):
                self.string_bindings.add(stmt.pattern.name)
            if (
                isinstance(stmt.pattern, PatIdent)
                and isinstance(stmt.value, ArrayExpr)
                and stmt.value.elems
                and all(isinstance(e, LitStr) for e in stmt.value.elems)
            ):
                self.string_array_bindings.add(stmt.pattern.name)
            if isinstance(stmt.pattern, PatIdent) and (
                isinstance(stmt.ty, TypeName)
                and stmt.ty.name == "Vec"
                or self._is_vec_expr(stmt.value)
            ):
                self.vec_bindings.add(stmt.pattern.name)
            if isinstance(stmt.pattern, PatIdent) and (
                _is_immutable_ref_to(stmt.ty, "Vec")
                or isinstance(stmt.value, Ident)
                and stmt.value.name in self.slice_bindings
            ):
                self.slice_bindings.add(stmt.pattern.name)
        else:
            self.emit(f"let {mut}{pat}{ty};")
            if isinstance(stmt.pattern, PatIdent) and expected_type is not None:
                self.binding_types[stmt.pattern.name] = expected_type
        self._result_types = previous_result_types

    def _emit_if(self, ifx: IfExpr, *, as_stmt: bool) -> None:
        self.emit(f"if {self.expr_to_rust(ifx.cond)} {{")
        self.indent()
        self.generate_block_body(ifx.then_block)
        self.dedent()
        branch = ifx.else_branch
        while isinstance(branch, IfExpr):
            self.emit(f"}} else if {self.expr_to_rust(branch.cond)} {{")
            self.indent()
            self.generate_block_body(branch.then_block)
            self.dedent()
            branch = branch.else_branch
        if isinstance(branch, Block):
            self.emit("} else {")
            self.indent()
            self.generate_block_body(branch)
            self.dedent()
            self.emit("}")
        else:
            self.emit("}")

    def _emit_if_let(self, ifx: IfLet) -> None:
        self.emit(
            f"if let {self.pattern_to_rust(ifx.pattern)} = "
            f"{self.expr_to_rust(ifx.value)} {{"
        )
        self.indent()
        self.generate_block_body(ifx.then_block)
        self.dedent()
        if isinstance(ifx.else_branch, Block):
            self.emit("} else {")
            self.indent()
            self.generate_block_body(ifx.else_branch)
            self.dedent()
        elif isinstance(ifx.else_branch, IfLet):
            self.emit("} else {")
            self.indent()
            self._emit_if_let(ifx.else_branch)
            self.dedent()
        elif isinstance(ifx.else_branch, IfExpr):
            self.emit("} else {")
            self.indent()
            self._emit_if(ifx.else_branch, as_stmt=True)
            self.dedent()
        self.emit("}")

    def _emit_while(self, w: While) -> None:
        label = f"'{w.label}: " if w.label else ""
        self.emit(f"{label}while {self.expr_to_rust(w.cond)} {{")
        self.indent()
        self.generate_block_body(w.body)
        self.dedent()
        self.emit("}")

    def _emit_while_let(self, w: WhileLet) -> None:
        label = f"'{w.label}: " if w.label else ""
        pattern = self.pattern_to_rust(w.pattern)
        value = self.expr_to_rust(w.value)
        if w.guard is None:
            self.emit(f"{label}while let {pattern} = {value} {{")
            self.indent()
            self.generate_block_body(w.body)
            self.dedent()
            self.emit("}")
            return
        # `while let` with a guard is not stable in Rust source, so the loop is
        # spelled out: a false guard leaves the loop, as it does in Polyglot.
        self.emit(f"{label}loop {{")
        self.indent()
        self.emit(f"if let {pattern} = {value} {{")
        self.indent()
        self.emit(f"if {self.expr_to_rust(w.guard)} {{")
        self.indent()
        self.generate_block_body(w.body)
        self.dedent()
        self.emit("} else {")
        self.indent()
        self.emit("break;")
        self.dedent()
        self.emit("}")
        self.dedent()
        self.emit("} else {")
        self.indent()
        self.emit("break;")
        self.dedent()
        self.emit("}")
        self.dedent()
        self.emit("}")

    def _emit_for(self, f: For) -> None:
        pat = self.pattern_to_rust(f.pattern)
        label = f"'{f.label}: " if f.label else ""
        receiver = self.expr_to_rust(f.iter)
        iter_type = self._expr_type(f.iter)
        if iter_type in self.iterator_types or iter_type in self.into_iter_types:
            # A user type that implements the language `Iterator` trait has no
            # Rust `IntoIterator`, so the loop drains it through `next()`.
            # `IntoIterator` first performs the language conversion.
            temp = f"__polyglot_iter_{self._iter_temps}"
            self._iter_temps += 1
            if iter_type in self.into_iter_types:
                self.emit(f"let mut {temp} = {receiver}.into_iter();")
            else:
                self.emit(f"let mut {temp} = {receiver};")
            self.emit(f"{label}while let Some({pat}) = {temp}.next() {{")
        else:
            self.emit(f"{label}for {pat} in {receiver} {{")
        self.indent()
        if isinstance(f.pattern, PatIdent):
            name = f.pattern.name
            previous_type = self.binding_types.get(name)
            loop_type = self._sequence_element_type(f.iter)
            if loop_type is None:
                loop_type = self._expr_type(f.iter)
            if loop_type is None:
                self.binding_types.pop(name, None)
            else:
                self.binding_types[name] = loop_type
            try:
                self.generate_block_body(f.body)
            finally:
                if previous_type is None:
                    self.binding_types.pop(name, None)
                else:
                    self.binding_types[name] = previous_type
        else:
            self.generate_block_body(f.body)
        self.dedent()
        self.emit("}")

    def _emit_loop(self, lp: Loop) -> None:
        label = f"'{lp.label}: " if lp.label else ""
        self.emit(f"{label}loop {{")
        self.indent()
        self.generate_block_body(lp.body)
        self.dedent()
        self.emit("}")

    def _emit_match(self, m: MatchExpr, *, as_stmt: bool) -> None:
        warn_match_issues(
            m,
            scrutinee_type=self._match_scrutinee_type(m),
        )
        nested = self._nested_slice_match(m)
        if nested is not None:
            self.emit(nested)
            return
        scrutinee = self._match_scrutinee(m.scrutinee, m.arms)
        previous_match_error = self._match_error_type
        self._match_error_type = self._scrutinee_error_type(m.scrutinee)
        self.emit(f"match {scrutinee} {{")
        self.indent()
        try:
            for arm in m.arms:
                self._emit_match_arm(arm)
            if any(getattr(arm, "guard", None) is not None for arm in m.arms) and not self._has_unguarded_catchall(m.arms):
                self.emit("_ => panic!(\"non-exhaustive match\"),")
        finally:
            self._match_error_type = previous_match_error
        self.dedent()
        self.emit("}")

    def _expr_result_error(self, expr: Expr | None) -> str | None:
        """The enum a `Result` value carries as its error, if it keeps one.

        This is a small, syntax-directed oracle: a call to a function whose
        `Result` stayed typed, a variable bound from one, or `.clone()` of
        either. Everywhere else the `Result` collapsed to `PyResult` and its
        error is already a message.
        """
        if expr is None:
            return None
        if isinstance(expr, Call):
            name = self._call_name(expr)
            if name is not None:
                return self._typed_result_errors.get(name)
            return None
        if isinstance(expr, Ident):
            return self._typed_result_vars.get(expr.name)
        if isinstance(expr, MethodCall) and expr.method in {"clone", "to_owned"}:
            return self._expr_result_error(expr.receiver)
        if isinstance(expr, Paren):
            return self._expr_result_error(expr.inner)
        return None

    def _scrutinee_error_type(self, expr: Expr) -> str | None:
        """The enum a matched `Result` carries as its error, if it keeps one."""
        return self._expr_result_error(expr)

    def _emit_match_arm(self, arm: MatchArm) -> None:
        pat = self.pattern_to_rust(arm.pattern)
        guard = ""
        if arm.guard is not None:
            guard = f" if {self.expr_to_rust(arm.guard)}"
        body = arm.body
        err_name = self._err_binding_name(arm.pattern)
        if err_name is not None and self._match_error_type is not None:
            err_ty = self._match_error_type
            self.emit(f"Err({err_name}){guard} => {{")
            self.indent()
            previous_type = self.binding_types.get(err_name)
            self.binding_types[err_name] = err_ty
            try:
                if isinstance(body, Block):
                    self.generate_block_body(body)
                else:
                    self.emit(f"{self.expr_to_rust(body)};")
            finally:
                if previous_type is None:
                    self.binding_types.pop(err_name, None)
                else:
                    self.binding_types[err_name] = previous_type
            self.dedent()
            self.emit("}")
            return
        if err_name is not None:
            # The native Result carries a PyErr, but the language error value
            # is its message. Bind the message, not the exception object.
            temp = "__polyglot_err"
            self.emit(f"Err({temp}){guard} => {{")
            self.indent()
            self.emit(f"let {err_name} = __polyglot_err_text(&{temp});")
            previous_type = self.binding_types.get(err_name)
            self.binding_types[err_name] = "String"
            try:
                if isinstance(body, Block):
                    self.generate_block_body(body)
                else:
                    self.emit(f"{self.expr_to_rust(body)};")
            finally:
                if previous_type is None:
                    self.binding_types.pop(err_name, None)
                else:
                    self.binding_types[err_name] = previous_type
            self.dedent()
            self.emit("}")
            return
        if isinstance(body, Block):
            self.emit(f"{pat}{guard} => {{")
            self.indent()
            self.generate_block_body(body)
            self.dedent()
            self.emit("}")
        else:
            self.emit(f"{pat}{guard} => {self.expr_to_rust(body)},")

    def _has_unguarded_catchall(self, arms) -> bool:
        """True when some arm is an irrefutable pattern without a guard."""
        for arm in arms:
            if getattr(arm, "guard", None) is not None:
                continue
            if isinstance(arm.pattern, (PatWildcard, PatIdent, PatBinding)):
                return True
        return False

    @staticmethod
    def _err_binding_name(pattern: Pattern) -> str | None:
        """Name bound by `Err(name)` when the payload is a bare identifier."""
        if not isinstance(pattern, PatEnum):
            return None
        if pattern.path.split("::")[-1] != "Err":
            return None
        if len(pattern.args) != 1 or not isinstance(pattern.args[0], PatIdent):
            return None
        return pattern.args[0].name

    def _format_str(self, e: Expr) -> str:
        """Emit a bare string literal for the first arg of format!/println!."""
        if isinstance(e, LitStr):
            escaped = e.value.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{escaped}"'
        return self.expr_to_rust(e)

    # ---- expressions ------------------------------------------------------

    def _opt_chain_to_rust(self, e: OptChain) -> str:
        """`a?.f` / `a?.m(..)` on the native lane: one `match` on the subject.

        The subject is an `Option`, so it is matched once and every step is a
        plain access on the value it binds. Only field and call steps are
        supported: an index step would have to clone the element out of the
        `&T` that `Vec::get` returns, and that decision belongs to a later
        round.

        A step whose value is itself an `Option` is not unwrapped here — this
        lane has no type-directed step rule, so it would nest (`Some(Some(7))`).
        The python lane does unwrap, and a program that hops through an
        `Option`-valued field belongs there until this lane learns the types.
        """

        def access(value: str, steps) -> str:
            if not steps:
                return f"Option::Some({value})"
            kind, key = steps[0]
            if kind == "field":
                return access(f"{value}.{key}", steps[1:])
            if kind == "index":
                raise UnsupportedNativePatternError(
                    "`?[i]` on the native lane is not lowered yet: use "
                    "`.get(i)` and match on it",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            name, call_args = key
            arglist = ", ".join(self.expr_to_rust(arg) for arg in call_args)
            return access(f"{value}.{name}({arglist})", steps[1:])

        temp = f"_opt_{self._opt_counter}"
        self._opt_counter += 1
        inner = access(temp, list(e.steps))
        return (
            f"match {self.expr_to_rust(e.base)} {{ "
            f"Option::Some({temp}) => {inner}, "
            "Option::None => Option::None }"
        )

    _PRINT_BUILTINS: ClassVar[dict[str, tuple[bool, bool, bool]]] = {
        "print": (False, False, False),
        "println": (False, False, False),
        "eprint": (True, False, False),
        "eprintln": (True, False, False),
        "print_debug": (False, True, False),
        "try_print": (False, False, True),
        "try_eprint": (True, False, True),
    }

    def _print_builtin_to_rust(self, e: Call) -> str | None:
        """Lower `print`/`eprint` and their fallible forms to Rust."""
        if not isinstance(e.func, Ident):
            return None
        kind = self._PRINT_BUILTINS.get(e.func.name)
        if kind is None:
            return None
        stderr, debug, fallible = kind
        if getattr(e, "inline_format", False) and isinstance(e.args[0], LitStr):
            fmt = e.args[0].value.replace("\\", "\\\\").replace('"', '\\"')
            end = "\n"
            holes: list[Expr] = []
            names = list(e.arg_names) + [None] * (len(e.args) - len(e.arg_names))
            for name, arg in zip(names[1:], e.args[1:]):
                if name is None:
                    holes.append(arg)
                elif name == "end" and isinstance(arg, LitStr):
                    end = arg.value
                elif name == "sep" and isinstance(arg, LitStr):
                    continue
                else:
                    raise UnsupportedNativePatternError(
                        "`sep` and `end` must be string literals",
                        e.line,
                        e.col,
                        getattr(e, "span", None),
                    )
            if end != "\n":
                escaped_end = (
                    end.replace("\\", "\\\\")
                    .replace('"', '\\"')
                    .replace("{", "{{")
                    .replace("}", "}}")
                )
                fmt += escaped_end
            rendered = ", ".join(self.expr_to_rust(arg) for arg in holes)
            if fallible:
                if end == "\n":
                    fmt += "\\n"
                return self._fallible_print(rendered, fmt, stderr)
            macro = "eprint" if stderr else "print"
            if end == "\n":
                macro += "ln"
            call = (
                f'{macro}!("{fmt}", {rendered})' if rendered else f'{macro}!("{fmt}")'
            )
            if end != "\n":
                stream = "stderr" if stderr else "stdout"
                call = (
                    f"{{ {call}; let _ = std::io::Write::flush("
                    f"&mut std::io::{stream}()); }}"
                )
            return call
        values: list[Expr] = []
        sep = " "
        end = "\n"
        names = list(e.arg_names) + [None] * (len(e.args) - len(e.arg_names))
        for name, arg in zip(names, e.args):
            if name is None:
                values.append(arg)
            elif name == "sep" and isinstance(arg, LitStr):
                sep = arg.value
            elif name == "end" and isinstance(arg, LitStr):
                end = arg.value
            else:
                raise UnsupportedNativePatternError(
                    "`sep` and `end` must be string literals",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
        specs: list[str] = []
        rendered: list[str] = []
        for arg in values:
            ty = self._expr_type(arg) or ""
            named = isinstance(arg, Ident) and (
                arg.name in self.container_bindings
                or arg.name in self.vec_bindings
                or arg.name in self.slice_bindings
            )
            container = named or ty.startswith(
                (
                    "Vec<",
                    "VecDeque<",
                    "LinkedList<",
                    "BTreeMap<",
                    "HashMap<",
                    "HashSet<",
                    "BTreeSet<",
                    "BinaryHeap<",
                    "Option<",
                    "Result<",
                    "(",
                    "[",
                )
            )
            specs.append("{}" if not debug and not container else "{:?}")
            rendered.append(self.expr_to_rust(arg))

        def literal(text: str) -> str:
            escaped = (
                text.replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("{", "{{")
                .replace("}", "}}")
            )
            return escaped

        body = literal(sep).join(specs)
        macro = "eprint" if stderr else "print"
        if end == "\n":
            macro += "ln"
            fmt = body
        else:
            fmt = body + literal(end)
        args = ", ".join(rendered)
        if fallible:
            if end == "\n":
                fmt = body + "\\n"
            return self._fallible_print(args, fmt, stderr)
        call = f'{macro}!("{fmt}", {args})' if args else f'{macro}!("{fmt}")'
        if end != "\n":
            stream = "stderr" if stderr else "stdout"
            call = (
                f"{{ {call}; let _ = std::io::Write::flush("
                f"&mut std::io::{stream}()); }}"
            )
        return call

    @staticmethod
    def _fallible_print(args: str, fmt: str, stderr: bool) -> str:
        """A write that reports the I/O error as `Result<(), PyErr>`."""
        stream = "stderr" if stderr else "stdout"
        rendered = f'format!("{fmt}", {args})' if args else f'format!("{fmt}")'
        return (
            "{ let __poly_text = "
            + rendered
            + f"; match std::io::Write::write_all(&mut std::io::{stream}(), __poly_text.as_bytes())"
            + f".and_then(|()| std::io::Write::flush(&mut std::io::{stream}())) {{"
            + " Ok(()) => Ok::<(), PyErr>(()),"
            + " Err(__poly_error) => Err(pyo3::exceptions::PyRuntimeError::new_err("
            + "__poly_error.to_string())), } }"
        )

    def _mentions_payload_enum(self, ty: object) -> bool:
        """True when `ty` names a generated enum with payload variants.

        Such an enum has no Python representation on this lane: it is not a
        `#[pyclass]`, and nothing converts it to or from a Python object. A
        `#[pyfunction]` whose signature mentions one cannot compile, so the
        function stays Rust-only instead of being exported.
        """
        if isinstance(ty, TypeName):
            if ty.name in self._payload_enum_names:
                return True
            return any(self._mentions_payload_enum(arg) for arg in ty.args)
        if isinstance(ty, (TypeRef, TypeSlice, TypeArray)):
            return self._mentions_payload_enum(ty.inner)
        if isinstance(ty, TypeTuple):
            return any(self._mentions_payload_enum(elem) for elem in ty.elems)
        if isinstance(ty, TypeFn):
            return any(self._mentions_payload_enum(param) for param in ty.params) or (
                ty.ret is not None and self._mentions_payload_enum(ty.ret)
            )
        return False

    def _convertible_at_export(self, ty) -> bool:
        if isinstance(ty, (TypeRef, TypeSlice, TypeArray)):
            return self._convertible_at_export(ty.inner)
        if isinstance(ty, TypeTuple):
            return all(self._convertible_at_export(elem) for elem in ty.elems)
        if isinstance(ty, TypeName):
            if ty.name in {"Vec", "Option", "HashMap", "BTreeMap", "HashSet", "Result"}:
                return all(self._convertible_at_export(a) for a in (ty.args or []))
            if ty.name in {"i64", "bool", "String", "f64", "f32", "i32", "i16", "i8",
                           "u64", "u32", "u16", "u8", "usize", "isize", "char", "Json"}:
                return True
            return ty.name in self.pyclass_names or ty.name in self._enum_names
        return False

    def _exportable(self, fn: FnDecl) -> bool:
        """Whether this function can carry `#[pyfunction]`.

        A `Result<T, E>` only exposes `T`: `E` becomes a `PyErr` at the
        boundary, so a payload enum in error position does not block export.
        A generator return type stays a Rust-side `PolyglotGenerator<T>`; PyO3
        has no converter for it. A reference parameter stays Rust-side unless
        its type is one PyO3 can extract by reference (`&str`, `&String`,
        `&Vec<T>`), so `&mut i64` is not exported.
        """
        if isinstance(fn.ret, TypeName) and fn.ret.name in {"Iterator", "Generator"}:
            return False
        # Functions whose parameters or return type use Rust-only values such as
        # function pointers (the LLM transports) must not be exposed to Python;
        # the native lane calls them through ordinary Rust dispatch.
        for param in fn.params:
            if isinstance(param.ty, TypeFn):
                return False
        if isinstance(fn.ret, TypeFn):
            return False
        for param in fn.params:
            ty = param.ty
            if not isinstance(ty, TypeRef):
                continue
            inner = ty.inner
            name = inner.name if isinstance(inner, TypeName) else None
            if ty.mutable or name not in {"String", "str", "Vec"}:
                return False
        if any(
            self._mentions_payload_enum(param.ty)
            for param in fn.params
            if param.ty is not None
        ):
            return False
        ret = fn.ret
        if isinstance(ret, TypeName) and ret.name == "Result" and len(ret.args) == 2:
            ret = ret.args[0]
        if ret is not None and not self._convertible_at_export(ret):
            return False
        return not (ret is not None and self._mentions_payload_enum(ret))

    def _generate_generator_fn(self, fn: FnDecl) -> None:
        """Emit a generator function over the thread-backed carrier."""
        if fn.generics:
            raise UnsupportedNativePatternError(
                f"generic generator '{fn.name}' is not supported on the native lane",
                fn.line,
                fn.col,
                getattr(fn, "span", None),
            )
        args = getattr(fn.ret, "args", None) or []
        if not args:
            raise TranslateError(
                f"generator '{fn.name}' must name an element type",
                fn.line,
                fn.col,
            )
        if isinstance(args[0], TypeTuple):
            raise UnsupportedNativePatternError(
                f"tuple generator elements in '{fn.name}' are not supported on the native lane",
                fn.line,
                fn.col,
                getattr(fn, "span", None),
            )
        element = self.type_to_rust(args[0])
        params = ", ".join(self.param_to_rust(param) for param in fn.params)
        visibility = "pub " if fn.is_pub and self._module_depth > 0 else ""
        self.emit(
            f"{visibility}fn {fn.name}({params}) -> PolyglotGenerator<{element}> {{"
        )
        self.indent()
        self.emit(f"__poly_generator::<{element}, _>(move |__gen_out, __gen_in| {{")
        self.indent()
        previous_element = self._generator_element_type
        previous_return = self._current_return_type
        self._generator_element_type = element
        self._current_return_type = "Iterator"
        try:
            if fn.body is None:
                self.emit("()")
            else:
                for stmt in fn.body.stmts:
                    self.generate_stmt(stmt)
                if fn.body.tail is not None:
                    self.set_origin(fn.body.tail)
                    if isinstance(fn.body.tail, IfExpr):
                        self._emit_if(fn.body.tail, as_stmt=True)
                    else:
                        self.emit(f"{self.expr_to_rust(fn.body.tail)};")
        finally:
            self._generator_element_type = previous_element
            self._current_return_type = previous_return
        self.dedent()
        self.emit("});")
        self.dedent()
        self.emit("}")
        self.emit()

    def _gen_yield_expr(self, e: Yield, *, statement: bool = False) -> str:
        element = self._generator_element_type
        if element is None:
            raise TranslateError(
                "`yield` is only supported inside a native generator", e.line, e.col
            )
        value = self.expr_to_rust(e.value) if e.value is not None else "()"
        prefix = (
            "{ let __gen_value: "
            + element
            + " = "
            + value
            + "; if __gen_out.send(Some(__gen_value)).is_err() { return; } "
        )
        if statement:
            return prefix + "if __gen_in.recv().is_err() { return; } }"
        return (
            prefix
            + "let __gen_received: Option<"
            + element
            + "> = match __gen_in.recv() { Ok(v) => v, Err(_) => return }; "
            + "match __gen_received { Some(__gen_sent) => __gen_sent, None => <"
            + element
            + " as Default>::default() } }"
        )

    def _gen_yield_from_expr(self, e: YieldFrom) -> str:
        element = self._generator_element_type
        if element is None:
            raise TranslateError(
                "`yield from` is only supported inside a native generator",
                e.line,
                e.col,
            )
        inner = self.expr_to_rust(e.value)
        return (
            "{ let mut __gen_delegate = "
            + inner
            + "; let mut __gen_advance = __gen_delegate.resume(); loop { "
            + "let __gen_item = match __gen_advance { Some(v) => v, None => break }; "
            + "if __gen_out.send(Some(__gen_item)).is_err() { return; } "
            + "let __gen_received: Option<"
            + element
            + "> = match __gen_in.recv() { Ok(v) => v, Err(_) => return }; "
            + "let __gen_sent: "
            + element
            + " = match __gen_received { Some(v) => v, None => <"
            + element
            + " as Default>::default() }; "
            + "__gen_advance = __gen_delegate.send(__gen_sent); } "
            + "<"
            + element
            + " as Default>::default() }"
        )

    def _error_argument(self, value: object, err_ty: str | None) -> str:
        """Render the argument for `PyRuntimeError::new_err`.

        A string error is already a message. An enum error is not: it has no
        `PyErrArguments`, so the per-enum `__poly_<Enum>_text` helper renders it
        first (see `_generate_error_conversion`).
        """
        rendered = self.expr_to_rust(value)
        if err_ty is not None:
            base = err_ty.split("<")[0].strip()
            if base in self._enum_names:
                return f"__poly_{base}_text(&({rendered}))"
        return rendered

    def expr_to_rust(self, e: Expr) -> str:
        if isinstance(e, OptChain):
            return self._opt_chain_to_rust(e)
        if isinstance(e, StructUpdate):
            base = self.expr_to_rust(e.base)
            temp = f"_with_{self._with_counter}"
            self._with_counter += 1
            parts = [f"let mut {temp} = {base};"]
            for field_name, value in e.fields:
                parts.append(f"{temp}.{field_name} = {self.expr_to_rust(value)};")
            parts.append(temp)
            return "{ " + " ".join(parts) + " }"
        if isinstance(e, Yield):
            return self._gen_yield_expr(e)
        if isinstance(e, YieldFrom):
            return self._gen_yield_from_expr(e)
        if isinstance(e, LitInt):
            return e.raw
        if isinstance(e, LitFloat):
            return e.raw
        if isinstance(e, LitStr):
            escaped = (
                e.value.replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("\n", "\\n")
                .replace("\r", "\\r")
                .replace("\t", "\\t")
            )
            return f'String::from("{escaped}")'
        if isinstance(e, LitChar):
            c = e.value
            if c == "\\":
                return "'\\\\'"
            if c == "'":
                return "'\\''"
            if c == "\n":
                return "'\\n'"
            if c == "\r":
                return "'\\r'"
            if c == "\t":
                return "'\\t'"
            if c == "\0":
                return "'\\0'"
            if c == "\x08":
                return "'\\x08'"
            if c == "\x0c":
                return "'\\x0c'"
            o = ord(c)
            if o < 0x20 or o == 0x7f:
                return f"'\\x{o:02x}'"
            return f"'{c}'"
        if isinstance(e, LitBool):
            return "true" if e.value else "false"
        if isinstance(e, Ident):
            if e.name in getattr(self, "static_mut_names", set()):
                return f"__poly_static_read(&{e.name})"
            if e.name in self._typed_result_names and e.name not in self.binding_types:
                # The function used as a value (not called): the wrapper takes
                # `PyResult`, the typed `Result` is what a fn-typed parameter
                # in this program declares.
                return self._typed_result_names[e.name]
            return e.name
        if isinstance(e, Path):
            if tuple(e.segments) in PYTHON_LANE_ONLY_PATHS:
                raise UnsupportedNativePatternError(
                    f"`{'::'.join(e.segments)}` is python-lane only: std has no "
                    "such item, and emitting the call would hand rustc a name "
                    "that cannot resolve",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            if e.segments[:1] == ["MaybeUninit"] and e.segments[1:] == ["uninit"]:
                inner = self.type_to_rust(e.generic_args[0]) if e.generic_args else ""
                if not inner:
                    raise TranslateError(
                        "`MaybeUninit::uninit` needs a type argument", 0, 0
                    )
                return f"PolyglotMaybeUninit::<{inner}>::uninit"
            if e.segments[:1] == ["MaybeUninit"] and e.segments[1:] == ["new"]:
                return "PolyglotMaybeUninit::new"
            if e.segments[:1] == ["ptr"] and e.segments[1:] in (
                ["alloc"],
                ["read"],
                ["write"],
                ["free"],
            ):
                return f"PolyglotRawPtr::{e.segments[1]}"
            if e.segments == ["Barrier", "new"]:
                return "PolyglotBarrier::new"
            if e.segments == ["Condvar", "new"]:
                return "PolyglotCondvar::new"
            if e.segments == ["mpsc", "channel"]:
                return "PolyglotChannelI64::new"
            if len(e.segments) == 2 and e.segments[0] == "f64":
                name = e.segments[1]
                mapped = _RUST_F64_CONSTANTS.get(name)
                if mapped is not None:
                    # EPSILON/MAX/MIN are inherent assoc consts, everything
                    # else lives in `std::f64::consts`.
                    if mapped == "MIN":
                        # polyglot's MIN is the smallest *positive* normal, the
                        # same as python's float_info.min; Rust's f64::MIN is
                        # the most negative finite value.
                        return "f64::MIN_POSITIVE"
                    if mapped in {"EPSILON", "MAX"}:
                        return f"f64::{mapped}"
                    return f"std::f64::consts::{mapped}"
            if (
                len(e.segments) == 2
                and e.segments[0] in {"Mutex", "RwLock"}
                and e.segments[1] == "new"
            ):
                wrapper = (
                    "PolyglotMutex" if e.segments[0] == "Mutex" else "PolyglotRwLock"
                )
                return f"{wrapper}::new"
            if (
                len(e.segments) == 2
                and e.segments[0] in _ATOMIC_TYPE_NAMES
                and e.segments[1] == "new"
            ):
                return f"std::sync::atomic::{e.segments[0]}::new"
            if (
                len(e.segments) == 2
                and e.segments[0] == "Ordering"
                and e.segments[1]
                in {"Relaxed", "Acquire", "Release", "AcqRel", "SeqCst"}
            ):
                return f"std::sync::atomic::Ordering::{e.segments[1]}"
            if e.segments == ["PhantomData"] and e.generic_args:
                inner = self.type_to_rust(e.generic_args[0])
                return f"PolyglotPhantom::<{inner}>::new()"
            # Polyglot includes splice imported modules into this one, so a
            # qualified call such as `str_utils::char_slice(...)` names a
            # top-level function here, exactly as the Python lane resolves it.
            # Keep Rust's own module paths (which never arrive as a Path from
            # source with a lower-case head that is a struct/enum) intact.
            if (
                e.segments
                and e.segments[0][:1].islower()
                and e.segments[0] not in self.struct_names
                and e.segments[0] not in self._enum_names
            ):
                return e.segments[-1]
            return "::".join(e.segments)
        if isinstance(e, Paren):
            return f"({self.expr_to_rust(e.inner)})"
        if isinstance(e, OptionSome):
            return f"Some({self.expr_to_rust(e.value)})"
        if isinstance(e, OptionNone):
            return "None"
        if isinstance(e, ResultOk):
            if self._result_types is not None:
                ok_ty, err_ty = self._result_types
                if self._result_mode == "enum":
                    return f"Ok::<{ok_ty}, {err_ty}>({self.expr_to_rust(e.value)})"
                return f"Ok::<{ok_ty}, PyErr>({self.expr_to_rust(e.value)})"
            return f"Ok::<_, PyErr>({self.expr_to_rust(e.value)})"
        if isinstance(e, ResultErr):
            if self._result_types is not None:
                ok_ty, err_ty = self._result_types
                if self._result_mode == "enum":
                    return f"Err::<{ok_ty}, {err_ty}>({self.expr_to_rust(e.value)})"
                return (
                    f"Err::<{ok_ty}, PyErr>("
                    f"pyo3::exceptions::PyRuntimeError::new_err("
                    f"{self._error_argument(e.value, err_ty)}))"
                )
            return (
                f"Err::<i64, PyErr>(pyo3::exceptions::PyRuntimeError::new_err("
                f"{self._error_argument(e.value, None)}))"
            )
        if isinstance(e, Unary):
            if (
                e.op == "&"
                and isinstance(e.operand, Index)
                and isinstance(e.operand.index, Range)
            ):
                return self.expr_to_rust(e.operand)
            if (
                e.op == "-"
                and isinstance(e.operand, Cast)
                and isinstance(e.operand.ty, TypeName)
                and e.operand.ty.name in {"isize", "usize"}
            ):
                return self.emit_cast(
                    Cast(
                        e.operand.line,
                        e.operand.col,
                        Unary(e.line, e.col, "-", e.operand.expr),
                        e.operand.ty,
                    )
                )
            op = "&mut " if e.op == "&mut" else e.op
            return f"({op}{self.expr_to_rust(e.operand)})"
        if isinstance(e, Raise):
            raise UnsupportedNativePatternError(
                "`raise` is python-lane only: stable Rust has no exception "
                "unwinding for a generated crate to raise",
                e.line,
                e.col,
                getattr(e, "span", None),
            )
        if isinstance(e, Binary):
            folded = _fold_literal_comparison(e)
            if folded is not None:
                return folded
            if e.op == "+" and (
                self._is_string_expr(e.left) or self._is_string_expr(e.right)
            ):
                return (
                    f'format!("{{}}{{}}", {self.expr_to_rust(e.left)}, '
                    f"{self.expr_to_rust(e.right)})"
                )
            left_rust = self.expr_to_rust(e.left)
            right_rust = self.expr_to_rust(e.right)
            left_type = self._expr_type(e.left)
            right_type = self._expr_type(e.right)
            if left_type == "char" and (
                right_type == "String" or self._is_string_expr(e.right)
            ):
                left_rust = f"{left_rust}.to_string()"
            elif right_type == "char" and (
                left_type == "String" or self._is_string_expr(e.left)
            ):
                right_rust = f"{right_rust}.to_string()"
            return f"({left_rust} {e.op} {right_rust})"
        if isinstance(e, Assign):
            value = self.expr_to_rust(e.value)
            place = self._union_place(e.target)
            if place is not None:
                return f"(unsafe {{ {place} = {value} }})"
            return f"({self.expr_to_rust(e.target)} = {value})"
        if isinstance(e, CompoundAssign):
            return (
                f"({self.expr_to_rust(e.target)} {e.op} {self.expr_to_rust(e.value)})"
            )
        if isinstance(e, Call):
            self._check_call_arguments(e)
            if (
                isinstance(e.func, Path)
                and e.func.segments
                and e.func.segments[0] in {"FrozenSet", "BitSet"}
            ):
                raise UnsupportedNativePatternError(
                    f"`{e.func.segments[0]}` is python-lane only: Rust has no "
                    "frozen set and no bit set in std, so the call would not "
                    "compile",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            printed = self._print_builtin_to_rust(e)
            if printed is not None:
                return printed
            if isinstance(e.func, Path) and e.func.segments in (
                ["std", "cmp", "max"],
                ["std", "cmp", "min"],
            ):
                if len(e.args) != 2:
                    raise TranslateError(
                        f"`{'::'.join(e.func.segments)}` needs two arguments",
                        e.line,
                        e.col,
                    )
                left = self.expr_to_rust(e.args[0])
                right = self.expr_to_rust(e.args[1])
                op = ">" if e.func.segments[-1] == "max" else "<"
                return (
                    f"({{ let __cmp_a = {left}; let __cmp_b = {right}; "
                    f"if __cmp_a {op} __cmp_b {{ __cmp_a }} else {{ __cmp_b }} }})"
                )
            if isinstance(e.func, Ident) and e.func.name == "_fmt" and len(e.args) == 1:
                # A format-string hole is a value that must render as text; the
                # python lane expressed it as `_fmt(x)`, and `format!("{}", x)`
                # is the native spelling of the same thing.
                return f'format!("{{}}", {self.expr_to_rust(e.args[0])})'
            if isinstance(e.func, Path) and len(e.func.segments) == 2:
                lane = self._lane_call(e)
                if lane is not None:
                    return lane
            if (
                isinstance(e.func, Ident)
                and e.func.name == "sleep_ms"
                and len(e.args) == 1
            ):
                # The timer the reactor already owns.  Without this mapping a
                # native build of an async fn that sleeps called an undefined
                # `sleep_ms`; the name table is the whole change here.  The
                # language-level drivers around it (block_on, spawn, select!)
                # still need an internal plain future, not a name.
                return f"polyglot_sleep_ms({self.expr_to_rust(e.args[0])})"
            if isinstance(e.func, Path) and e.func.segments == ["thread", "spawn"]:
                if len(e.args) != 1 or not isinstance(e.args[0], Closure):
                    raise TranslateError(
                        "`thread::spawn` takes one || closure", e.line, e.col
                    )
                if e.args[0].params:
                    raise TranslateError(
                        "the spawn closure takes no parameters", e.line, e.col
                    )
                closure = self.expr_to_rust(e.args[0])
                return f"PolyglotJoinHandle::new(std::thread::spawn(move {closure}))"
            if (
                isinstance(e.func, Path)
                and len(e.func.segments) == 2
                and e.func.segments[0]
                in {"RefCell", "UnsafeCell", "ManuallyDrop", "Pin"}
                and e.func.segments[1] == "new"
            ):
                if len(e.args) != 1:
                    raise TranslateError(
                        f"`{e.func.segments[0]}::new` takes one argument",
                        e.line,
                        e.col,
                    )
                wrapper = {
                    "RefCell": "PolyglotRefCell",
                    "UnsafeCell": "PolyglotUnsafeCell",
                    "ManuallyDrop": "PolyglotManualDrop",
                    "Pin": "PolyglotPin",
                }[e.func.segments[0]]
                return f"{wrapper}::new({self.expr_to_rust(e.args[0])})"
            if (
                isinstance(e.func, Path)
                and e.func.segments[:1] in (["Rc"], ["Arc"])
                and len(e.func.segments) == 2
                and e.func.segments[1] in {"new", "strong_count"}
            ):
                args = ", ".join(self.expr_to_rust(a) for a in e.args)
                return f"std::sync::Arc::{e.func.segments[1]}({args})"
            if isinstance(e.func, Ident) and e.func.name == "catch_unwind":
                if len(e.args) != 1 or not isinstance(e.args[0], Closure):
                    raise TranslateError(
                        "catch_unwind takes one || closure with no parameters",
                        e.line,
                        e.col,
                    )
                if e.args[0].params:
                    raise TranslateError(
                        "the catch_unwind closure takes no parameters",
                        e.line,
                        e.col,
                    )
                body = self.expr_to_rust(e.args[0].body)
                return f"__polyglot_recover(|| {body})"
            if isinstance(e.func, Ident) and e.func.name == "panic":
                if not e.args:
                    return 'panic!("panic called")'
                args = ", ".join(self.expr_to_rust(a) for a in e.args)
                return f'panic!("{{}}", {args})'
            # String literals already lower to String::from("..."). Wrapping
            # that again would emit String::from(String::from("...")).
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["String", "from"]
                and len(e.args) == 1
                and isinstance(e.args[0], LitStr)
            ):
                return self.expr_to_rust(e.args[0])
            call_name = self._call_name(e)
            call_args = (
                self._order_call_arguments(e, call_name)
                if call_name and call_name in self._function_param_names
                else e.args
            )
            args = ", ".join(self.expr_to_rust(a) for a in call_args)
            if isinstance(e.func, Ident) and e.func.name in self.foreign_fns:
                # A foreign call is an unsafe operation in Rust, exactly as it
                # is in C: the compiler cannot see the callee's contract.
                return f"unsafe {{ {e.func.name}({args}) }}"
            callee = self.expr_to_rust(e.func)
            if isinstance(e.func, Ident) and e.func.name not in self.binding_types:
                # A call to a function whose `Result` stayed typed goes to the
                # inner name, not to the exported wrapper. A local binding of
                # the same name is left alone: it shadows the function.
                callee = self._typed_result_names.get(e.func.name, callee)
                callee = self._slice_wrapper_names.get(e.func.name, callee)
            return f"{callee}({args})"
        if isinstance(e, MethodCall):
            if e.method in ROUND1_PYTHON_ONLY_METHODS:
                raise UnsupportedNativePatternError(
                    f"`{e.method}` is python-lane only in Round 1: the native "
                    "lane inherits its `Vec` surface from Rust, which has no "
                    "such method. Use the closest iterator chain instead",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            if e.method == "freeze":
                raise UnsupportedNativePatternError(
                    "`freeze()` is python-lane only: Rust has no frozen set, "
                    "and a `HashSet` used as a key would not compile",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            if isinstance(e.receiver, (LitInt, LitFloat)):
                # `2.0.pow(3.0)` is not valid Rust: the literal swallows the
                # dot. Name the receiver first instead of emitting a program
                # that will not parse.
                raise UnsupportedNativePatternError(
                    f"`{e.method}` on a numeric literal is python-lane only in "
                    "Round 1: the literal swallows the dot, so Rust needs a "
                    "named receiver. Bind the number to a name first.",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            recv = self._slice_receiver(e.receiver, self.expr_to_rust(e.receiver))
            if self._is_user_method_call(e):
                receiver_type = self._expr_struct_type(e.receiver) or self._expr_type(
                    e.receiver
                )
                method_args = self._order_method_arguments(
                    e, (receiver_type or "", e.method)
                )
                args = ", ".join(self.expr_to_rust(a) for a in method_args)
                return f"{recv}.{e.method}({args})"
            if e.method in {"index_of", "last_index_of"} and len(e.args) == 1:
                helper = (
                    "__poly_str_index_of"
                    if e.method == "index_of"
                    else "__poly_str_last_index_of"
                )
                return f"{helper}(&{recv}, {self._ref_arg_to_rust(e.args[0])})"
            if (
                e.method in {"contains", "starts_with", "ends_with"}
                and len(e.args) == 1
            ):
                return f"{recv}.{e.method}({self._ref_arg_to_rust(e.args[0])})"
            if e.method == "round" and not e.args:
                # The python lane rounds halves towards +inf, Rust's `round`
                # rounds them away from zero: -1.5 must answer -1, not -2.
                return f"({recv} + 0.5).floor()"
            if e.method == "log" and not e.args:
                # The python lane's `log()` is the natural log; Rust spells it
                # `ln()` and reserves `log()` for a base argument.
                return f"{recv}.ln()"
            if e.method == "log" and len(e.args) == 1:
                return f"{recv}.log({self.expr_to_rust(e.args[0])})"
            if e.method in PYTHON_LANE_ONLY_METHODS:
                raise UnsupportedNativePatternError(
                    f"`{e.method}()` is python-lane only: std has no such "
                    "method, and emitting the call would hand rustc a name "
                    "that cannot resolve",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            kind = self._map_kind(e.receiver)
            if kind in {"HashMap", "BTreeMap"}:
                if e.method == "insert" and len(e.args) == 2:
                    return (
                        f"{recv}.insert("
                        f"{self._owned_arg_to_rust(e.args[0])}, "
                        f"{self.expr_to_rust(e.args[1])})"
                    )
                if e.method == "get" and len(e.args) == 1:
                    return f"{recv}.get({self._ref_arg_to_rust(e.args[0])}).cloned()"
                if e.method == "get_mut" and len(e.args) == 1:
                    return f"{recv}.get_mut({self._ref_arg_to_rust(e.args[0])})"
                if e.method == "remove" and len(e.args) == 1:
                    return f"{recv}.remove({self._ref_arg_to_rust(e.args[0])})"
                if e.method == "contains_key" and len(e.args) == 1:
                    return f"{recv}.contains_key({self._ref_arg_to_rust(e.args[0])})"
                if e.method == "entry" and len(e.args) == 1:
                    return f"{recv}.entry({self._owned_arg_to_rust(e.args[0])})"
                if e.method == "keys" and not e.args:
                    return f"{recv}.keys().cloned().collect::<Vec<_>>()"
                if e.method == "into_keys" and not e.args:
                    return f"{recv}.into_iter().map(|(key, _)| key).collect::<Vec<_>>()"
                if e.method == "into_values" and not e.args:
                    return (
                        f"{recv}.into_iter().map(|(_, value)| value)"
                        ".collect::<Vec<_>>()"
                    )
                if e.method == "values" and not e.args:
                    return f"{recv}.values().cloned().collect::<Vec<_>>()"
                if e.method == "iter" and not e.args:
                    return (
                        f"{recv}.iter()"
                        ".map(|(key, value)| "
                        "(key.clone(), value.clone()))"
                        ".collect::<Vec<_>>()"
                    )
                if e.method == "iter_mut" and not e.args:
                    return f"{recv}.iter_mut()"
                if e.method == "values_mut" and not e.args:
                    return f"{recv}.values_mut()"
                if e.method == "drain" and not e.args:
                    return f"{recv}.drain().collect::<Vec<_>>()"
                if e.method == "first_key_value" and not e.args:
                    return (
                        f"{recv}.first_key_value()"
                        ".map(|(key, value)| (key.clone(), value.clone()))"
                    )
                if e.method == "pop_first" and not e.args:
                    return (
                        f"{recv}.pop_first()"
                        ".map(|(key, value)| (key.clone(), value.clone()))"
                    )
                if e.method == "range" and len(e.args) == 1:
                    range_expr = self.expr_to_rust(e.args[0])
                    return (
                        f"{recv}.range({range_expr})"
                        ".map(|(key, value)| (key.clone(), value.clone()))"
                        ".collect::<Vec<_>>()"
                    )
                if e.method == "extend" and len(e.args) == 1:
                    other = self.expr_to_rust(e.args[0])
                    return f"{recv}.extend({other}.into_iter())"
                if e.method == "get_key_value" and len(e.args) == 1:
                    key = self._ref_arg_to_rust(e.args[0])
                    return (
                        f"{recv}.get_key_value({key})"
                        ".map(|(key, value)| (key.clone(), value.clone()))"
                    )
                if e.method == "remove_entry" and len(e.args) == 1:
                    key = self._ref_arg_to_rust(e.args[0])
                    return f"{recv}.remove_entry({key})"
            if kind == "HashSet":
                if e.method == "insert" and len(e.args) == 1:
                    return f"{recv}.insert({self._owned_arg_to_rust(e.args[0])})"
                if e.method == "contains" and len(e.args) == 1:
                    return f"{recv}.contains({self._ref_arg_to_rust(e.args[0])})"
                if e.method == "remove" and len(e.args) == 1:
                    return f"{recv}.remove({self._ref_arg_to_rust(e.args[0])})"
                if e.method == "get_mut" and len(e.args) == 1:
                    return (
                        "polyglot_hashset_get_mut("
                        f"&({recv}), {self._ref_arg_to_rust(e.args[0])})"
                    )
                if e.method == "iter" and not e.args:
                    return f"{recv}.iter().cloned().collect::<Vec<_>>()"
                if e.method == "is_subset" and len(e.args) == 1:
                    return f"{recv}.is_subset(&{self.expr_to_rust(e.args[0])})"
            if self._is_map_entry_expr(e.receiver):
                if e.method == "key" and not e.args:
                    return f"{recv}.key().clone()"
                if e.method == "insert" and len(e.args) == 1:
                    # Entry::insert is not available on every supported rustc.
                    # Emulate its unconditional overwrite with an explicit
                    # occupied/vacant split while returning `&mut V` like Rust.
                    entry_mod = (
                        "hash_map"
                        if self._entry_map_kind(e.receiver) == "HashMap"
                        else "btree_map"
                    )
                    entry_path = f"std::collections::{entry_mod}::Entry"
                    value = self.expr_to_rust(e.args[0])
                    return (
                        f"{{ let value = {value}; match {recv} {{ "
                        f"{entry_path}::Occupied(mut occupied) => {{ "
                        "let slot = occupied.into_mut(); *slot = value; slot }, "
                        f"{entry_path}::Vacant(vacant) => vacant.insert(value) }} }}"
                    )
                if e.method == "or_insert_with_key" and len(e.args) == 1:
                    return f"{recv}.or_insert_with_key({self.expr_to_rust(e.args[0])})"
                if e.method == "or_insert" and len(e.args) == 1:
                    return f"{recv}.or_insert({self.expr_to_rust(e.args[0])})"
                if e.method == "or_insert_with" and len(e.args) == 1:
                    return f"{recv}.or_insert_with({self.expr_to_rust(e.args[0])})"
                if e.method == "or_default" and not e.args:
                    return f"{recv}.or_default()"
                if e.method == "and_modify" and len(e.args) == 1:
                    return f"{recv}.and_modify({self.expr_to_rust(e.args[0])})"
            if self._is_string_expr(e.receiver):
                if e.method == "replace_range" and len(e.args) == 2:
                    return (
                        f"{recv}.replace_range("
                        f"{self.expr_to_rust(e.args[0])}, "
                        f"&{self.expr_to_rust(e.args[1])})"
                    )
                if e.method == "insert_str" and len(e.args) == 2:
                    index = self._emit_usize_arg(e.args[0])
                    return (
                        f"{recv}.insert_str({index}, &{self.expr_to_rust(e.args[1])})"
                    )
                if e.method == "insert" and len(e.args) == 2:
                    index = self._emit_usize_arg(e.args[0])
                    return f"{recv}.insert({index}, {self.expr_to_rust(e.args[1])})"
                if e.method == "remove" and len(e.args) == 1:
                    return f"{recv}.remove({self._emit_usize_arg(e.args[0])})"
                if e.method == "truncate" and len(e.args) == 1:
                    return f"{recv}.truncate({self._emit_usize_arg(e.args[0])})"
                if e.method == "retain" and len(e.args) == 1:
                    return f"{recv}.retain({self.expr_to_rust(e.args[0])})"
                if e.method == "split_off" and len(e.args) == 1:
                    return f"{recv}.split_off({self._emit_usize_arg(e.args[0])})"
                if e.method in ("match_indices", "rmatch_indices") and len(e.args) == 1:
                    pattern = self.expr_to_rust(e.args[0])
                    return (
                        f"{recv}.{e.method}(&{pattern})"
                        ".map(|(index, part)| (index as i64, part.to_string()))"
                        ".collect::<Vec<_>>()"
                    )
                if e.method == "split_inclusive" and len(e.args) == 1:
                    separator = self.expr_to_rust(e.args[0])
                    return (
                        f"{recv}.split_inclusive(&{separator})"
                        ".map(String::from).collect::<Vec<_>>()"
                    )
                if e.method == "rsplit_inclusive" and len(e.args) == 1:
                    separator = self.expr_to_rust(e.args[0])
                    return (
                        "{ let parts = "
                        f"{recv}.split_inclusive(&{separator})"
                        ".map(String::from).collect::<Vec<String>>(); "
                        "parts.into_iter().rev().collect::<Vec<_>>() }"
                    )
            if e.method == "ok_or" and len(e.args) == 1:
                error = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.ok_or_else(|| "
                    "pyo3::exceptions::PyRuntimeError::new_err("
                    f"{error}))"
                )
            if e.method == "ok_or_else" and len(e.args) == 1:
                factory = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.ok_or_else(|| "
                    "pyo3::exceptions::PyRuntimeError::new_err("
                    f"({factory})()))"
                )
            if e.method == "context" and len(e.args) == 1:
                message = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.map_err(|__polyglot_cause| "
                    "pyo3::exceptions::PyRuntimeError::new_err(format!("
                    f'"{{}}: {{}}", {message}, __polyglot_err_text(&__polyglot_cause))))'
                )
            if e.method == "map_err" and len(e.args) == 1:
                return f"{recv}.map_err({self.expr_to_rust(e.args[0])})"
            if e.method == "unwrap" and not e.args:
                return f"{recv}.unwrap()"
            if e.method == "unwrap_err" and not e.args:
                return f"{recv}.unwrap_err()"
            if e.method == "expect" and len(e.args) == 1:
                message = self.expr_to_rust(e.args[0])
                return f"{recv}.expect(&{message})"
            if e.method == "expect_err" and len(e.args) == 1:
                message = self.expr_to_rust(e.args[0])
                return f"{recv}.expect_err(&{message})"
            if (
                e.method == "is_ok_and"
                and len(e.args) == 1
                and self._option_result_type(e.receiver) == "Result"
            ):
                return f"{recv}.is_ok_and({self.expr_to_rust(e.args[0])})"
            if (
                e.method == "is_err_and"
                and len(e.args) == 1
                and self._option_result_type(e.receiver) == "Result"
            ):
                return f"{recv}.is_err_and({self.expr_to_rust(e.args[0])})"
            if (
                e.method == "map_or"
                and len(e.args) == 2
                and self._option_result_type(e.receiver) == "Result"
            ):
                first = self.expr_to_rust(e.args[0])
                second = self.expr_to_rust(e.args[1])
                return f"{recv}.map_or({first}, {second})"
            if (
                e.method == "and"
                and len(e.args) == 1
                and self._option_result_type(e.receiver) == "Result"
            ):
                return f"{recv}.and({self.expr_to_rust(e.args[0])})"
            if (
                e.method == "or"
                and len(e.args) == 1
                and self._option_result_type(e.receiver) == "Result"
            ):
                return f"{recv}.or({self.expr_to_rust(e.args[0])})"
            if e.method == "unwrap_or" and len(e.args) == 1:
                return f"{recv}.unwrap_or({self.expr_to_rust(e.args[0])})"
            if e.method == "unwrap_or_else" and len(e.args) == 1:
                return f"{recv}.unwrap_or_else({self.expr_to_rust(e.args[0])})"
            if (
                e.method == "iter"
                and not e.args
                and self._option_result_type(e.receiver) == "Option"
            ):
                return f"{recv}.iter().cloned().collect::<Vec<_>>()"
            if (
                e.method in ("and", "or", "xor")
                and len(e.args) == 1
                and self._option_result_type(e.receiver) == "Option"
            ):
                return f"{recv}.{e.method}({self.expr_to_rust(e.args[0])})"
            if (
                e.method
                in (
                    "insert",
                    "get_or_insert",
                    "get_or_insert_with",
                    "is_some_and",
                    "is_none_or",
                )
                and len(e.args) == 1
                and self._option_result_type(e.receiver) == "Option"
            ):
                return f"{recv}.{e.method}({self.expr_to_rust(e.args[0])})"
            if (
                e.method in ("map_or", "map_or_else")
                and len(e.args) == 2
                and self._option_result_type(e.receiver) == "Option"
            ):
                first = self.expr_to_rust(e.args[0])
                second = self.expr_to_rust(e.args[1])
                return f"{recv}.{e.method}({first}, {second})"
            if e.method == "chars" and not e.args:
                return f"{recv}.chars().collect::<Vec<char>>()"
            if e.method == "char_indices" and not e.args:
                return (
                    f"{recv}.char_indices()"
                    ".map(|(index, character)| (index as i64, character.to_string()))"
                    ".collect::<Vec<_>>()"
                )
            if (
                e.method == "rev"
                and not e.args
                and isinstance(e.receiver, MethodCall)
                and e.receiver.method == "chars"
            ):
                inner = self.expr_to_rust(e.receiver.receiver)
                return f"{inner}.chars().rev().collect::<Vec<char>>()"
            if e.method == "rev" and not e.args:
                already_iterator = (
                    isinstance(e.receiver, MethodCall)
                    and e.receiver.method == "iter"
                    and not e.receiver.args
                )
                if already_iterator:
                    return f"{recv}.rev().cloned().collect::<Vec<_>>()"
                return f"{recv}.iter().rev().cloned().collect::<Vec<_>>()"
            if (
                e.method == "skip"
                and len(e.args) == 1
                and self._is_vec_expr(e.receiver)
            ):
                arg = self.expr_to_rust(e.args[0])
                return f"{recv}.iter().skip({arg}).cloned().collect::<Vec<_>>()"
            if e.method == "enumerate" and not e.args and self._is_vec_expr(e.receiver):
                return (
                    f"{recv}.iter().enumerate()"
                    ".map(|(index, value)| (index as i64, value.clone()))"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "zip" and len(e.args) == 1 and self._is_vec_expr(e.receiver):
                other = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.iter().zip({other}.iter())"
                    ".map(|(left, right)| (left.clone(), right.clone()))"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "flatten" and not e.args and self._is_vec_expr(e.receiver):
                return f"{recv}.iter().flatten().cloned().collect::<Vec<_>>()"
            if (
                e.method == "chain"
                and len(e.args) == 1
                and self._is_vec_expr(e.receiver)
            ):
                other = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.iter().chain({other}.iter()).cloned().collect::<Vec<_>>()"
                )
            if (
                e.method == "step_by"
                and len(e.args) == 1
                and self._is_vec_expr(e.receiver)
            ):
                step = self.expr_to_rust(e.args[0])
                return f"{recv}.iter().step_by({step}).cloned().collect::<Vec<_>>()"
            if (
                e.method == "split_first"
                and not e.args
                and self._is_vec_expr(e.receiver)
            ):
                return (
                    f"{recv}.split_first().map(|(first, rest)| (*first, rest.to_vec()))"
                )
            if (
                e.method == "split_last"
                and not e.args
                and self._is_vec_expr(e.receiver)
            ):
                return f"{recv}.split_last().map(|(last, rest)| (*last, rest.to_vec()))"
            if e.method == "bytes" and not e.args:
                return f"{recv}.bytes().collect::<Vec<u8>>()"
            if e.method == "parse" and not e.args:
                target = (
                    self.type_to_rust(e.generic_args[0]) if e.generic_args else "i64"
                )
                if (
                    target == "i64"
                    and isinstance(e.receiver, LitStr)
                    and not is_valid_i64_literal(e.receiver.value)
                ):
                    raise InvalidIntegerParseLiteralError(
                        e.receiver.value,
                        e.receiver.line,
                        e.receiver.col,
                        getattr(e.receiver, "span", None),
                    )
                return f"{recv}.parse::<{target}>().unwrap()"
            if e.method == "split" and len(e.args) == 1:
                separator = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.split(&{separator}).map(String::from).collect::<Vec<_>>()"
                )
            if e.method in ("splitn", "rsplitn") and len(e.args) == 2:
                count = self.expr_to_rust(e.args[0])
                separator = self.expr_to_rust(e.args[1])
                return (
                    f"{recv}.{e.method}({count}, &{separator})"
                    ".map(String::from).collect::<Vec<_>>()"
                )
            if e.method == "rsplit" and len(e.args) == 1:
                separator = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.rsplit(&{separator}).map(String::from).collect::<Vec<_>>()"
                )
            if e.method == "split_terminator" and len(e.args) == 1:
                separator = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.split_terminator(&{separator})"
                    ".map(String::from).collect::<Vec<_>>()"
                )
            if e.method == "rsplit_terminator" and len(e.args) == 1:
                separator = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.rsplit_terminator(&{separator})"
                    ".map(String::from).collect::<Vec<_>>()"
                )
            if e.method in ("matches", "rmatches") and len(e.args) == 1:
                pattern = self.expr_to_rust(e.args[0])
                return (
                    f"{recv}.{e.method}(&{pattern})"
                    ".map(String::from).collect::<Vec<_>>()"
                )
            if e.method == "replacen" and len(e.args) == 3:
                old = self.expr_to_rust(e.args[0])
                new = self.expr_to_rust(e.args[1])
                count = self.expr_to_rust(e.args[2])
                return f"{recv}.replacen(&{old}, &{new}, {count})"
            if e.method == "join" and len(e.args) == 1:
                separator = self.expr_to_rust(e.args[0])
                return f"{recv}.join(&{separator})"
            if e.method == "trim" and not e.args:
                return f"{recv}.trim().to_string()"
            if e.method in ("trim_start", "trim_end") and not e.args:
                return f"{recv}.{e.method}().to_string()"
            if e.method == "trim_matches" and len(e.args) == 1:
                return (
                    f"{recv}.trim_matches({self.expr_to_rust(e.args[0])}).to_string()"
                )
            if (
                e.method in ("trim_start_matches", "trim_end_matches")
                and len(e.args) == 1
            ):
                return f"{recv}.{e.method}({self.expr_to_rust(e.args[0])}).to_string()"
            if e.method == "is_ascii" and not e.args:
                return f"{recv}.is_ascii()"
            if e.method == "lines" and not e.args:
                return (
                    f"{recv}.lines().map(|line| line.to_string()).collect::<Vec<_>>()"
                )
            if e.method == "split_whitespace" and not e.args:
                return (
                    f"{recv}.split_whitespace()"
                    ".map(|part| part.to_string())"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "sort_unstable" and not e.args:
                return f"{recv}.sort_unstable()"
            if e.method == "as_bytes" and not e.args:
                return f"{recv}.as_bytes().to_vec()"
            if e.method == "is_char_boundary" and len(e.args) == 1:
                return f"{recv}.is_char_boundary({self._emit_usize_arg(e.args[0])})"
            if e.method == "is_alphabetic" and not e.args:
                return f"{recv}.is_alphabetic()"
            if e.method == "is_numeric" and not e.args:
                return f"{recv}.is_numeric()"
            if e.method == "is_alphanumeric" and not e.args:
                return f"{recv}.is_alphanumeric()"
            if e.method == "is_whitespace" and not e.args:
                return f"{recv}.is_whitespace()"
            if e.method == "is_uppercase" and not e.args:
                return f"{recv}.is_uppercase()"
            if e.method == "is_lowercase" and not e.args:
                return f"{recv}.is_lowercase()"
            if e.method == "to_digit" and len(e.args) == 1:
                radix = self.expr_to_rust(e.args[0])
                return f"{recv}.to_digit({radix} as u32)"
            if e.method == "is_ascii_alphabetic" and not e.args:
                return f"{recv}.is_ascii_alphabetic()"
            if e.method == "is_ascii_digit" and not e.args:
                return f"{recv}.is_ascii_digit()"
            if e.method == "is_ascii_alphanumeric" and not e.args:
                return f"{recv}.is_ascii_alphanumeric()"
            if e.method == "is_ascii_whitespace" and not e.args:
                return f"{recv}.is_ascii_whitespace()"
            if e.method == "is_ascii_uppercase" and not e.args:
                return f"{recv}.is_ascii_uppercase()"
            if e.method == "is_ascii_lowercase" and not e.args:
                return f"{recv}.is_ascii_lowercase()"
            if e.method == "is_ascii_punctuation" and not e.args:
                return f"{recv}.is_ascii_punctuation()"
            if e.method == "len_utf8" and not e.args:
                return f"{recv}.len_utf8()"
            if e.method == "len_utf16" and not e.args:
                return f"{recv}.len_utf16()"
            if e.method == "is_control" and not e.args:
                return f"{recv}.is_control()"
            if e.method == "is_ascii_hexdigit" and not e.args:
                return f"{recv}.is_ascii_hexdigit()"
            if e.method == "eq_ignore_ascii_case" and len(e.args) == 1:
                return f"{recv}.eq_ignore_ascii_case(&{self.expr_to_rust(e.args[0])})"
            if e.method == "is_ascii_control" and not e.args:
                return f"{recv}.is_ascii_control()"
            if e.method in ("to_ascii_lowercase", "to_ascii_uppercase") and not e.args:
                return f"{recv}.{e.method}()"
            if e.method == "replace" and len(e.args) == 2:
                old = self.expr_to_rust(e.args[0])
                new = self.expr_to_rust(e.args[1])
                return f"{recv}.replace(&{old}, &{new})"
            if e.method in ("starts_with", "ends_with") and len(e.args) == 1:
                arg = self.expr_to_rust(e.args[0])
                return f"{recv}.{e.method}(&{arg})"
            if (
                e.method == "map"
                and len(e.args) == 1
                and isinstance(e.args[0], Closure)
            ):
                option_kind = self._option_result_type(e.receiver)
                if option_kind is not None:
                    return f"{recv}.map({self.expr_to_rust(e.args[0])})"
                if self._is_iterator_chain(e.receiver):
                    body = self._inline_closure_body(e.args[0], ("*__borrowed",))
                    return f"{recv}.map(|__borrowed| {body})"
                return (
                    f"{recv}.into_iter().map("
                    f"{self.expr_to_rust(e.args[0])})"
                    ".collect::<Vec<_>>()"
                )
            if (
                e.method == "filter"
                and len(e.args) == 1
                and isinstance(e.args[0], Closure)
                and self._option_result_type(e.receiver) == "Option"
            ):
                # `Option::filter` hands the closure `&T` as well.
                body = self._inline_closure_body(e.args[0], ("*__borrowed",))
                return f"{recv}.filter(|__borrowed| {body})"
            if (
                e.method in ("filter", "take_while", "skip_while")
                and len(e.args) == 1
                and isinstance(e.args[0], Closure)
                and (
                    self._is_vec_expr(e.receiver) or isinstance(e.receiver, MethodCall)
                )
            ):
                # `filter` hands its closure a reference to the item, so the
                # parameter is bound by value inside the body before the user
                # expression sees it.
                body = self._inline_closure_body(e.args[0], ("*__borrowed",))
                if self._is_iterator_chain(e.receiver):
                    return f"{recv}.{e.method}(|__borrowed| {body})"
                return (
                    f"{recv}.into_iter().{e.method}(|__borrowed| {body})"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "collect" and not e.args and self._is_vec_expr(e.receiver):
                return f"{recv}.clone()"
            if e.method == "collect" and not e.args:
                return f"{recv}.collect::<Vec<_>>()"
            if e.method == "fold" and len(e.args) == 2:
                return (
                    f"{recv}.into_iter().fold("
                    f"{self.expr_to_rust(e.args[0])}, "
                    f"{self.expr_to_rust(e.args[1])})"
                )
            if e.method == "partition" and len(e.args) == 1:
                return f"{recv}.partition({self.expr_to_rust(e.args[0])})"
            if e.method == "len" and not e.args:
                return f"{recv}.len()"
            if e.method == "is_sorted" and not e.args:
                return f"{recv}.is_sorted()"
            if e.method in ("first", "last") and not e.args:
                return f"{recv}.{e.method}().cloned()"
            if e.method == "get" and len(e.args) == 1:
                return f"{recv}.get({self._emit_usize_arg(e.args[0])}).cloned()"
            if e.method == "truncate" and len(e.args) == 1:
                return f"{recv}.truncate({self._emit_usize_arg(e.args[0])})"
            if e.method in ("rotate_left", "rotate_right") and len(e.args) == 1:
                return f"{recv}.{e.method}({self._emit_usize_arg(e.args[0])})"
            if e.method == "fill" and len(e.args) == 1:
                return f"{recv}.fill({self.expr_to_rust(e.args[0])})"
            if e.method == "swap" and len(e.args) == 2:
                return (
                    f"{recv}.swap({self._emit_usize_arg(e.args[0])}, "
                    f"{self._emit_usize_arg(e.args[1])})"
                )
            if e.method == "extend_from_slice" and len(e.args) == 1:
                return f"{recv}.extend_from_slice(&{self.expr_to_rust(e.args[0])})"
            if e.method == "resize" and len(e.args) == 2:
                return (
                    f"{recv}.resize({self._emit_usize_arg(e.args[0])}, "
                    f"{self.expr_to_rust(e.args[1])})"
                )
            if e.method == "split_off" and len(e.args) == 1:
                return f"{recv}.split_off({self._emit_usize_arg(e.args[0])})"
            if (
                e.method == "split_at"
                and len(e.args) == 1
                and self._is_string_expr(e.receiver)
            ):
                index = self._emit_usize_arg(e.args[0])
                return (
                    f"{{ let (left, right) = {recv}.split_at({index}); "
                    "(left.to_string(), right.to_string()) }"
                )
            if e.method == "split_at" and len(e.args) == 1:
                index = self._emit_usize_arg(e.args[0])
                return (
                    f"{{ let (left, right) = {recv}.split_at({index}); "
                    "(left.to_vec(), right.to_vec()) }"
                )
            if e.method == "find" and len(e.args) == 1:
                return f"{recv}.find(&{self.expr_to_rust(e.args[0])})"
            if e.method == "binary_search" and len(e.args) == 1:
                return f"{recv}.binary_search(&{self.expr_to_rust(e.args[0])})"
            if (
                e.method == "binary_search_by"
                and len(e.args) == 1
                and isinstance(e.args[0], Closure)
            ):
                return (
                    f"{recv}.binary_search_by(|probe| "
                    + self._numeric_comparator_body(e.args[0], ("probe",))
                    + ")"
                )
            if (
                e.method == "binary_search_by_key"
                and len(e.args) == 2
                and isinstance(e.args[0], Closure)
            ):
                target = self.expr_to_rust(e.args[1])
                return (
                    f"{recv}.binary_search_by_key(&{target}, |value| "
                    + self._inline_closure_body(e.args[0], ("value",))
                    + ")"
                )
            if e.method == "drain" and len(e.args) == 1:
                return (
                    f"{recv}.drain({self.expr_to_rust(e.args[0])}).collect::<Vec<_>>()"
                )
            if e.method == "extract_if" and len(e.args) == 1:
                return (
                    f"{recv}.extract_if(.., {self.expr_to_rust(e.args[0])})"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "extract_if" and len(e.args) == 2:
                return (
                    f"{recv}.extract_if({self.expr_to_rust(e.args[0])}, "
                    f"{self.expr_to_rust(e.args[1])}).collect::<Vec<_>>()"
                )
            if e.method == "fill_with" and len(e.args) == 1:
                return f"{recv}.fill_with({self.expr_to_rust(e.args[0])})"
            if e.method == "partition_point" and len(e.args) == 1:
                return f"{recv}.partition_point({self.expr_to_rust(e.args[0])})"
            if e.method == "resize_with" and len(e.args) == 2:
                return (
                    f"{recv}.resize_with({self._emit_usize_arg(e.args[0])}, "
                    f"{self.expr_to_rust(e.args[1])})"
                )
            if e.method == "swap_with_slice" and len(e.args) == 1:
                return f"{recv}.swap_with_slice({self.expr_to_rust(e.args[0])})"
            if e.method == "rfind" and len(e.args) == 1:
                return f"{recv}.rfind(&{self.expr_to_rust(e.args[0])})"
            if e.method == "position" and len(e.args) == 1:
                return (
                    f"{recv}.clone().into_iter().position("
                    f"{self.expr_to_rust(e.args[0])})"
                    ".map(|index| index as i64)"
                )
            if e.method == "any" and len(e.args) == 1:
                return f"{recv}.clone().into_iter().any({self.expr_to_rust(e.args[0])})"
            if e.method == "all" and len(e.args) == 1:
                return f"{recv}.clone().into_iter().all({self.expr_to_rust(e.args[0])})"
            if e.method == "min" and not e.args:
                return f"{recv}.iter().min().cloned()"
            if e.method == "max" and not e.args:
                return f"{recv}.iter().max().cloned()"
            if e.method in ("sum", "product") and not e.args:
                element = self._sequence_element_type(e.receiver) or "i64"
                return f"{recv}.iter().copied().{e.method}::<{element}>()"
            if e.method in ("strip_prefix", "strip_suffix") and len(e.args) == 1:
                return (
                    f"{recv}.{e.method}(&{self.expr_to_rust(e.args[0])})"
                    ".map(|part| part.to_string())"
                )
            if e.method in ("split_once", "rsplit_once") and len(e.args) == 1:
                return (
                    f"{recv}.{e.method}(&{self.expr_to_rust(e.args[0])})"
                    ".map(|(left, right)| "
                    "(left.to_string(), right.to_string()))"
                )
            if e.method == "is_empty" and not e.args:
                return f"{recv}.is_empty()"
            if e.method == "repeat" and len(e.args) == 1:
                return f"{recv}.repeat({self._emit_usize_arg(e.args[0])})"
            if e.method == "contains" and len(e.args) == 1:
                arg = self.expr_to_rust(e.args[0])
                return f"{recv}.contains(&{arg})"
            if e.method == "insert" and len(e.args) == 2:
                index = self._emit_usize_arg(e.args[0])
                value = self.expr_to_rust(e.args[1])
                return f"{recv}.insert({index}, {value})"
            if e.method == "remove" and len(e.args) == 1:
                index = self._emit_usize_arg(e.args[0])
                return f"{recv}.remove({index})"
            if e.method in ("windows", "chunks") and len(e.args) == 1:
                size = self._emit_usize_arg(e.args[0])
                return (
                    f"{recv}.{e.method}({size})"
                    ".map(|window| window.to_vec())"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "chunks_exact" and len(e.args) == 1:
                size = self._emit_usize_arg(e.args[0])
                return (
                    f"{recv}.chunks_exact({size})"
                    ".map(|chunk| chunk.to_vec())"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "rchunks" and len(e.args) == 1:
                size = self._emit_usize_arg(e.args[0])
                return (
                    f"{recv}.rchunks({size})"
                    ".map(|chunk| chunk.to_vec())"
                    ".collect::<Vec<_>>()"
                )
            if e.method == "rchunks_exact" and len(e.args) == 1:
                size = self._emit_usize_arg(e.args[0])
                return (
                    f"{recv}.rchunks_exact({size})"
                    ".map(|chunk| chunk.to_vec())"
                    ".collect::<Vec<_>>()"
                )
            if (
                e.method == "sort_by"
                and len(e.args) == 1
                and isinstance(e.args[0], Closure)
                and len(e.args[0].params) == 2
                and isinstance(e.args[0].body, Binary)
                and e.args[0].body.op == "-"
            ):
                left_pat = e.args[0].params[0][0]
                right_pat = e.args[0].params[1][0]
                body = e.args[0].body
                if (
                    isinstance(left_pat, PatIdent)
                    and isinstance(right_pat, PatIdent)
                    and isinstance(body.left, Ident)
                    and isinstance(body.right, Ident)
                ):
                    # `a - b` sorts ascending, `b - a` descending; only the
                    # identity of the two operands matters.
                    if (
                        body.left.name == left_pat.name
                        and body.right.name == right_pat.name
                    ):
                        return (
                            f"{recv}.sort_by(|{left_pat.name}, "
                            f"{right_pat.name}| {left_pat.name}.cmp("
                            f"{right_pat.name}))"
                        )
                    if (
                        body.left.name == right_pat.name
                        and body.right.name == left_pat.name
                    ):
                        return (
                            f"{recv}.sort_by(|{left_pat.name}, "
                            f"{right_pat.name}| {right_pat.name}.cmp("
                            f"{left_pat.name}))"
                        )
            if (
                e.method == "sort_by_key"
                and len(e.args) == 1
                and isinstance(e.args[0], Closure)
            ):
                return f"{recv}.sort_by_key({self.expr_to_rust(e.args[0])})"
            if (
                e.method == "sort_unstable_by"
                and len(e.args) == 1
                and isinstance(e.args[0], Closure)
            ):
                return (
                    f"{recv}.sort_unstable_by(|left, right| "
                    + self._numeric_comparator_body(e.args[0], ("left", "right"))
                    + ")"
                )
            args = ", ".join(self.expr_to_rust(a) for a in e.args)
            return f"{self.expr_to_rust(e.receiver)}.{e.method}({args})"
        if isinstance(e, Field):
            union_owner = self._expr_struct_type(e.receiver)
            if union_owner in self.union_names:
                # Reading a union field is unsafe in Rust for the same reason
                # it is unsafe in C: the bytes may not hold this type.
                return f"unsafe {{ {self.expr_to_rust(e.receiver)}.{e.name} }}"
            if (
                self._self_field_aliases is not None
                and isinstance(e.receiver, Ident)
                and e.receiver.name == "self"
                and e.name in self._self_field_aliases
            ):
                return self._self_field_aliases[e.name]
            return f"{self.expr_to_rust(e.receiver)}.{e.name}"
        if isinstance(e, Index):
            recv = self.expr_to_rust(e.receiver)
            if isinstance(e.index, Range):
                start = (
                    self.expr_to_rust(e.index.start)
                    if e.index.start is not None
                    else ""
                )
                end = self.expr_to_rust(e.index.end) if e.index.end is not None else ""
                op = "..=" if e.index.inclusive else ".."
                if self._is_string_expr(e.receiver):
                    return f"{recv}[{start}{op}{end}].to_string()"
                return f"{recv}[{start}{op}{end}].to_vec()"
            self._check_type_boundary(
                self._expr_type(e.index),
                "usize",
                e.index,
            )
            idx = self.expr_to_rust(e.index)
            # Rust indexes with `usize` only; every other integer width has to be
            # converted, or `a[i]` with `i: i64` does not compile on this backend.
            if self._expr_type(e.index) != "usize":
                return f"{recv}[({idx}) as usize]"
            return f"{recv}[{idx}]"
        if isinstance(e, TupleExpr):
            elems = ", ".join(self.expr_to_rust(x) for x in e.elems)
            if len(e.elems) == 1:
                return f"({elems},)"
            return f"({elems})"
        if isinstance(e, ArrayExpr):
            elems = ", ".join(self.expr_to_rust(x) for x in e.elems)
            # An `[T; N]` annotation fixes the length, so the literal has to be
            # a Rust array; `vec![...]` is a Vec and does not unify with `[T; N]`.
            if self._want_array_value:
                return f"[{elems}]"
            return f"vec![{elems}]"
        if isinstance(e, RepeatArray):
            repeat = f"[{self.expr_to_rust(e.elem)}; {self.expr_to_rust(e.count)}]"
            if self._want_array_value:
                return repeat
            inner = self.expr_to_rust(e.elem)
            return f"vec![{inner}; {self.expr_to_rust(e.count)}]"
        if isinstance(e, StructLiteral):
            name = e.path.split("::")[-1]
            field_items = [f"{k}: {self.expr_to_rust(v)}" for k, v in e.fields]
            if e.rest is None and name in self.borrow_state_types:
                field_items.append(
                    "__polyglot_borrow_state: std::sync::Arc::new(std::sync::atomic::AtomicU8::new(0))"
                )
            fields = ", ".join(field_items)
            rest = ""
            if e.rest is not None:
                rest = f", ..{self.expr_to_rust(e.rest)}"
            return f"{name} {{ {fields}{rest} }}"
        if isinstance(e, IfExpr):
            then = self._block_as_expr(e.then_block)
            else_part = "()"
            if isinstance(e.else_branch, Block):
                else_part = self._block_as_expr(e.else_branch)
            elif e.else_branch is not None:
                else_part = self.expr_to_rust(e.else_branch)
            return (
                f"(if {self.expr_to_rust(e.cond)} {{ {then} }} else {{ {else_part} }})"
            )
        if isinstance(e, IfLet):
            then = self._block_as_expr(e.then_block)
            else_part = "()"
            if isinstance(e.else_branch, Block):
                else_part = self._block_as_expr(e.else_branch)
            elif e.else_branch is not None:
                else_part = self.expr_to_rust(e.else_branch)
            return (
                f"(if let {self.pattern_to_rust(e.pattern)} = "
                f"{self.expr_to_rust(e.value)} {{ {then} }} "
                f"else {{ {else_part} }})"
            )
        if isinstance(e, MatchExpr):
            warn_match_issues(
                e,
                scrutinee_type=self._match_scrutinee_type(e),
            )
            arms = []
            matched_error = self._scrutinee_error_type(e.scrutinee)
            previous_result_types = self._push_result_types(
                self._infer_result_ok_type(e)
            )
            try:
                for arm in e.arms:
                    pat = self.pattern_to_rust(arm.pattern)
                    guard = ""
                    if arm.guard is not None:
                        guard = f" if {self.expr_to_rust(arm.guard)}"
                    err_name = self._err_binding_name(arm.pattern)
                    if err_name is not None and matched_error is not None:
                        previous = self.binding_types.get(err_name)
                        self.binding_types[err_name] = matched_error
                        try:
                            inner = (
                                self._block_as_expr(arm.body)
                                if isinstance(arm.body, Block)
                                else self.expr_to_rust(arm.body)
                            )
                        finally:
                            if previous is None:
                                self.binding_types.pop(err_name, None)
                            else:
                                self.binding_types[err_name] = previous
                        arms.append(f"Err({err_name}){guard} => {{ {inner} }}")
                        continue
                    if err_name is not None:
                        previous = self.binding_types.get(err_name)
                        self.binding_types[err_name] = "String"
                        try:
                            inner = (
                                self._block_as_expr(arm.body)
                                if isinstance(arm.body, Block)
                                else self.expr_to_rust(arm.body)
                            )
                        finally:
                            if previous is None:
                                self.binding_types.pop(err_name, None)
                            else:
                                self.binding_types[err_name] = previous
                        arms.append(
                            f"Err(__polyglot_err){guard} => {{ "
                            f"let {err_name} = __polyglot_err_text(&__polyglot_err); "
                            f"{inner} }}"
                        )
                        continue
                    if isinstance(arm.body, Block):
                        body = f"{{ {self._block_as_expr(arm.body)} }}"
                    else:
                        body = self.expr_to_rust(arm.body)
                    arms.append(f"{pat}{guard} => {body}")
            finally:
                self._result_types = previous_result_types
            nested = self._nested_slice_match(e)
            if nested is not None:
                return f"({nested})"
            scrutinee = self._match_scrutinee(e.scrutinee, e.arms)
            if any(getattr(arm, "guard", None) is not None for arm in e.arms) and not self._has_unguarded_catchall(e.arms):
                arms.append("_ => panic!(\"non-exhaustive match\")")
            return f"(match {scrutinee} {{ {', '.join(arms)} }})"
        if isinstance(e, Loop):
            return "/* loop-expr not supported as value */"
        if isinstance(e, While):
            return "/* while-expr not supported as value */"
        if isinstance(e, WhileLet):
            return "/* while-let-expr not supported as value */"
        if isinstance(e, For):
            return "/* for-expr not supported as value */"
        if isinstance(e, Closure):
            params = []
            for pat, ty in e.params:
                p = self.pattern_to_rust(pat)
                if ty is not None:
                    p = f"{p}: {self.type_to_rust(ty)}"
                params.append(p)
            annotated_ok = None
            if (
                e.ret is not None
                and isinstance(e.ret, TypeName)
                and e.ret.name == "Result"
                and len(e.ret.args) == 2
            ):
                annotated_ok = self.type_to_rust(e.ret.args[0])
            elif e.ret is None:
                annotated_ok = self._infer_result_ok_type(e.body)
            previous = self._push_result_types(annotated_ok, force=True)
            try:
                body = (
                    self._block_as_expr(e.body)
                    if isinstance(e.body, Block)
                    else self.expr_to_rust(e.body)
                )
            finally:
                self._result_types = previous
            ret = ""
            if e.ret is not None:
                ret = f" -> {self.type_to_rust(e.ret)}"
            prefix = "move " if e.is_move else ""
            return f"{prefix}|{', '.join(params)}|{ret} {{ {body} }}"
        if isinstance(e, Range):
            start = self.expr_to_rust(e.start) if e.start is not None else ""
            end = self.expr_to_rust(e.end) if e.end is not None else ""
            op = "..=" if e.inclusive else ".."
            return f"({start}{op}{end})"
        if isinstance(e, Cast):
            return self.emit_cast(e)
        if isinstance(e, Await):
            return f"({self.expr_to_rust(e.expr)}).await"
        if isinstance(e, Try):
            if isinstance(e.expr, MethodCall) and e.expr.method == "parse":
                recv = self.expr_to_rust(e.expr.receiver)
                target = (
                    self.type_to_rust(e.expr.generic_args[0])
                    if e.expr.generic_args
                    else "i64"
                )
                return f"{recv}.parse::<{target}>()?"
            inner = self.expr_to_rust(e.expr)
            # A bare host call in `let x = __fs_read_text(p)?;` returns the
            # language-level `Result<_, String>`, which `?` cannot turn into a
            # `PyErr` on its own; adapt it exactly as a `return` does.
            return f"{self._adapt_host_result(e.expr, inner)}?"
        if isinstance(e, Return):
            if e.label_id is not None:
                if e.value is None:
                    return f"break '{e.label_id}"
                return f"break '{e.label_id} {self.expr_to_rust(e.value)}"
            if e.value is None:
                return "return"
            value = self.expr_to_rust(e.value)
            value = self._adapt_host_result(e.value, value)
            return f"return {value}"
        if isinstance(e, Break):
            label = f" '{e.label}" if e.label else ""
            if e.value is not None:
                return f"break{label} {self.expr_to_rust(e.value)}"
            return f"break{label}"
        if isinstance(e, Continue):
            label = f" '{e.label}" if e.label else ""
            return f"continue{label}"
        if isinstance(e, MacroCall):
            if e.path == "asm":
                return self._asm_to_rust(e)
            if isinstance(e.args, str):
                return f"{e.path}!({e.args})"
            if e.path in ("println", "print", "eprintln", "eprint", "format"):
                if not e.args:
                    return f"{e.path}!()"
                fmt_str = self._format_str(e.args[0])
                rest = ", ".join(self.expr_to_rust(a) for a in e.args[1:])
                if rest:
                    return f"{e.path}!({fmt_str}, {rest})"
                return f"{e.path}!({fmt_str})"
            if e.path == "write":
                if len(e.args) < 2:
                    return "write!().unwrap()"
                target = self.expr_to_rust(e.args[0])
                format_string = self._format_str(e.args[1])
                rest = ", ".join(self.expr_to_rust(arg) for arg in e.args[2:])
                args = f"{target}, {format_string}"
                if rest:
                    args += f", {rest}"
                return f"write!({args}).unwrap()"
            args = ", ".join(self.expr_to_rust(a) for a in e.args)
            if e.path == "vec":
                return f"vec![{args}]"
            return f"{e.path}!({args})"
        if isinstance(e, TryBlock):
            # A `try` block is the python lane's Result surface: it catches the
            # sentinel `?` raises and turns it into `Err`. Stable Rust has no
            # try blocks to emit (`try_blocks` is unstable), and emitting a
            # comment here would fail inside the generated crate instead of at
            # the source line.
            raise UnsupportedNativePatternError(
                "`try` blocks are lowered on the python lane only; the native "
                "lane has no stable `try {}` to emit",
                e.line,
                e.col,
            )
        if isinstance(e, Block):
            body = self._block_as_expr(e)
            if e.label_id:
                return f"'{e.label_id}: {{ {body} }}"
            return f"{{ {body} }}"
        return f"/* expr {type(e).__name__} */"

    def _sequence_element_type(self, expr: Expr) -> str | None:
        """Element type of a `Vec<T>`-shaped receiver when it is statically known."""
        if isinstance(expr, Ident):
            element = self.vec_element_types.get(expr.name)
            if element:
                return element
            declared = self.binding_types.get(expr.name) or ""
            if declared.startswith("Vec<") and declared.endswith(">"):
                return declared[4:-1]
        if isinstance(expr, MethodCall) and expr.generic_args:
            outer = self.type_to_rust(expr.generic_args[0])
            if outer.startswith("Vec<") and outer.endswith(">"):
                return outer[4:-1]
        return None

    def _is_string_expr(self, expr: Expr) -> bool:
        if isinstance(expr, LitStr):
            return True
        if isinstance(expr, MacroCall) and expr.path == "format":
            return True
        if isinstance(expr, Binary) and expr.op == "+":
            return self._is_string_expr(expr.left) or self._is_string_expr(expr.right)
        if isinstance(expr, Index):
            base = expr.receiver
            if isinstance(base, Ident):
                if base.name in getattr(self, "string_array_bindings", set()):
                    return True
                if self.vec_element_types.get(base.name) == "String":
                    return True
                if base.name in self.string_bindings:
                    return True
            if (
                isinstance(base, ArrayExpr)
                and base.elems
                and all(isinstance(e, LitStr) for e in base.elems)
            ):
                return True
        if isinstance(expr, Ident):
            return expr.name in self.string_bindings
        if isinstance(expr, Field):
            if not isinstance(expr.receiver, Ident):
                return False
            owner = (self.binding_types.get(expr.receiver.name) or "").split("<")[0]
            return self.struct_field_types.get(owner, {}).get(expr.name) == "String"
        if isinstance(expr, Call) and isinstance(expr.func, Ident):
            if expr.func.name == "_fmt":
                return True
            return self._function_return_types.get(expr.func.name) == "String"
        if isinstance(expr, MethodCall) and expr.method == "clone":
            return self._is_string_expr(expr.receiver)
        if isinstance(expr, MethodCall) and expr.method == "repeat":
            return True
        if isinstance(expr, MethodCall) and expr.method in {
            "to_string",
            "trim",
            "trim_start",
            "trim_end",
            "to_uppercase",
            "to_lowercase",
            "replace",
            "replacen",
        }:
            return True
        if isinstance(expr, MethodCall):
            return expr.method in {
                "insert_str",
                "match_indices",
                "replace",
                "replacen",
                "retain",
                "rmatch_indices",
                "rsplit_inclusive",
                "split_at",
                "split_inclusive",
                "split_off",
                "to_ascii_lowercase",
                "to_ascii_uppercase",
                "to_lowercase",
                "to_string",
                "to_uppercase",
                "trim",
                "trim_end",
                "trim_end_matches",
                "trim_matches",
                "trim_start",
                "trim_start_matches",
            }
        if isinstance(expr, MacroCall):
            return expr.path == "format"
        if isinstance(expr, Paren):
            return self._is_string_expr(expr.inner)
        return False

    def _is_iterator_chain(self, expr: Expr) -> bool:
        """True for `v.iter()` and chained iterator adapters."""
        expr = expr.inner if isinstance(expr, Paren) else expr
        if isinstance(expr, Call) and isinstance(expr.func, Ident):
            return expr.func.name == "iter"
        if isinstance(expr, MethodCall) and expr.method in {
            "iter",
            "iter_mut",
            "into_iter",
            "map",
            "filter",
            "filter_map",
            "take_while",
            "skip_while",
            "enumerate",
            "zip",
            "chain",
            "rev",
            "take",
            "skip",
            "step_by",
        }:
            if expr.method in {"iter", "iter_mut", "into_iter"}:
                return True
            return self._is_iterator_chain(expr.receiver)
        return False

    def _is_vec_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Ident):
            return expr.name in self.vec_bindings or expr.name in self.slice_bindings
        if isinstance(expr, (ArrayExpr, RepeatArray)):
            return True
        if isinstance(expr, MacroCall):
            return expr.path == "vec"
        if isinstance(expr, Paren):
            return self._is_vec_expr(expr.inner)
        if isinstance(expr, MethodCall) and expr.method in {
            "map",
            "filter",
            "take_while",
            "skip_while",
            "chain",
            "zip",
            "enumerate",
            "collect",
            "flatten",
            "clone",
        }:
            return self._is_vec_expr(expr.receiver)
        return False

    def _slice_receiver(self, expr: Expr, emitted: str) -> str:
        """Materialize a borrowed slice so existing Vec operations still work."""
        if isinstance(expr, Ident) and expr.name in self.slice_bindings:
            return f"({emitted}).to_vec()"
        return emitted

    # ---- nested slice patterns ---------------------------------------------

    def _nested_slice_match(self, m: MatchExpr) -> str | None:
        """Lower a slice pattern that sits inside another pattern.

        A slice pattern only type-checks against a slice, so a `Vec` reached
        through a struct field, an enum payload or a nested `Vec` has to be
        turned into a slice view at that exact position. Rust will not accept
        `Grid { coords: [x, y] }` because `coords` is a `Vec`, and it will not
        accept `[[a], [b]]` over `Vec<Vec<i64>>` because each element is still a
        `Vec`. One seam decides the view and rewrites the pattern, instead of
        three special cases at call sites.

        The slice stays narrow on purpose: one slice arm plus a wildcard
        fallback, no guard, and a single nesting level. Anything wider is
        refused by name so it cannot be silently mis-lowered.
        """
        carriers: list[tuple[int, str, str | None, Pattern]] = []
        for index, arm in enumerate(m.arms):
            pat = arm.pattern
            if isinstance(pat, PatSlice) and any(
                isinstance(elem, PatSlice) for elem in pat.elems
            ):
                carriers.append((index, "nested", None, pat))
            elif isinstance(pat, PatStruct):
                for field_name, field_pattern in pat.fields:
                    if isinstance(field_pattern, PatSlice):
                        carriers.append((index, "field", field_name, field_pattern))
            elif (
                isinstance(pat, PatEnum)
                and len(pat.args) == 1
                and isinstance(pat.args[0], PatSlice)
            ):
                carriers.append((index, "payload", None, pat.args[0]))
            elif isinstance(pat, PatEnum) and len(pat.args) > 1:
                for arg_index, arg in enumerate(pat.args):
                    if isinstance(arg, PatSlice):
                        carriers.append((index, "payload_arg", str(arg_index), arg))
        if not carriers:
            return None
        if len(carriers) > 1:
            index = carriers[1][0]
            raise UnsupportedNativePatternError(
                "more than one nested slice pattern in one match",
                m.arms[index].pattern.line,
                m.arms[index].pattern.col,
            )
        index, kind, field_name, inner = carriers[0]
        arm = m.arms[index]
        for other_index, other in enumerate(m.arms):
            if other_index == index:
                continue
            if not isinstance(other.pattern, PatWildcard):
                raise UnsupportedNativePatternError(
                    "a nested slice arm mixed with another non-wildcard arm",
                    other.pattern.line,
                    other.pattern.col,
                )
        if arm.guard is not None:
            raise UnsupportedNativePatternError(
                "a guard on a nested slice arm",
                arm.pattern.line,
                arm.pattern.col,
            )
        fallback = next(
            (
                self._arm_body_text(other)
                for other_index, other in enumerate(m.arms)
                if other_index != index and isinstance(other.pattern, PatWildcard)
            ),
            None,
        )
        if fallback is None:
            raise UnsupportedNativePatternError(
                "a nested slice arm without a wildcard fallback",
                arm.pattern.line,
                arm.pattern.col,
            )
        scrutinee = self.expr_to_rust(m.scrutinee)
        inner_pattern = self.pattern_to_rust(inner)
        body = self._arm_body_text(arm)
        if kind == "nested":
            view = (
                f"({scrutinee}).iter()"
                ".map(|__poly_row| __poly_row.as_slice())"
                ".collect::<Vec<_>>().as_slice()"
            )
            return f"match {view} {{ {inner_pattern} => {body}, _ => {fallback} }}"
        if kind == "field":
            if not isinstance(m.scrutinee, (Ident, Field)):
                raise UnsupportedNativePatternError(
                    "a slice pattern on a struct that is not a place expression",
                    arm.pattern.line,
                    arm.pattern.col,
                )
            view = f"({scrutinee}).{field_name}.as_slice()"
            return f"match {view} {{ {inner_pattern} => {body}, _ => {fallback} }}"
        assert isinstance(arm.pattern, PatEnum)
        if kind == "payload_arg":
            # A payload with sibling bindings: the slice argument gets a
            # temporary name so the remaining arguments keep their own bindings
            # in the arm that feeds the nested match.
            temp = "__poly_payload_0"
            arg_index = int(field_name)
            args_text = ", ".join(
                temp if position == arg_index else self.pattern_to_rust(arg)
                for position, arg in enumerate(arm.pattern.args)
            )
            variant = f"{arm.pattern.path}({args_text})"
            return (
                f"match {scrutinee} {{ {variant} => "
                f"match {temp}.as_slice() "
                f"{{ {inner_pattern} => {body}, _ => {fallback} }}, "
                f"_ => {fallback} }}"
            )
        variant = f"{arm.pattern.path}(__poly_payload)"
        return (
            f"match {scrutinee} {{ {variant} => "
            f"match __poly_payload.as_slice() "
            f"{{ {inner_pattern} => {body}, _ => {fallback} }}, "
            f"_ => {fallback} }}"
        )

    def _arm_body_text(self, arm: MatchArm) -> str:
        if isinstance(arm.body, Block):
            return f"{{ {self._block_as_expr(arm.body)} }}"
        return self.expr_to_rust(arm.body)

    def _match_scrutinee(self, expr: Expr, arms: list) -> str:
        emitted = self.expr_to_rust(expr)
        if any(isinstance(arm.pattern, PatSlice) for arm in arms) and not (
            isinstance(expr, Ident) and expr.name in self.slice_bindings
        ):
            return f"({emitted}).as_slice()"
        return emitted

    def _match_scrutinee_type(self, match: MatchExpr) -> str | None:
        if isinstance(match.scrutinee, Ident):
            return self.binding_types.get(match.scrutinee.name)
        return self._expr_variant_type(match.scrutinee)

    def _option_result_type(self, expr: Expr) -> str | None:
        if isinstance(expr, Ident):
            kind = self.binding_types.get(expr.name)
            return kind if kind in {"Option", "Result"} else None
        if isinstance(expr, Paren):
            return self._option_result_type(expr.inner)
        kind = self._expr_variant_type(expr)
        return kind if kind in {"Option", "Result"} else None

    def _expr_variant_type(self, expr: Expr) -> str | None:
        if isinstance(expr, (OptionSome, OptionNone)):
            return "Option"
        if isinstance(expr, (ResultOk, ResultErr)):
            return "Result"
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Ident)
            and expr.func.name == "catch_unwind"
        ):
            return "Result"
        if isinstance(expr, Call) and isinstance(expr.func, Ident):
            return self._function_return_types.get(expr.func.name)
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and len(expr.func.segments) == 1
        ):
            return self._function_return_types.get(expr.func.segments[0])
        if isinstance(expr, MethodCall) and expr.method in {"pop", "next"}:
            return "Option"
        if isinstance(expr, MethodCall) and expr.method in {
            "map",
            "context",
            "map_err",
            "and_then",
            "or_else",
            "filter",
        }:
            return self._option_result_type(expr.receiver)
        if isinstance(expr, Path) and expr.segments[:1] in (
            ["HashMap"],
            ["BTreeMap"],
            ["HashSet"],
        ):
            return expr.segments[0]
        if isinstance(expr, Call) and isinstance(expr.func, Path):
            segments = expr.func.segments
            if (
                len(segments) == 2
                and segments[1] == "new"
                and segments[0] in {"HashMap", "BTreeMap", "HashSet"}
            ):
                return segments[0]
        return None

    def _binding_type_name(self, ty: Type | None) -> str | None:
        if isinstance(ty, TypeRef):
            return self._binding_type_name(ty.inner)
        if isinstance(ty, TypeName):
            return ty.name
        return None

    def _union_place(self, target: Expr) -> str | None:
        """Render a union field as an assignment place (no `unsafe` wrapper)."""
        if not isinstance(target, Field):
            return None
        if self._expr_struct_type(target.receiver) not in self.union_names:
            return None
        return f"{self.expr_to_rust(target.receiver)}.{target.name}"

    def _expr_struct_type(self, expr: Expr) -> str | None:
        if isinstance(expr, Ident):
            if expr.name == "self" and self._current_impl_type is not None:
                return self._current_impl_type
            return self.binding_types.get(expr.name)
        if isinstance(expr, Paren):
            return self._expr_struct_type(expr.inner)
        if isinstance(expr, Field):
            owner = self._expr_struct_type(expr.receiver)
            if owner is None:
                return None
            return self.struct_field_types.get(owner, {}).get(expr.name)
        return None

    def _is_user_method_call(self, e: MethodCall) -> bool:
        """True when ``e`` calls a method declared in an ``impl`` block."""
        receiver_type = self._expr_struct_type(e.receiver) or self._expr_type(
            e.receiver
        )
        return (
            receiver_type is not None
            and (receiver_type, e.method) in self._method_return_types
        )

    def _is_hashmap_expr(self, expr: Expr) -> bool:
        return self._map_kind(expr) == "HashMap"

    def _is_btreemap_expr(self, expr: Expr) -> bool:
        return self._map_kind(expr) == "BTreeMap"

    def _is_hashset_expr(self, expr: Expr) -> bool:
        return self._map_kind(expr) == "HashSet"

    def _map_kind(self, expr: Expr) -> str | None:
        """Return the collection kind of an expression, if known."""
        if isinstance(expr, Paren):
            return self._map_kind(expr.inner)
        if isinstance(expr, Ident):
            kind = self.binding_types.get(expr.name)
            return kind if kind in {"HashMap", "BTreeMap", "HashSet"} else None
        if isinstance(expr, Field):
            owner = self._expr_struct_type(expr.receiver)
            if owner is None:
                return None
            kind = self.struct_field_types.get(owner, {}).get(expr.name)
            return kind if kind in {"HashMap", "BTreeMap", "HashSet"} else None
        if isinstance(expr, Call) and isinstance(expr.func, Path):
            segments = expr.func.segments
            if (
                len(segments) == 2
                and segments[1] == "new"
                and segments[0] in {"HashMap", "BTreeMap", "HashSet"}
            ):
                return segments[0]
        if (
            isinstance(expr, MethodCall)
            and expr.method == "unwrap"
            and isinstance(expr.receiver, MethodCall)
            and expr.receiver.method == "get"
        ):
            # A map lookup returns the nested map value (depth 1).
            kind = self._map_kind(expr.receiver.receiver)
            return kind if kind in {"HashMap", "BTreeMap"} else None
        return None

    def _is_map_entry_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Paren):
            return self._is_map_entry_expr(expr.inner)
        if isinstance(expr, MethodCall):
            if expr.method == "entry":
                return self._map_kind(expr.receiver) in {"HashMap", "BTreeMap"}
            if expr.method == "and_modify":
                return self._is_map_entry_expr(expr.receiver)
        return False

    def _entry_map_kind(self, expr: Expr) -> str | None:
        """Return the map kind behind an `entry(...)`/`and_modify(...)` chain."""
        if isinstance(expr, Paren):
            return self._entry_map_kind(expr.inner)
        if isinstance(expr, MethodCall):
            if expr.method == "entry":
                return self._map_kind(expr.receiver)
            if expr.method == "and_modify":
                return self._entry_map_kind(expr.receiver)
        return None

    def _ref_arg_to_rust(self, expr: Expr) -> str:
        if isinstance(expr, Unary) and expr.op in ("&", "&mut"):
            return f"&({self.expr_to_rust(expr.operand)})"
        return f"&({self.expr_to_rust(expr)})"

    def _owned_arg_to_rust(self, expr: Expr) -> str:
        if isinstance(expr, Unary) and expr.op in ("&", "&mut"):
            return self.expr_to_rust(expr.operand)
        return self.expr_to_rust(expr)

    def _infer_result_ok_type(self, expr: Expr | None) -> str | None:
        """Best-effort ``T`` of a ``Result<T, _>`` expression from its shape.

        Used when no annotation is in scope (closure bodies, bare blocks and
        match/if arms). Returning ``None`` means "no evidence", not "not a
        Result".
        """
        if expr is None:
            return None
        if isinstance(expr, ResultOk):
            if self._result_types is not None:
                return self._result_types[0]
            return self._expr_type(expr.value)
        if isinstance(expr, Block):
            return self._infer_result_ok_type(expr.tail)
        if isinstance(expr, IfExpr):
            return self._combine_result_ok_types((expr.then_block, expr.else_branch))
        if isinstance(expr, IfLet):
            return self._combine_result_ok_types((expr.then_block, expr.else_branch))
        if isinstance(expr, MatchExpr):
            return self._combine_result_ok_types(tuple(arm.body for arm in expr.arms))
        return None

    def _combine_result_ok_types(self, exprs) -> str | None:
        found: str | None = None
        for expr in exprs:
            candidate = self._infer_result_ok_type(expr)
            if candidate is None:
                continue
            if found is None:
                found = candidate
            elif candidate != found:
                return None
        return found

    def _push_result_types(
        self, ok_type: str | None, *, force: bool = False
    ) -> tuple[str, str] | None:
        """Enter a `Result<T, _>` scope; leave the scope untouched if unknown."""
        previous = self._result_types
        if ok_type is None and not force:
            return previous
        err_ty = "PyErr"
        if self._result_types is not None and self._result_types[1] not in ("PyErr",):
            err_ty = self._result_types[1]
        self._result_types = (ok_type, err_ty) if ok_type is not None else None
        return previous

    def _block_as_expr(self, block: Block) -> str:
        """Render a block as a Rust block body, including control flow.

        The expression emitter works on strings, while statements are emitted
        line by line. A nested block therefore borrows the line buffer for the
        duration of one block and restores it afterwards; source maps stay
        attached to the outer statement rather than drifting to temporary
        lines.
        """
        saved_lines = self.lines
        saved_line_map = self.line_map
        saved_line_nodes = self.line_map_nodes
        saved_source_lines = self.source_line_text_map
        self.lines = []
        self.line_map = {}
        self.line_map_nodes = {}
        self.source_line_text_map = {}
        try:
            self.generate_block_body(block)
            # Keep expression-position blocks on one line: the emitter already
            # inserts every separator, and a compact body reads the same as a
            # hand-written Rust expression.
            body = " ".join(line.strip() for line in self.lines if line.strip())
        finally:
            self.lines = saved_lines
            self.line_map = saved_line_map
            self.line_map_nodes = saved_line_nodes
            self.source_line_text_map = saved_source_lines
        return body

    # ---- types & patterns -------------------------------------------------

    def _generic_signature(self, fn: FnDecl) -> tuple[str, str]:
        """Rust `<F>` plus a `where` clause for kept generic functions."""
        params = [param for param in fn.generics if param.kind != "lifetime"]
        if not params:
            return "", ""
        angle = "<" + ", ".join(param.name for param in params) + ">"
        bounds: list[str] = []
        for param in params:
            for bound in param.bounds:
                text = self._bound_to_rust(bound)
                if text:
                    bounds.append(f"{param.name}: {text}")
            for bound in param.hrtb_bounds:
                text = self._bound_to_rust(bound)
                if text:
                    bounds.append(f"{param.name}: {text}")
        where = " where " + ", ".join(bounds) if bounds else ""
        return angle, where

    def _bound_to_rust(self, bound: object) -> str:
        if isinstance(bound, TypeName):
            args = ", ".join(self.type_to_rust(arg) for arg in bound.args)
            return f"{bound.name}<{args}>" if args else bound.name
        if isinstance(bound, TypeHigherRanked):
            lifetimes = ", ".join(bound.lifetimes)
            inner = self._bound_to_rust(bound.inner)
            return f"for<{lifetimes}> {inner}"
        if isinstance(bound, TypeBoundFn):
            params = ", ".join(self.type_to_rust(param) for param in bound.params)
            ret = self.type_to_rust(bound.ret)
            return f"{bound.name}({params}) -> {ret}"
        return ""

    def type_to_rust(self, ty: Type | None) -> str:
        if ty is None:
            return "()"
        if isinstance(ty, TypeName):
            name = ty.name
            if name in self.generic_type_names:
                return "i64"
            if name == "str":
                name = "String"
            if name == "Barrier":
                return "PolyglotBarrier"
            if name in _ATOMIC_TYPE_NAMES:
                return f"std::sync::atomic::{name}"
            if name in self.generic_struct_names:
                return name
            if ty.args:
                args = ", ".join(self.type_to_rust(a) for a in ty.args)
                if name == "PhantomData":
                    return f"PolyglotPhantom<{args}>"
                if name == "MaybeUninit":
                    return f"PolyglotMaybeUninit<{args}>"
                if name in {"Mutex", "RwLock"}:
                    wrapper = "PolyglotMutex" if name == "Mutex" else "PolyglotRwLock"
                    return f"{wrapper}<{args}>"
                if name in {"RefCell", "UnsafeCell", "ManuallyDrop", "Pin"}:
                    wrapper = {
                        "RefCell": "PolyglotRefCell",
                        "UnsafeCell": "PolyglotUnsafeCell",
                        "ManuallyDrop": "PolyglotManualDrop",
                        "Pin": "PolyglotPin",
                    }[name]
                    return f"{wrapper}<{args}>"
                if name in {"Rc", "Arc"}:
                    # The native class must stay Send, so both shared handles
                    # use the atomic form; `Rc` only promises single-threaded
                    # counting at the language level.
                    return f"std::sync::Arc<{args}>"
                if name == "Vec":
                    return f"Vec<{args}>"
                if name in {"Iterator", "Generator"}:
                    return f"PolyglotGenerator<{self.type_to_rust(ty.args[0])}>"
                if name == "Result" and len(ty.args) == 2:
                    # Language Result<T, String> is represented as
                    # Result<T, PyErr> in generated Rust; the exposed function
                    # boundary uses PyResult<T>. A generated enum error is the
                    # exception: the value keeps its variant inside the program
                    # and only turns into a PyErr at the exported wrapper.
                    error = ty.args[1]
                    if (
                        isinstance(error, TypeName)
                        and not error.args
                        and error.name in self._enum_names
                    ):
                        ok_ty = self.type_to_rust(ty.args[0])
                        return f"std::result::Result<{ok_ty}, {error.name}>"
                    return f"Result<{self.type_to_rust(ty.args[0])}, pyo3::PyErr>"
                return f"{name}<{args}>"
            return name
        if isinstance(ty, TypeRef):
            inner = ty.inner
            mut = "mut " if ty.mutable else ""
            if isinstance(inner, TypeName) and inner.name == "str":
                return f"&{mut}str"
            if (
                not ty.mutable
                and isinstance(inner, TypeName)
                and inner.name == "String"
            ):
                return f"&{mut}str"
            if not ty.mutable and isinstance(inner, TypeName) and inner.name == "Vec":
                args = ", ".join(self.type_to_rust(a) for a in inner.args)
                return f"&[{args}]"
            return f"&{mut}{self.type_to_rust(inner)}"
        if isinstance(ty, TypeSlice):
            return f"[{self.type_to_rust(ty.inner)}]"
        if isinstance(ty, TypeArray):
            return f"[{self.type_to_rust(ty.inner)}; {self.expr_to_rust(ty.size)}]"
        if isinstance(ty, TypeVector):
            return f"[{self.type_to_rust(ty.elem)}; {self.expr_to_rust(ty.size)}]"
        if isinstance(ty, TypeMask):
            return f"[bool; {self.expr_to_rust(ty.size)}]"
        if isinstance(ty, TypeTuple):
            elems = ", ".join(self.type_to_rust(t) for t in ty.elems)
            if len(ty.elems) == 1:
                elems += ","
            return f"({elems})"
        if isinstance(ty, TypeFn):
            params = ", ".join(self.type_to_rust(param) for param in ty.params)
            ret = self.type_to_rust(ty.ret) if ty.ret is not None else "()"
            return f"fn({params}) -> {ret}"
        if isinstance(ty, TypeBoundFn):
            params = ", ".join(self.type_to_rust(param) for param in ty.params)
            return f"{ty.name}({params}) -> {self.type_to_rust(ty.ret)}"
        if isinstance(ty, TypeHigherRanked):
            lifetimes = ", ".join(ty.lifetimes)
            return f"for<{lifetimes}> {self.type_to_rust(ty.inner)}"
        if isinstance(ty, TypeUnit):
            return "()"
        return "()"

    def _is_self_param(self, p: FnParam) -> bool:
        pattern = p.pattern
        if isinstance(pattern, PatIdent):
            return pattern.name == "self"
        if isinstance(pattern, PatRef):
            inner = pattern.inner
            return isinstance(inner, PatIdent) and inner.name == "self"
        return False

    def param_to_rust(self, p: FnParam, *, as_method: bool = False) -> str:
        pat = self.pattern_to_rust(p.pattern)

        if isinstance(p.pattern, PatIdent) and p.pattern.name == "self":
            return "self"
        if isinstance(p.pattern, PatRef):
            inner = p.pattern.inner
            if isinstance(inner, PatIdent) and inner.name == "self":
                return "&mut self" if p.pattern.mutable else "&self"

        if p.ty is None:
            return pat

        if not (isinstance(p.pattern, PatIdent) and p.pattern.mutable):
            pat = f"mut {pat}"
        return f"{pat}: {self.type_to_rust(p.ty)}"

    def pattern_to_rust(self, pat: Pattern) -> str:
        if isinstance(pat, PatIdent):
            mut = "mut " if pat.mutable else ""
            return f"{mut}{pat.name}"
        if isinstance(pat, PatWildcard):
            return "_"
        if isinstance(pat, PatRef):
            mut = "mut " if pat.mutable else ""
            return f"&{mut}{self.pattern_to_rust(pat.inner)}"
        if isinstance(pat, PatLiteral):
            val = pat.value
            if isinstance(val, LitBool):
                return "true" if val.value else "false"
            if isinstance(val, Unary) and val.op == "-":
                return f"-{self._pattern_bound_to_rust(val.operand)}"
            raw = getattr(val, "raw", None)
            if raw is not None:
                return raw
            value = getattr(val, "value", None)
            if value is not None:
                return repr(value)
            return str(val)
        if isinstance(pat, PatTuple):
            elems = ", ".join(self.pattern_to_rust(p) for p in pat.elems)
            if len(pat.elems) == 1:
                elems += ","
            return f"({elems})"
        if isinstance(pat, PatStruct):
            struct_short_name = pat.path.split("::")[-1]
            fields = ", ".join(
                f"{name}: {self.pattern_to_rust(field_pattern)}"
                for name, field_pattern in pat.fields
            )
            if pat.rest or struct_short_name in self.borrow_state_types:
                fields = f"{fields}, .." if fields else ".."
            return f"{pat.path} {{ {fields} }}"
        if isinstance(pat, PatEnum):
            args = ", ".join(self.pattern_to_rust(a) for a in pat.args)
            if args:
                return f"{pat.path}({args})"
            return pat.path
        if isinstance(pat, PatOr):
            return " | ".join(self.pattern_to_rust(alt) for alt in pat.alts)
        if isinstance(pat, PatRange):
            start = (
                self._pattern_bound_to_rust(pat.start) if pat.start is not None else ""
            )
            end = self._pattern_bound_to_rust(pat.end) if pat.end is not None else ""
            op = "..=" if pat.inclusive else ".."
            return f"{start}{op}{end}"
        if isinstance(pat, PatBinding):
            inner = self.pattern_to_rust(pat.inner)
            if isinstance(pat.inner, PatOr):
                inner = f"({inner})"
            return f"{pat.name} @ {inner}"
        if isinstance(pat, PatBox):
            raise UnsupportedNativePatternError(
                "Box patterns are supported only by the Python backend",
                pat.line,
                pat.col,
            )
        if isinstance(pat, PatConst):
            return pat.path if "::" in pat.path else f"self::{pat.path}"
        if isinstance(pat, PatPath):
            return pat.path
        if isinstance(pat, PatMacro):
            reject_pattern_macro(pat)
        if isinstance(pat, PatSlice):
            elems = ", ".join(
                self.pattern_to_rust(
                    elem.inner if isinstance(elem, PatRef) else elem,
                )
                for elem in pat.elems
            )
            return f"[{elems}]"
        if isinstance(pat, PatRest):
            return ".."
        return "_"

    def _pattern_bound_to_rust(self, bound: Expr) -> str:
        if isinstance(bound, Unary) and bound.op == "-":
            return f"-{self._pattern_bound_to_rust(bound.operand)}"
        raw = getattr(bound, "raw", None)
        if raw is not None:
            return raw
        if isinstance(bound, LitChar):
            return f"'{bound.value}'"
        if isinstance(bound, LitBool):
            return "true" if bound.value else "false"
        return self.expr_to_rust(bound)
