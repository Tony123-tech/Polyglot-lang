from __future__ import annotations

from irgen import IRGen
from lexer import Lexer
from parser import Parser
from typeck import TypeChecker


def compile_source(source: str) -> str:
    # 先建立 Lexer 實例，唔好直接傳 token list
    lexer = Lexer(source)
    parser = Parser(lexer)
    program = parser.parse_program()

    # 型別檢查先行，避免把壞程式丟給 LLVM verifier
    TypeChecker().check(program)

    generator = IRGen()
    llvm_ir = generator.generate(program)
    return llvm_ir


def main() -> None:
    import sys
    if len(sys.argv) != 2:
        print("usage: python compiler.py input.poly")
        return
    path = sys.argv[1]
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    ir = compile_source(src)
    print(ir)


if __name__ == "__main__":
    main()
