// Tree-sitter grammar for Polyglot (.poly). Focused on syntax highlighting and
// structural navigation; semantic checks belong to the compiler.

module.exports = grammar({
  name: "polyglot",

  extras: ($) => [/\s/, $.line_comment, $.block_comment],

  word: ($) => $.identifier,

  rules: {
    source_file: ($) => repeat($._item),

    _item: ($) =>
      choice(
        $.function_declaration,
        $.struct_declaration,
        $.enum_declaration,
        $.impl_block,
        $.const_declaration,
        $.type_alias,
        $.include_statement,
        $.use_declaration,
        $.test_declaration
      ),

    attribute: ($) =>
      seq(
        "#[",
        $.identifier,
        optional(seq("(", optional(commaSep(seq($.identifier, optional(seq("=", $._literal))))), ")")),
        "]"
      ),
    attributes: ($) => repeat1($.attribute),

    function_declaration: ($) =>
      seq(
        optional($.attributes),
        optional("pub"),
        "fn",
        $.identifier,
        optional($.type_parameters),
        $.parameter_list,
        optional(seq("->", $.type)),
        choice($.block, ";")
      ),

    parameter_list: ($) => seq("(", commaSep(seq(optional(seq(optional("mut"), $.identifier, ":", $.type)))), ")"),
    type_parameters: ($) => seq("<", commaSep($.identifier), ">"),

    struct_declaration: ($) =>
      seq(optional($.attributes), optional("pub"), "struct", $.identifier, optional($.type_parameters), $.field_list),

    field_list: ($) => seq("{", commaSep(seq($.identifier, ":", $.type)), optional(","), "}"),

    enum_declaration: ($) =>
      seq(optional($.attributes), optional("pub"), "enum", $.identifier, optional($.type_parameters), "{", commaSep($.variant), optional(","), "}"),

    variant: ($) => seq($.identifier, optional(seq("(", commaSep($.type), ")"))),

    impl_block: ($) =>
      seq(optional($.attributes), "impl", optional($.type_parameters), $.type, optional(seq("for", $.type)), "{", repeat($.function_declaration), "}"),

    const_declaration: ($) =>
      seq(optional($.attributes), optional("pub"), "const", $.identifier, ":", $.type, "=", $._expression, ";"),

    type_alias: ($) =>
      seq(optional($.attributes), optional("pub"), "type", $.identifier, optional($.type_parameters), "=", $.type, ";"),

    include_statement: ($) =>
      seq(optional("pub"), choice("include!", "include"), "(", $.string, ")", ";"),

    use_declaration: ($) => seq(optional("pub"), "use", $._path, ";"),

    _path: ($) => seq($.identifier, repeat(seq("::", $.identifier))),

    test_declaration: ($) =>
      seq(optional($.attributes), "test", $.string, $.block),

    block: ($) => seq("{", repeat($._statement), optional($._expression), "}"),

    _statement: ($) =>
      choice(
        $.let_statement,
        $.return_statement,
        $.break_statement,
        $.continue_statement,
        $.while_statement,
        $.for_statement,
        $.if_statement,
        $.match_statement,
        $.assignment_statement,
        $.expression_statement
      ),

    let_statement: ($) =>
      seq("let", optional("mut"), $.identifier, optional(seq(":", $.type)), optional(seq("=", $._expression)), ";"),

    return_statement: ($) => seq("return", optional($._expression), ";"),
    break_statement: ($) => seq("break", optional($._expression), ";"),
    continue_statement: ($) => seq("continue", ";"),

    while_statement: ($) => seq("while", $._expression, $.block),

    for_statement: ($) =>
      seq("for", $.identifier, "in", $._expression, $.block),

    if_statement: ($) =>
      seq("if", "let", $.pattern, "=", $._expression, $.block, optional(seq("else", $.block))),

    match_statement: ($) =>
      seq("match", $._expression, "{", repeat(seq($.pattern, "=>", choice($._expression, $.block), optional(","))), "}"),

    assignment_statement: ($) =>
      seq($._expression, choice("=", "+=", "-=", "*=", "/=", "%="), $._expression, ";"),

    expression_statement: ($) => seq($._expression, ";"),

    _expression: ($) =>
      choice(
        $.binary_expression,
        $.unary_expression,
        $.call_expression,
        $.method_call,
        $.field_access,
        $.index_expression,
        $.macro_call,
        $.array_expression,
        $.struct_expression,
        $.if_expression,
        $.macro_argument,
        $.identifier,
        $.number,
        $.string,
        $.boolean,
        $._literal,
        $.block,
        seq("(", $._expression, ")")
      ),

    binary_expression: ($) =>
      choice(
        ...[
          ["or", 1],
          ["||", 2],
          ["and", 3],
          ["&&", 4],
          ["==", 5],
          ["!=", 5],
          ["<", 6],
          [">", 6],
          ["<=", 6],
          [">=", 6],
          ["+", 7],
          ["-", 7],
          ["*", 8],
          ["/", 8],
          ["%", 8],
        ].map(([operator, precedence]) =>
          prec.left(precedence, seq($._expression, operator, $._expression))
        )
      ),

    unary_expression: ($) => prec(9, seq(choice("-", "!", "&", "*"), $._expression)),
    call_expression: ($) => seq($.identifier, "(", commaSep($._expression), ")"),
    method_call: ($) => seq($._expression, ".", $.identifier, "(", commaSep($._expression), ")"),
    field_access: ($) => seq($._expression, ".", $.identifier),
    index_expression: ($) => seq($._expression, "[", $._expression, "]"),
    macro_call: ($) => seq($.identifier, "!", "(", repeat(choice($._expression, $.string, '"', ",", ":", "=", ".", "&", "*", "[", "]", "{", "}")), ")"),
    macro_argument: ($) => seq(optional("@"), $.identifier, optional(seq("=", $._expression))),

    array_expression: ($) => seq("[", commaSep($._expression), optional(","), "]"),
    struct_expression: ($) => seq($.identifier, "{", commaSep(seq($.identifier, ":", $._expression)), optional(","), "}"),

    if_expression: ($) =>
      prec.right(seq("if", $._expression, $.block, optional(seq("else", choice($.block, $.if_expression))))),

    pattern: ($) => choice($.identifier, "_", $.number, $.string, seq("Some", "(", $.pattern, ")"), seq("Ok", "(", $.pattern, ")"), seq("Err", "(", $.pattern, ")")),

    _literal: ($) => choice($.number, $.string, $.boolean),

    type: ($) => choice($.primitive_type, $.generic_type, $.reference_type, seq("(", ")", "->", $.type)),

    primitive_type: ($) =>
      choice(
        "i8", "i16", "i32", "i64", "i128", "isize",
        "u8", "u16", "u32", "u64", "u128", "usize",
        "f32", "f64", "bool", "char", "str", "String", "()"
      ),

    generic_type: ($) => seq($.identifier, "<", commaSep($.type), ">"),
    reference_type: ($) => seq("&", optional("mut"), $.type),

    number: ($) => /[0-9][0-9_]*(\.[0-9_]+)?/,
    string: ($) => choice(/"[^"\\]*(\\.[^"\\]*)*"/, /'[^']*'/),
    boolean: ($) => choice("true", "false"),
    identifier: ($) => /[A-Za-z_][A-Za-z0-9_]*/,

    line_comment: ($) => token(seq("//", /.*/)),
    block_comment: ($) => token(seq("/*", /[^*]*\*+([^/*][^*]*\*+)*/, "/")),
  },
});

function commaSep(rule) {
  return optional(seq(rule, repeat(seq(",", rule)), optional(",")));
}
