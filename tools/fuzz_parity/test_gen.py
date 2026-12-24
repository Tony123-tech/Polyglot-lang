"""Quick test of the minimal generator."""

import sys

sys.path.insert(0, ".")
from tools.fuzz_parity.generator import generate

for i in range(5):
    print("seed=" + str(i) + ": " + generate(i, max_lines=20)[:80])
