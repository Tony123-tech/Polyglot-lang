"""Boundary cases for ``std:llm`` pure helpers.

Each case calls a helper with an edge input and prints one line. The test
passes when all 50 cases run without a panic or crash.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(body: str) -> subprocess.CompletedProcess:
    path = ROOT / "build" / "llm_boundary.poly"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'include!("std:llm");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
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


def test_llm_boundary_helpers_run() -> None:
    body = """
    println!("{}", mask_secret("".to_string()));
    println!("{}", mask_secret("abcd".to_string()));
    println!("{}", mask_secret("abcde".to_string()));
    println!("{}", mask_secret("sk-1234567890".to_string()));
    println!("{}", mask_secret("a".to_string()));
    println!("{}", render_milli(0));
    println!("{}", render_milli(1000));
    println!("{}", render_milli(250));
    println!("{}", render_milli(-500));
    println!("{}", render_milli(1));
    println!("{}", render_milli(-1));
    println!("{}", render_milli(999));
    println!("{}", render_milli(1001));
    println!("{}", render_milli(2000));
    println!("{}", render_milli(-2000));
    println!("{}", parse_count("0".to_string()));
    println!("{}", parse_count("42".to_string()));
    println!("{}", parse_count("+7".to_string()));
    println!("{}", parse_count("-7".to_string()));
    println!("{}", parse_count("".to_string()));
    println!("{}", parse_count("1e3".to_string()));
    println!("{}", parse_count("12x".to_string()));
    println!("{}", parse_count("999999".to_string()));
    println!("{}", escape_json("".to_string()));
    println!("{}", escape_json("a\\"b".to_string()));
    println!("{}", escape_json("line\\nbreak".to_string()));
    println!("{}", escape_json("tab\\there".to_string()));
    println!("{}", escape_json("back\\\\slash".to_string()));
    println!("{}", unescape_json("a\\\\nb".to_string()));
    println!("{}", unescape_json("x\\\\ty".to_string()));
    println!("{}", unescape_json("q\\\\\\"r".to_string()));
    println!("{}", unescape_json("plain".to_string()));
    println!("{}", unescape_json("bad\\\\uZZZZ".to_string()));
    println!("{}", estimate_tokens("".to_string()));
    println!("{}", estimate_tokens("a".to_string()));
    println!("{}", estimate_tokens("abcd".to_string()));
    println!("{}", estimate_tokens("abcdefgh".to_string()));
    println!("{}", estimate_tokens("a very long sentence with many words".to_string()));
    println!("{}", estimate_message_tokens(Message::user("".to_string())));
    println!("{}", estimate_message_tokens(Message::user("hello".to_string())));
    println!("{}", estimate_messages_tokens(Vec::new()));
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));
    msgs.push(Message::assistant("ok".to_string()));
    println!("{}", estimate_messages_tokens(msgs));
    println!("{}", mask_secret("sk-super-secret-1234".to_string()));
    println!("{}", render_milli(0));
    println!("{}", parse_count("-0".to_string()));
    println!("{}", escape_json("\\u0000".to_string()));
    println!("{}", unescape_json("\\\\u0041".to_string()));
    println!("{}", estimate_tokens("   ".to_string()));
    println!("{}", mask_secret("12345".to_string()));
    println!("{}", render_milli(1000000));
    println!("{}", parse_count("+0".to_string()));
"""
    result = _run(body)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 53, (len(lines), result.stderr)