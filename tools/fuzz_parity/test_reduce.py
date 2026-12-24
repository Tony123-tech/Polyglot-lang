"""Quick test of the minimal reducer.

Uses a hand-crafted is_finding that checks whether a program still has
an E003 diagnostic in its detail (simulating a refusal).
"""

import sys

sys.path.insert(0, ".")
from tools.fuzz_parity.reducer import reduce


# A very simple is_finding: the program must contain the text E003
def is_finding(text: str) -> bool:
    return "E003" in text


# A program with E003 that we want to minimize
source = """fn main() -> i64 {
    let x: i64 = 1 + 2; // E003 type mismatch
    x
}"""

result = reduce(source, is_finding, max_steps=50)
print(" minimized source:")
print(result.source)
print(" steps:", result.steps)
print(" kind preserved:", "E003-related" if "E003" in result.source else "lost")
