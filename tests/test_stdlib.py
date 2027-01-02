"""The bundled ``stdlib/`` modules, exercised on both backends."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from _compat import toml as tomllib
from compiler.core.ast_nodes import FnDecl, StructDecl
from compiler.core.include_expander import IncludeNotFoundError, load_program

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"

MODULES = (
    "math",
    "algo",
    "str_utils",
    "collections",
    "yaml",
    "numpy",
    "linalg",
    "random",
    "io",
    "hash",
    "gui",
    "prelude",
    "num",
    "log",
    "test",
    "hex",
    "base64",
    "url",
    "csv",
    "tcp",
    "crypto",
    "tls",
)


# ---------------------------------------------------------------------------
# Probe programs
# ---------------------------------------------------------------------------
#
# Each probe returns a small integer score. The same text is compiled by the
# native backend (via ``SOURCES`` below) and wrapped in an include-expanded
# program for the Python backend.


PROBE_MATH = """\
fn stdlib_probe_math() -> i64 {
    let a = abs_i64(-5);
    let b = min_i64(3, 7);
    let c = max_i64(3, 7);
    let d = clamp_i64(15, 0, 10);
    let e = gcd(48, 18);
    let f = lcm(4, 6);
    let g = pow_mod(2, 10, 1000);
    let p = is_prime(97) as i64;
    let q = is_prime(91) as i64;
    let r = match sqrt_f64(9.0) { Ok(v) => v as i64, Err(_) => -1 };
    let s = exp_f64(0.0) as i64;
    let t = abs_f64(-2.5) as i64;
    a + b + c + d + e + f + g + p * 100 + q + r + s + t
}
"""

PROBE_ALGO = """\
fn stdlib_probe_algo() -> i64 {
    let xs: Vec<i64> = [3, 1, 2, 1].to_vec();
    let sorted = bubble_sort(xs.clone());
    let ins = insertion_sort(xs.clone());
    let sel = selection_sort(xs.clone());
    let pos = match binary_search(sorted.clone(), 2) { Some(p) => p as i64, None => -1 };
    let miss = match binary_search(sorted.clone(), 9) { Some(_) => 1, None => 0 };
    let lin = match linear_search(xs.clone(), 1) { Some(p) => p as i64, None => -1 };
    let total = sum(sorted.clone());
    let maxv = match max_value(xs.clone()) { Some(v) => v, None => 0 };
    let minv = match min_value(xs.clone()) { Some(v) => v, None => 0 };
    let uniq = unique(xs.clone());
    let reps = count_occurrences(xs.clone(), 1);
    let rev = reverse_values(xs.clone());
    let sorted_ok = is_sorted(sorted.clone()) as i64;
    sorted[0] * 1000000
        + ins[0] * 100000
        + sel[0] * 10000
        + (pos + 1) * 1000
        + miss * 100
        + (lin + 1) * 10
        + total
        + maxv
        + minv
        + (uniq.len() as i64)
        + reps
        + rev[0]
        + sorted_ok
}
"""

PROBE_STR_UTILS = """\
fn stdlib_probe_str_utils() -> i64 {
    let s = "  Hello World  ".to_string();
    let t = trim(s.clone());
    let up = to_upper(t.clone());
    let lo = to_lower(t.clone());
    let pre = starts_with(t.clone(), "Hello".to_string()) as i64;
    let suf = ends_with(t.clone(), "World".to_string()) as i64;
    let has = contains(t.clone(), "lo W".to_string()) as i64;
    let parts = split("a,b,c".to_string(), ",".to_string());
    let joined = join(parts.clone(), "-".to_string());
    let padded = pad_left("7".to_string(), 4, "0".to_string());
    let right = pad_right("7".to_string(), 4, "0".to_string());
    let counted = count_substring("banana".to_string(), "an".to_string());
    let bytes = count_byte("banana".to_string(), "a".to_string());
    let pal = is_palindrome("racecar".to_string()) as i64;
    let back = reverse_text("abc".to_string());
    let rep = repeat("ab".to_string(), 3);
    let rs = replace_all("a-b-c".to_string(), "-".to_string(), "+".to_string());
    let ts = trim_start("  x ".to_string());
    let te = trim_end("  x ".to_string());
    (t.len() as i64) * 1000000
        + (up.len() as i64) * 100000
        + (lo.len() as i64) * 10000
        + pre * 1000
        + suf * 100
        + has * 10
        + (parts.len() as i64)
        + (joined.len() as i64)
        + (padded.len() as i64)
        + (right.len() as i64)
        + counted
        + bytes
        + pal
        + (back.len() as i64)
        + (rep.len() as i64)
        + (rs.len() as i64)
        + (ts.len() as i64)
        + (te.len() as i64)
}
"""

PROBE_COLLECTIONS = """\
fn stdlib_probe_collections() -> i64 {
    let mut stack = Stack::new();
    stack.push(10);
    stack.push(20);
    let top = match stack.peek() { Some(v) => v, None => 0 };
    let popped = match stack.pop() { Some(v) => v, None => 0 };
    let stack_len = stack.len() as i64;

    let mut queue = Queue::new();
    queue.enqueue(1);
    queue.enqueue(2);
    let front = match queue.dequeue() { Some(v) => v, None => 0 };
    let queue_len = queue.len() as i64;

    let mut set = SetI64::new();
    let first = set.insert(5) as i64;
    let second = set.insert(5) as i64;
    let set_has = set.contains(5) as i64;
    let removed = set.remove(5) as i64;
    let set_len = set.len() as i64;

    let mut counter = Counter::new();
    counter.add("a".to_string());
    counter.add("a".to_string());
    counter.add("b".to_string());
    let a_count = counter.get("a".to_string());
    let b_count = counter.get("b".to_string());
    let total_count = counter.total();
    let counter_keys = counter.keys().len() as i64;

    top * 10000000
        + popped * 1000000
        + stack_len * 100000
        + front * 10000
        + queue_len * 1000
        + first * 100
        + second * 10
        + set_has
        + removed
        + set_len
        + a_count
        + b_count
        + total_count
        + counter_keys
}
"""

PROBE_NUMPY = """\
fn stdlib_probe_numpy() -> i64 {
    let a: NdArray = match from_vec([1.0, 2.0, 3.0, 4.0].to_vec(), 2, 2) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let b = eye(2);
    let z = zeros(2, 3);
    let o = ones(2, 2);
    let f = full(2, 2, 7.0);
    let shape = a.shape();
    let get_ok = match a.get(1, 0) { Some(v) => v, None => -1.0 };
    let get_miss = match a.get(9, 9) { Some(_) => 1, None => 0 };
    let mut m = zeros(2, 2);
    let set_ok = m.set(0, 1, 5.0) as i64;
    let at_value = m.at(0, 1);
    let sumab: NdArray = match a.add(&b) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let subab: NdArray = match a.sub(&b) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let mulab: NdArray = match a.mul(&a) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let trace = match a.trace() { Ok(v) => v, Err(_) => -1.0 };
    let total = a.sum();
    let mean = a.mean();
    let norm = a.frobenius_norm();
    let minv = match a.min() { Some(v) => v, None => -1.0 };
    let maxv = match a.max() { Some(v) => v, None => -1.0 };
    let amax = match a.argmax() { Some(v) => v as i64, None => -1 };
    let amin = match a.argmin() { Some(v) => v as i64, None => -1 };
    let t = a.transpose();
    let prod: NdArray = match a.matmul(&a) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let dot: NdArray = match a.dot(&b) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let exp0 = a.exp().at(0, 0);
    let sqrt4 = match a.sqrt() { Ok(v) => v.at(1, 1), Err(_) => -1.0 };
    let absv = a.neg().abs().at(0, 0);
    let scaled = a.scale(2.0).at(0, 0);
    let shifted = a.add_scalar(1.0).at(0, 0);
    let row = match a.row(0) { Ok(v) => v, Err(_) => [].to_vec() };
    let col = match a.col(1) { Ok(v) => v, Err(_) => [].to_vec() };
    let reshaped: NdArray = match a.reshape(4, 1) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let slice = from_slice([1.0, 2.0, 3.0].to_vec());
    let eq = a.approx_eq(&a, 1e-9) as i64;
    (shape[0] as i64) * 1000000000
        + (shape[1] as i64) * 100000000
        + (z.size() as i64) * 10000000
        + (o.sum() as i64) * 1000000
        + (f.sum() as i64) * 100000
        + (get_ok as i64) * 10000
        + get_miss * 1000
        + set_ok * 100
        + (at_value as i64) * 10
        + (sumab.at(0, 0) as i64)
        + (subab.at(0, 0) as i64)
        + (mulab.at(0, 0) as i64)
        + (trace as i64)
        + (total as i64)
        + (mean as i64)
        + (norm as i64)
        + (minv as i64)
        + (maxv as i64)
        + amax
        + amin
        + (t.at(0, 1) as i64)
        + (t.at(1, 0) as i64)
        + (prod.at(0, 0) as i64)
        + (prod.at(1, 1) as i64)
        + (dot.at(0, 0) as i64)
        + (exp0 as i64)
        + (sqrt4 as i64)
        + (absv as i64)
        + (scaled as i64)
        + (shifted as i64)
        + (row.len() as i64)
        + (col.len() as i64)
        + (reshaped.size() as i64)
        + (slice.ncols() as i64)
        + eq
}
"""

PROBE_LINALG = """\
fn stdlib_probe_linalg() -> i64 {
    let a = match from_vec([4.0, 7.0, 2.0, 6.0].to_vec(), 2, 2) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let inverse = match a.inv() { Ok(v) => v, Err(_) => zeros(0, 0) };
    let identity_check = match a.matmul(&inverse) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let inv_ok = identity_check.approx_eq(&eye(2), 1e-9) as i64;

    let solver = match from_vec([2.0, 1.0, 1.0, 3.0].to_vec(), 2, 2) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let rhs = match from_vec([5.0, 10.0].to_vec(), 2, 1) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let x = match solver.solve(&rhs) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let free_x = match solve(&solver, &rhs) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let free_inv = match inv(&solver) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let det = match determinant(&solver) { Ok(v) => v, Err(_) => -1.0 };
    let singular = match from_vec([1.0, 2.0, 2.0, 4.0].to_vec(), 2, 2) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let singular_err = match singular.inv() { Ok(_) => 0, Err(_) => 1 };

    inv_ok * 1000000000
        + (x.at(0, 0) as i64) * 100000000
        + (x.at(1, 0) as i64) * 10000000
        + (free_x.at(0, 0) as i64) * 1000000
        + (free_x.at(1, 0) as i64) * 100000
        + (free_inv.at(0, 0) as i64) * 10000
        + (det as i64) * 1000
        + singular_err * 100
        + (identity_check.at(0, 0) as i64)
}
"""

PROBE_RANDOM = """\
fn stdlib_probe_random() -> i64 {
    let mut r1 = Rng::seed(42u64);
    let mut r2 = Rng::from_seed(42u64);
    let v1 = r1.next_u64();
    let v2 = r2.next_u64();
    let same = (v1 == v2) as i64;
    let seq_ok = (v1 == 1546998764402558742u64) as i64;
    let f = r1.next_f64();
    let f_ok = ((f - 0.3789802506626686) < 1e-15 && (0.3789802506626686 - f) < 1e-15) as i64;
    let b = r1.next_bool() as i64;
    let roll = r1.roll_d6();
    let ranged = r1.range_i64(1, 7);
    let shuffled = r1.shuffle([1, 2, 3, 4, 5].to_vec());
    let shuffled_ok = (shuffled.len() == 5 && shuffled[0] == 4 && shuffled[4] == 5) as i64;
    let mut seeded = seed_rng(42u64);
    same * 1000000
        + seq_ok * 100000
        + f_ok * 10000
        + b * 1000
        + roll * 100
        + ranged * 10
        + shuffled_ok
        + (seeded.next_u64() == 1546998764402558742u64) as i64
}
"""

PROBE_PRELUDE = """\
fn stdlib_probe_prelude() -> i64 {
    let xs: Vec<i64> = [3, 1, 2].to_vec();
    let sorted = bubble_sort(xs.clone());
    let m: NdArray = match from_vec([1.0, 2.0, 3.0, 4.0].to_vec(), 2, 2) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let inv = match m.inv() { Ok(v) => v, Err(_) => zeros(0, 0) };
    let ident = match m.matmul(&inv) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let mut rng = Rng::seed(42u64);
    let r = rng.next_u64();
    gcd(48, 18) * 1000000
        + sorted[0] * 100000
        + (trim("  x  ".to_string()).len() as i64) * 10000
        + (ident.approx_eq(&eye(2), 1e-9) as i64) * 1000
        + (r == 1546998764402558742u64) as i64 * 100
        + (is_palindrome("racecar".to_string()) as i64) * 10
        + (pow_mod(2, 10, 1000) as i64)
}
"""

PROBE_INV_IDENTITY = """\
fn stdlib_probe_inv_identity() -> i64 {
    let a = match from_vec([4.0, 7.0, 2.0, 6.0].to_vec(), 2, 2) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let inverse = match a.inv() { Ok(v) => v, Err(_) => zeros(0, 0) };
    let product = match a.matmul(&inverse) { Ok(v) => v, Err(_) => zeros(0, 0) };
    product.approx_eq(&eye(2), 1e-9) as i64
}
"""

PROBE_SOLVE_EXACT = """\
fn stdlib_probe_solve_exact() -> i64 {
    let a = match from_vec([2.0, 1.0, 1.0, 3.0].to_vec(), 2, 2) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let rhs = match from_vec([5.0, 10.0].to_vec(), 2, 1) { Ok(v) => v, Err(_) => zeros(0, 0) };
    let x = match solve(&a, &rhs) { Ok(v) => v, Err(_) => zeros(0, 0) };
    ((x.at(0, 0) == 1.0) && (x.at(1, 0) == 3.0)) as i64
}
"""

PROBE_RNG_SEQUENCE = """\
fn stdlib_probe_rng_sequence() -> i64 {
    let expected: Vec<u64> = [
        1546998764402558742u64,
        6990951692964543102u64,
        12544586762248559009u64,
        17057574109182124193u64,
        18295552978065317476u64,
        14199186830065750584u64,
    ].to_vec();
    let mut rng = Rng::seed(42u64);
    let mut i = 0;
    let mut ok = 1;
    while i < expected.len() {
        if rng.next_u64() != expected[i] { ok = 0; }
        i = i + 1;
    }
    ok
}
"""


PROBE_TIER1_PARITY = r"""
fn stdlib_probe_tier1_parity() -> i64 {
    let mut score = 0;
    let e_acute = "e" + __chr(769).to_string();
    if grapheme_count(e_acute.clone()) == 1 { score = score + 1; }
    if first_grapheme(e_acute.clone()) == e_acute { score = score + 1; }
    if graphemes(e_acute.clone() + "a").len() == 2 { score = score + 1; }
    let value_count = match parse_many("[2, 3] true") {
        Ok(values) => values.len() as i64,
        Err(_) => -1,
    };
    if value_count == 2 { score = score + 1; }
    let parsed_end = match parse_at("[2, 3] tail", 0) {
        Ok(pair) => pair.1,
        Err(_) => -1,
    };
    if parsed_end == 6 { score = score + 1; }
    let digit_len = match compile("[[:digit:]]+") {
        Ok(rx) => match rx.re_match("123") {
            Ok(found) => match found {
                Some(m) => m.length(),
                None => 0,
            },
            Err(_) => -1,
        },
        Err(_) => -1,
    };
    if digit_len == 3 { score = score + 1; }
    let alpha_len = match compile("[[:alpha:]]+") {
        Ok(rx) => match rx.re_match("abc") {
            Ok(found) => match found {
                Some(m) => m.length(),
                None => 0,
            },
            Err(_) => -1,
        },
        Err(_) => -1,
    };
    if alpha_len == 3 { score = score + 1; }
    let bad = compile("[[:bogus:]]");
    if bad.is_err() { score = score + 1; }
    let row = from_slice([1.0, 2.0, 3.0].to_vec());
    let col = match from_vec([10.0, 20.0].to_vec(), 2, 1) {
        Ok(value) => value,
        Err(_) => zeros(0, 0),
    };
    let summed_at = match col.add_broadcast(&row) {
        Ok(summed) => summed.at(1, 2),
        Err(_) => -1.0,
    };
    if summed_at == 23.0 { score = score + 1; }
    let product_at = match col.mul_broadcast(&row) {
        Ok(product) => product.at(0, 2),
        Err(_) => -1.0,
    };
    if product_at == 30.0 { score = score + 1; }
    score
}
"""


# (probe function name, std module for the Python run, source)
PROBES = (
    ("stdlib_probe_math", "math", PROBE_MATH),
    ("stdlib_probe_algo", "algo", PROBE_ALGO),
    ("stdlib_probe_str_utils", "str_utils", PROBE_STR_UTILS),
    ("stdlib_probe_collections", "collections", PROBE_COLLECTIONS),
    ("stdlib_probe_numpy", "numpy", PROBE_NUMPY),
    ("stdlib_probe_linalg", "linalg", PROBE_LINALG),
    ("stdlib_probe_random", "random", PROBE_RANDOM),
    ("stdlib_probe_prelude", "prelude", PROBE_PRELUDE),
    ("stdlib_probe_inv_identity", "linalg", PROBE_INV_IDENTITY),
    ("stdlib_probe_solve_exact", "linalg", PROBE_SOLVE_EXACT),
    ("stdlib_probe_rng_sequence", "random", PROBE_RNG_SEQUENCE),
    ("stdlib_probe_tier1_parity", "prelude", PROBE_TIER1_PARITY),
)

EXPECTED = {
    "stdlib_probe_math": 173,
    "stdlib_probe_algo": 1113038,
    "stdlib_probe_str_utils": 12211151,
    "stdlib_probe_collections": 220111110,
    "stdlib_probe_numpy": 2266830239,
    "stdlib_probe_linalg": 1131305101,
    "stdlib_probe_random": 1111651,
    "stdlib_probe_prelude": 6111134,
    "stdlib_probe_inv_identity": 1,
    "stdlib_probe_solve_exact": 1,
    "stdlib_probe_rng_sequence": 1,
    "stdlib_probe_tier1_parity": 10,
}


def _stdlib_preamble() -> str:
    """All stdlib modules as one include-free source for a single native build."""
    chunks: list[str] = []
    for name in (
        "math",
        "algo",
        "str_utils",
        "collections",
        "numpy",
        "linalg",
        "random",
        "re",
        "json_text",
    ):
        text = (STDLIB / f"{name}.poly").read_text(encoding="utf-8")
        chunks.append(
            "\n".join(
                line
                for line in text.splitlines()
                if not line.strip().startswith("include!(")
            )
        )
    return "\n\n".join(chunks)


PREAMBLE = _stdlib_preamble()
SOURCES = {name: source for name, _module, source in PROBES}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run_python(tmp_path: Path, source: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "stdlib_probe.poly"
    path.write_text(source, encoding="utf-8")
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath += os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _python_program(module: str, probe: str, source: str) -> str:
    extra = ""
    if module == "prelude":
        extra = 'include!("std:re");\ninclude!("std:json_text");\n'
    return f'{extra}include!("std:{module}");\n\n{source}\nfn main() -> i64 {{ {probe}() }}\n'


# ---------------------------------------------------------------------------
# Packaging and resolution
# ---------------------------------------------------------------------------


def test_stdlib_modules_are_bundled():
    for name in MODULES:
        assert (STDLIB / f"{name}.poly").is_file(), name
    assert (STDLIB / "__init__.py").is_file()


def test_stdlib_is_declared_in_pyproject():
    with (ROOT / "pyproject.toml").open("rb") as handle:
        config = tomllib.load(handle)
    tools = config["tool"]["setuptools"]
    assert "stdlib*" in tools["packages"]["find"]["include"]
    assert tools["package-data"]["stdlib"] == ["*.poly"]


@pytest.mark.parametrize(
    "raw", ["std:missing_module", "std:../math", "std:/etc/passwd"]
)
def test_bad_std_include_is_e006(tmp_path: Path, raw: str):
    main = tmp_path / "main.poly"
    main.write_text(f'include!("{raw}");\nfn main() -> i64 {{ 0 }}\n', encoding="utf-8")
    with pytest.raises(IncludeNotFoundError) as excinfo:
        load_program(main)
    assert excinfo.value.code == "E006"


def test_prelude_defines_ndarray_once(tmp_path: Path):
    main = tmp_path / "main.poly"
    main.write_text(
        'include!("std:numpy");\ninclude!("std:prelude");\nfn main() -> i64 { 0 }\n',
        encoding="utf-8",
    )
    program = load_program(main)
    structs = [item.name for item in program.items if isinstance(item, StructDecl)]
    fns = [item.name for item in program.items if isinstance(item, FnDecl)]
    assert structs.count("NdArray") == 1
    assert fns.count("sqrt_f64") == 1
    assert fns.count("inv") == 1


def test_linalg_and_numpy_define_ndarray_once(tmp_path: Path):
    main = tmp_path / "main.poly"
    main.write_text(
        'include!("std:linalg");\ninclude!("std:numpy");\nfn main() -> i64 { 0 }\n',
        encoding="utf-8",
    )
    program = load_program(main)
    structs = [item.name for item in program.items if isinstance(item, StructDecl)]
    assert structs.count("NdArray") == 1


# ---------------------------------------------------------------------------
# Python backend
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("probe", "module", "source"), PROBES)
def test_stdlib_python_backend(tmp_path: Path, probe: str, module: str, source: str):
    result = _run_python(tmp_path, _python_program(module, probe, source))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(EXPECTED[probe])


def test_stdlib_python_backend_dedups_numpy_and_prelude(tmp_path: Path):
    source = (
        'include!("std:numpy");\n'
        'include!("std:prelude");\n\n'
        f"{PROBE_PRELUDE}\n"
        "fn main() -> i64 { stdlib_probe_prelude() }\n"
    )
    result = _run_python(tmp_path, source)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(EXPECTED["stdlib_probe_prelude"])


# ---------------------------------------------------------------------------
# Native backend
# ---------------------------------------------------------------------------


@pytest.mark.native
@pytest.mark.parametrize(("probe", "_module", "_source"), PROBES)
def test_stdlib_native_backend(native_ns, probe: str, _module: str, _source: str):
    assert native_ns[probe]() == EXPECTED[probe]


# ---------------------------------------------------------------------------
# Added pure helpers (str_utils / algo)
# ---------------------------------------------------------------------------


def _extra_module_ns(tmp_path: Path, module: str) -> dict:
    from backends.python.translator import compile_rust

    path = tmp_path / f"{module}_extra.poly"
    path.write_text(
        f'include!("std:{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


def test_str_utils_added_helpers_python_backend(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "str_utils")

    assert ns["trim_matches"]("xxabcxx", "xy") == "abc"
    assert ns["replace_first"]("a-b-c", "-", "+") == "a+b-c"
    assert ns["replace_first"]("abc", "-", "+") == "abc"

    remainder = ns["split_once"]("a:b:c", ":")
    assert remainder.is_some()
    assert remainder.unwrap() == "b:c"
    assert ns["split_once"]("abc", ":").is_none()

    assert ns["is_empty_text"]("") is True
    assert ns["is_empty_text"]("x") is False
    assert ns["capitalize"]("hello world") == "Hello world"
    assert ns["capitalize"]("") == ""
    assert ns["contains_any"]("hello", ["xyz", "ell"]) is True
    assert ns["contains_any"]("hello", ["xyz", "abc"]) is False
    assert ns["count_lines"]("a\nb\nc") == 3
    assert ns["count_lines"]("") == 0


def test_algo_added_helpers_python_backend(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "algo")

    assert ns["chunk_sum"]([1, 2, 3, 4, 5], 2) == [3, 7, 5]
    assert ns["chunk_sum"]([1, 2, 3], 0) == []
    assert ns["running_max"]([1, 3, 2, 5, 4]) == [1, 3, 3, 5, 5]
    assert ns["running_max"]([]) == []

    index = ns["find_index"]([1, 2, 3], 2)
    assert index.is_some()
    assert index.unwrap() == 1
    assert ns["find_index"]([1, 2, 3], 9).is_none()

    assert ns["all_equal"]([2, 2, 2]) is True
    assert ns["all_equal"]([2, 2, 3]) is False
    assert ns["all_equal"]([]) is True
    assert ns["rotate_left"]([1, 2, 3, 4], 1) == [2, 3, 4, 1]
    assert ns["rotate_left"]([1, 2, 3, 4], 7) == [4, 1, 2, 3]
    assert ns["zip_sum"]([1, 2, 3], [10, 20]) == [11, 22]
    assert ns["zip_sum"]([], [1]) == []


def test_prelude_exposes_added_pure_helpers(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "prelude")
    assert ns["capitalize"]("hi") == "Hi"
    assert ns["zip_sum"]([1, 2], [3, 4]) == [4, 6]
    assert "read_text_or" in ns


@pytest.mark.native
def test_str_utils_added_helpers_native_backend(native_ns):
    assert native_ns["trim_matches"]("xxabcxx", "xy") == "abc"
    assert native_ns["replace_first"]("a-b-c", "-", "+") == "a+b-c"
    assert native_ns["split_once"]("a:b:c", ":") == "b:c"
    assert native_ns["split_once"]("abc", ":") is None
    assert native_ns["is_empty_text"]("") is True
    assert native_ns["capitalize"]("hello world") == "Hello world"
    assert native_ns["contains_any"]("hello", ["xyz", "ell"]) is True
    assert native_ns["count_lines"]("a\nb\nc") == 3


@pytest.mark.native
def test_algo_added_helpers_native_backend(native_ns):
    assert native_ns["chunk_sum"]([1, 2, 3, 4, 5], 2) == [3, 7, 5]
    assert native_ns["chunk_sum"]([1, 2, 3], 0) == []
    assert native_ns["running_max"]([1, 3, 2, 5, 4]) == [1, 3, 3, 5, 5]
    assert native_ns["find_index"]([1, 2, 3], 2) == 1
    assert native_ns["find_index"]([1, 2, 3], 9) is None
    assert native_ns["all_equal"]([2, 2, 2]) is True
    assert native_ns["rotate_left"]([1, 2, 3, 4], 7) == [4, 1, 2, 3]
    assert native_ns["zip_sum"]([1, 2, 3], [10, 20]) == [11, 22]


def test_math_added_helpers_python_backend(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "math")

    assert ns["min_f64"](-1.5, 2.0) == -1.5
    assert ns["max_f64"](-1.5, 2.0) == 2.0
    assert ns["clamp_f64"](5.0, 0.0, 3.0) == 3.0
    assert ns["sign_i64"](-9) == -1
    assert ns["sign_i64"](0) == 0
    assert ns["sign_i64"](4) == 1
    assert ns["is_even"](4) is True
    assert ns["is_odd"](4) is False
    assert ns["factorial"](5).unwrap() == 120
    assert ns["factorial"](-1).is_none()
    assert ns["factorial"](21).is_none()
    assert ns["fibonacci"](10).unwrap() == 55
    assert ns["fibonacci"](-1).is_none()
    assert ns["is_power_of_two"](16) is True
    assert ns["is_power_of_two"](15) is False
    assert ns["next_power_of_two"](17).unwrap() == 32
    assert ns["next_power_of_two"](0).is_none()
    assert ns["log2_floor"](17).unwrap() == 4
    assert ns["log2_floor"](0).is_none()
    assert ns["abs_diff"](3, 9) == 6
    assert ns["div_floor"](-7, 2).unwrap() == -4
    assert ns["mod_floor"](-7, 2).unwrap() == 1
    assert ns["div_floor"](1, 0).is_none()
    assert ns["isqrt"](26).unwrap() == 5
    assert ns["isqrt"](-1).is_none()


def test_str_utils_more_helpers_python_backend(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "str_utils")

    assert ns["char_count"]("héllo") == 5
    assert ns["is_ascii_text"]("abc") is True
    assert ns["is_ascii_text"]("hé") is False
    assert ns["is_digit_text"]("123") is True
    assert ns["is_digit_text"]("12a") is False
    assert ns["is_digit_text"]("") is False
    assert ns["is_alpha_text"]("Abc") is True
    assert ns["is_alpha_text"]("Ab1") is False
    assert ns["find_char_index"]("héllo", "llo").unwrap() == 2
    assert ns["rfind_char_index"]("abcabc", "bc").unwrap() == 4
    assert ns["find_char_index"]("abc", "z").is_none()
    assert ns["truncate_chars"]("héllo", 2) == "hé"
    assert ns["truncate_chars"]("ab", 5) == "ab"
    assert ns["words"](" a  b\tc ") == ["a", "b", "c"]
    assert ns["count_words"]("a b c") == 3
    assert ns["pad_center"]("ab", 6, "-") == "--ab--"
    assert ns["pad_center"]("ab", 1, "-") == "ab"
    assert ns["remove_prefix"]("foobar", "foo") == "bar"
    assert ns["remove_prefix"]("bar", "foo") == "bar"
    assert ns["starts_with_any"]("hello", ["x", "he"]) is True
    assert ns["starts_with_any"]("hello", ["x", "yo"]) is False


def test_algo_more_helpers_python_backend(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "algo")

    assert ns["merge_sorted"]([1, 3, 5], [2, 4]) == [1, 2, 3, 4, 5]
    assert ns["merge_sorted"]([], [1]) == [1]
    assert ns["lower_bound"]([1, 2, 2, 3], 2) == 1
    assert ns["upper_bound"]([1, 2, 2, 3], 2) == 3
    assert ns["rotate_right"]([1, 2, 3, 4], 1) == [4, 1, 2, 3]
    assert ns["rotate_right"]([1, 2, 3, 4], 7) == [2, 3, 4, 1]
    assert ns["take_values"]([1, 2, 3], 2) == [1, 2]
    assert ns["take_values"]([1], 5) == [1]
    assert ns["drop_values"]([1, 2, 3], 2) == [3]
    assert ns["drop_values"]([1], 5) == []
    assert ns["mean_f64"]([1, 2, 3]).unwrap() == 2.0
    assert ns["mean_f64"]([]).is_none()
    assert ns["count_even"]([1, 2, 4]) == 2
    assert ns["sum_squares"]([1, 2, 3]) == 14
    below, at_or_above = ns["partition"]([5, 1, 4, 2], 3)
    assert below == [1, 2]
    assert at_or_above == [5, 4]
    assert ns["dedup_preserve"]([3, 1, 3, 2, 1]) == [3, 1, 2]
    assert ns["index_of_max"]([1, 9, 3]).unwrap() == 1
    assert ns["index_of_min"]([4, 2, 9]).unwrap() == 1
    assert ns["index_of_max"]([]).is_none()


def test_algo_stats_and_set_helpers_python_backend(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "algo")

    assert ns["median_f64"]([]).is_none()
    assert ns["median_f64"]([30, 10, 20]).unwrap() == 20.0
    assert ns["median_f64"]([40, 10, 30, 20]).unwrap() == 25.0

    assert ns["variance_f64"]([]).is_none()
    assert ns["variance_f64"]([5]).unwrap() == 0.0
    assert ns["variance_f64"]([2, 4, 4, 4, 5, 5, 7, 9]).unwrap() == 4.0

    assert ns["mode_value"]([]).is_none()
    assert ns["mode_value"]([4, 2, 4, 2, 1]).unwrap() == 2

    assert ns["kth_smallest"]([9, 1, 5, 3], 2).unwrap() == 5
    assert ns["kth_smallest"]([9, 1], 2).is_none()

    assert ns["max_subarray_sum"]([]).is_none()
    assert ns["max_subarray_sum"]([-2, 1, -3, 4, -1, 2, 1, -5, 4]).unwrap() == 6
    assert ns["max_subarray_sum"]([-8, -3, -6]).unwrap() == -3

    assert ns["product_checked"]([]).unwrap() == 1
    assert ns["product_checked"]([2, -3, 4]).unwrap() == -24
    assert ns["product_checked"]([3037000500, 3037000500]).is_none()

    assert ns["sum_squares_checked"]([]).unwrap() == 0
    assert ns["sum_squares_checked"]([3, -4]).unwrap() == 25
    assert ns["sum_squares_checked"]([3037000500, 1]).is_none()

    assert ns["clamp_values"]([-5, 0, 5, 10, 15], 0, 10) == [0, 0, 5, 10, 10]
    assert ns["intersect_sorted"]([1, 2, 2, 3, 5], [2, 2, 4, 5, 6]) == [2, 5]
    assert ns["difference_preserved"]([5, 1, 2, 3, 2, 4], [2, 4]) == [5, 1, 3]


def test_collections_map_and_counter_python_backend(tmp_path: Path):
    ns = _extra_module_ns(tmp_path, "collections")

    mapping = ns["MapI64"].new()
    assert mapping.len() == 0
    assert mapping.is_empty() is True
    assert mapping.insert(1, 10).is_none()
    assert mapping.insert(2, 20).is_none()
    assert mapping.insert(1, 11).unwrap() == 10
    assert mapping.get(1).unwrap() == 11
    assert mapping.get_or(9, -1) == -1
    assert mapping.contains_key(2) is True
    assert mapping.keys() == [1, 2]
    assert mapping.values() == [11, 20]
    assert mapping.to_pairs() == [(1, 11), (2, 20)]
    assert mapping.remove(1).unwrap() == 11
    assert mapping.remove(1).is_none()
    assert mapping.len() == 1

    built = ns["map_from_pairs"]([(1, 2), (3, 4)])
    assert built.get(3).unwrap() == 4
    assert built.len() == 2

    counter = ns["counter_from_names"](["x", "y", "x"])
    assert counter.get("x") == 2
    assert counter.len() == 2
    counter.add_many("y", 3)
    assert counter.get("y") == 4
    assert counter.total() == 6
    counter.remove("x")
    assert counter.keys() == ["y"]

    other = ns["Counter"].new()
    other.add("y")
    counter.merge(other)
    assert counter.get("y") == 5
    assert counter.values() == [5]


CONTAINER_SEMANTICS = """\
include!("std:collections");

fn main() -> i64 {
    // `add` is `add_many(key, 1)`, so the two paths must agree.
    let mut short = Counter::new();
    let mut long = Counter::new();
    short.add("a".to_string());
    long.add_many("a".to_string(), 1);
    short.add("a".to_string());
    long.add_many("a".to_string(), 1);
    println!("{} {}", short.get("a".to_string()), long.get("a".to_string()));

    // A negative amount subtracts; the multiset may hold a negative count and
    // `top_key` still answers with the largest one.
    let mut signed = Counter::new();
    signed.add_many("kept".to_string(), 2);
    signed.add_many("owed".to_string(), -5);
    println!("{} {} {}", signed.total(), signed.get("owed".to_string()), signed.top_key().unwrap_or("none".to_string()));

    // keys() and values() stay parallel across a removal.
    signed.remove("owed".to_string());
    println!("{} {} {}", signed.keys().len(), signed.values().len(), signed.values()[0]);

    // Queue is FIFO; dequeue on empty is None.
    let mut queue = Queue::new();
    queue.enqueue(1);
    queue.enqueue(2);
    println!("{} {} {}", queue.dequeue().unwrap_or(0), queue.dequeue().unwrap_or(0), queue.dequeue().unwrap_or(-1));

    // The two `insert` contracts are deliberately different.
    let mut set = SetI64::new();
    let mut map = MapI64::new();
    println!("{} {}", set.insert(4), set.insert(4));
    map.insert(4, 1);
    println!("{}", map.insert(4, 2).unwrap_or(-1));

    // `to_vec` hands back a copy, so writing to it cannot reach the stack.
    let mut stack = Stack::new();
    stack.push(9);
    let mut copy = stack.to_vec();
    copy.push(10);
    println!("{} {}", stack.len(), copy.len());

    // A dict comprehension lowers onto `dict_from_pairs`, so that function has
    // to keep returning a usable map even though `HashMap` is built in.
    let squared = {n => n * 2 for n in vec![1, 2, 3]};
    println!("{} {}", squared.len(), squared.get(2).unwrap_or(-1));
    0
}
"""


def test_collections_container_semantics(tmp_path: Path) -> None:
    result = _run_python(tmp_path, CONTAINER_SEMANTICS)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().split("\n") == [
        "2 2",
        "-3 -5 kept",
        "1 1 2",
        "1 2 -1",
        "true false",
        "1",
        "1 2",
        "3 4",
        # `run` echoes main's return value.
        "0",
    ]


def test_every_container_method_is_pub() -> None:
    """The module is included, so this is hygiene, not a hard requirement yet.

    A method without `pub` is still reachable through `include!` because the
    expansion is textual; `docs/stdlib.md` advertises these as the module's
    surface all the same, and the module path (`use polyglot::collections::…`)
    is the direction the compiler is heading.
    """
    text = (STDLIB / "collections.poly").read_text(encoding="utf-8")
    offenders = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("fn ") and not stripped.startswith("fn main"):
            offenders.append(stripped)
    assert offenders == []


YAML_DOC = r"""include!("std:yaml");

fn main() -> i64 {
    let text = "# comment\nname: polyglot\nport: +007\nstrict: true\nempty: ~\nnote: \"a\\tb\"\nname: last\n";
    let entries = parse_map(text.to_string()).unwrap();
    println!("len {}", entries.len());
    println!("port {}", lookup(entries.clone(), "port".to_string()).unwrap_or("?".to_string()));
    println!("empty {}", lookup(entries.clone(), "empty".to_string()).unwrap_or("?".to_string()));
    println!("name {}", lookup(entries.clone(), "name".to_string()).unwrap_or("?".to_string()));
    println!("note {}", lookup(entries.clone(), "note".to_string()).unwrap_or("?".to_string()).chars().len());
    println!("has {}", has_key(entries.clone(), "strict".to_string()));
    println!("first {}", entries[0].key());

    let items = parse_seq("- alpha\n- 42\n-\n- \"x y\"\n".to_string()).unwrap();
    let mut joined = "".to_string();
    let mut i = 0;
    while i < items.len() {
        if i > 0 {
            joined = format!("{}|{}", joined, items[i]);
        } else {
            joined = items[i].clone();
        }
        i = i + 1;
    }
    println!("seq {}", joined);

    let one = parse_map("k: 1\n".to_string()).unwrap();
    println!("rt {}", stringify_entries(one));

    println!("min {}", parse_scalar("-9223372036854775808".to_string()).unwrap_or("?".to_string()));
    println!("zero {}", parse_scalar("-0".to_string()).unwrap_or("?".to_string()));
    println!("float {}", parse_scalar("1.5".to_string()).unwrap_or("?".to_string()));

    for bad in ["\tkey: 1", "  key: 1", "outer:\n  inner: 1", "a: &anchor", "a: \"\\q\"", "a: 99999999999999999999", "a: 1\n---\nb: 2"] {
        match parse(bad.to_string()) {
            Ok(out) => println!("ACCEPTED [{}]", out),
            Err(error) => println!("REJECT {}", error),
        }
    }
    0
}
"""


def test_yaml_parses_flat_documents(tmp_path: Path) -> None:
    result = _run_python(tmp_path, YAML_DOC)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().split("\n")
    assert lines[:10] == [
        "len 6",
        "port 7",
        "empty null",
        "name last",
        "note 3",
        "has true",
        "first name",
        "seq alpha|42|null|x y",
        "rt k: 1",
        "min -9223372036854775808",
    ]
    assert lines[10] == "zero 0"
    assert lines[11] == "float 1.5"

    rejected = lines[12:-1]
    assert len(rejected) == 7, rejected
    assert all(line.startswith("REJECT ") for line in rejected), rejected
    assert "tab indentation" in rejected[0]
    assert "indented content" in rejected[1]
    assert "nested blocks" in rejected[2]
    assert "anchors" in rejected[3]
    assert "unknown escape sequence" in rejected[4]
    assert "does not fit in i64" in rejected[5]
    assert "document boundary" in rejected[6]


def test_yaml_sensitive_keys_names_credential_fields(tmp_path: Path) -> None:
    result = _run_python(
        tmp_path,
        r"""include!("std:yaml");

fn main() -> i64 {
    let entries = parse_map("name: app\napi_key: abc\nSECRET_TOKEN: xyz\nport: 80\n".to_string()).unwrap();
    let keys = sensitive_keys(entries);
    println!("{}", keys.join(",".to_string()));
    0
}
""",
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().split("\n")
    assert lines[0] == "api_key,SECRET_TOKEN"


def test_yaml_scalars_are_normalised(tmp_path: Path) -> None:
    ns = _extra_module_ns(tmp_path, "yaml")
    scalar = ns["parse_scalar"]
    assert scalar("+007").unwrap() == "7"
    assert scalar("007").unwrap() == "7"
    assert scalar("-0").unwrap() == "0"
    assert scalar("TRUE").unwrap() == "true"
    assert scalar("NULL").unwrap() == "null"
    assert scalar('"a\\tb"').unwrap() == "a\tb"
    assert scalar("'it''s'").unwrap() == "it's"
    assert scalar("1.5").unwrap() == "1.5"
    assert scalar("a: b").unwrap() == "a: b"
    assert scalar("&anchor").is_err()
    assert scalar("9223372036854775808").is_err()


@pytest.mark.native
def test_stdlib_growth_native_backend(native_ns):
    assert native_ns["min_f64"](-1.5, 2.0) == -1.5
    assert native_ns["clamp_f64"](5.0, 0.0, 3.0) == 3.0
    assert native_ns["sign_i64"](-9) == -1
    assert native_ns["is_even"](4) is True
    assert native_ns["factorial"](5) == 120
    assert native_ns["factorial"](21) is None
    assert native_ns["fibonacci"](10) == 55
    assert native_ns["is_power_of_two"](16) is True
    assert native_ns["next_power_of_two"](17) == 32
    assert native_ns["log2_floor"](17) == 4
    assert native_ns["div_floor"](-7, 2) == -4
    assert native_ns["mod_floor"](-7, 2) == 1
    assert native_ns["isqrt"](26) == 5

    assert native_ns["char_count"]("héllo") == 5
    assert native_ns["is_digit_text"]("123") is True
    assert native_ns["is_digit_text"]("12a") is False
    assert native_ns["is_alpha_text"]("Abc") is True
    assert native_ns["find_char_index"]("héllo", "llo") == 2
    assert native_ns["rfind_char_index"]("abcabc", "bc") == 4
    assert native_ns["truncate_chars"]("héllo", 2) == "hé"
    assert native_ns["words"](" a  b\tc ") == ["a", "b", "c"]
    assert native_ns["pad_center"]("ab", 6, "-") == "--ab--"
    assert native_ns["remove_prefix"]("foobar", "foo") == "bar"
    assert native_ns["starts_with_any"]("hello", ["x", "he"]) is True

    assert native_ns["merge_sorted"]([1, 3, 5], [2, 4]) == [1, 2, 3, 4, 5]
    assert native_ns["lower_bound"]([1, 2, 2, 3], 2) == 1
    assert native_ns["upper_bound"]([1, 2, 2, 3], 2) == 3
    assert native_ns["rotate_right"]([1, 2, 3, 4], 7) == [2, 3, 4, 1]
    assert native_ns["take_values"]([1, 2, 3], 2) == [1, 2]
    assert native_ns["drop_values"]([1, 2, 3], 2) == [3]
    assert native_ns["mean_f64"]([1, 2, 3]) == 2.0
    assert native_ns["count_even"]([1, 2, 4]) == 2
    assert native_ns["sum_squares"]([1, 2, 3]) == 14
    below, at_or_above = native_ns["partition"]([5, 1, 4, 2], 3)
    assert below == [1, 2]
    assert at_or_above == [5, 4]
    assert native_ns["dedup_preserve"]([3, 1, 3, 2, 1]) == [3, 1, 2]
    assert native_ns["index_of_max"]([1, 9, 3]) == 1

    mapping = native_ns["MapI64"]()
    assert mapping.is_empty() is True
    assert mapping.insert(1, 10) is None
    assert mapping.insert(1, 11) == 10
    assert mapping.get(1) == 11
    assert mapping.get_or(9, -1) == -1
    assert mapping.keys() == [1]
    assert mapping.remove(1) == 11
    assert mapping.remove(1) is None
    assert native_ns["map_from_pairs"]([(1, 2), (3, 4)]).get(3) == 4

    counter = native_ns["counter_from_names"](["x", "y", "x"])
    assert counter.get("x") == 2
    counter.add_many("y", 3)
    assert counter.get("y") == 4
    other = native_ns["Counter"]()
    other.add("y")
    counter.merge(other)
    assert counter.get("y") == 5
    counter.remove("x")
    assert counter.keys() == ["y"]

    # New helpers parity smoke
    assert native_ns["is_square_i64"](16) is True
    assert native_ns["is_square_i64"](15) is False
    assert native_ns["abs_diff_f64"](1.5, 4.0) == 2.5
    assert abs(native_ns["log_base_f64"](8.0, 2.0) - 3.0) < 1e-9
    assert native_ns["f64_to_i64_ceil"](-1.2) == -1
    assert native_ns["starts_with_ignore_case"]("Hello", "he") is True
    assert native_ns["ends_with_ignore_case"]("Hello", "LO") is True
    assert native_ns["contains_ignore_case"]("Hello", "ELL") is True
    assert native_ns["is_alnum_text"]("a1B") is True
    assert native_ns["second_max"]([1, 3, 2]) == 2
    assert native_ns["second_max"]([5, 5]) is None
    assert native_ns["all_in_range"]([1, 5, 3], 1, 5) is True
    assert native_ns["char_at"]("h\u00e9\u00e9", 1) == "\u00e9"
    assert native_ns["char_at"]("abc", 5) == ""
    set_left = native_ns["SetI64"]()
    set_left.insert(1)
    set_left.insert(2)
    set_right = native_ns["SetI64"]()
    set_right.insert(2)
    set_right.insert(3)
    assert set_left.union_with(set_right).to_vec() == [1, 2, 3]
    assert set_left.intersect(set_right).to_vec() == [2]
    assert set_left.difference(set_right).to_vec() == [1]
    rng = native_ns["seed_rng"](42)
    u = rng.uniform_f64()
    assert 0.0 <= u < 1.0
    g = rng.gauss_f64()
    assert isinstance(g, float)
    assert 5 <= rng.range_i64(5, 6) < 6
    assert native_ns["min3_i64"](1, 2, 3) == 1
    assert native_ns["max3_i64"](1, 2, 3) == 3
    assert native_ns["saturating_add_i64"](9223372036854775807, 1) == 9223372036854775807
    assert native_ns["gcd3"](12, 18, 24) == 6
    assert native_ns["pow_i64"](2, 10) == 1024
    assert native_ns["ceil_f64"](1.2) == 2.0
    assert native_ns["floor_f64"](1.9) == 1.0
    assert native_ns["round_f64"](1.6) == 2.0
    assert native_ns["bit_count_i64"](7) == 3
    assert native_ns["trailing_zeros_i64"](8) == 3
    assert native_ns["leading_zeros_i64"](1) == 63
    assert native_ns["sin_f64"](0.0) == 0.0
    assert abs(native_ns["cos_f64"](0.0) - 1.0) < 1e-9
    assert native_ns["cbrt_f64"](8.0) == 2.0
    assert native_ns["bool_to_i64"](True) == 1
    assert native_ns["is_zero"](0) is True

    assert native_ns["remove_suffix"]("hello", "lo") == "hel"
    assert native_ns["ensure_prefix"]("bar", "foo") == "foobar"
    assert native_ns["collapse_whitespace"]("a   b") == "a b"
    assert native_ns["title_case"]("hello world") == "Hello World"
    assert native_ns["byte_count"]("hi") == 2
    assert native_ns["normalize_spaces"]("  a  b  ") == "a b"
    assert native_ns["is_blank"]("   ") is True
    assert native_ns["reverse_words"]("a b c") == "c b a"
    assert native_ns["to_snake_case"]("HelloWorld") == "hello_world"
    assert native_ns["split_at"]("abcde", 2) == ("ab", "cde")
    assert native_ns["count_occurrences_str"]("banana", "an") == 2

    assert native_ns["all_positive"]([1, 2, 3]) is True
    assert native_ns["count_positive"]([1, -2, 3]) == 2
    assert native_ns["running_min"]([3, 1, 2]) == [3, 1, 1]
    assert native_ns["sort_descending"]([1, 3, 2]) == [3, 2, 1]
    assert native_ns["flatten_vecs"]([[1, 2], [3]]) == [1, 2, 3]
    assert native_ns["max_pair"]([1, 2], [3, 1]) == [3, 2]
    assert native_ns["min_pair"]([1, 2], [3, 1]) == [1, 1]
    assert native_ns["range_vec"](0, 5, 1) == [0, 1, 2, 3, 4]
    assert native_ns["iota"](4) == [0, 1, 2, 3]
    assert native_ns["fill_vec"](3, 7) == [7, 7, 7]
    assert native_ns["concat_vecs"]([1, 2], [3, 4]) == [1, 2, 3, 4]
    assert native_ns["prefix_sum"]([1, 2, 3]) == [1, 3, 6]
    assert native_ns["suffix_sum"]([1, 2, 3]) == [6, 5, 3]
    assert native_ns["unique_count"]([1, 1, 2]) == 2
    assert native_ns["zip_product"]([2, 3], [4, 5]) == [8, 15]
    assert native_ns["windows_sum"]([1, 2, 3, 4], 2) == [3, 5, 7]
    assert native_ns["chunk"]([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
