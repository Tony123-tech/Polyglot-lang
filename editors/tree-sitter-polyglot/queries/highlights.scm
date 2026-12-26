; Keywords
[
  "fn" "pub" "let" "mut" "return" "if" "else" "while" "for" "in"
  "match" "struct" "enum" "impl" "const" "type" "use" "include"
  "include!" "test" "break" "continue" "true" "false"
] @keyword

(attribute (identifier) @attribute)
(function_declaration name: (identifier) @function)
(call_expression (identifier) @function.call)
(struct_declaration name: (identifier) @type)
(enum_declaration name: (identifier) @type)
(type_alias name: (identifier) @type)
(generic_type (identifier) @type)
(primitive_type) @type.builtin
(string) @string
(number) @number
(line_comment) @comment
(block_comment) @comment
