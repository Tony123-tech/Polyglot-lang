define i64 @eight() {
  ret i64 8
}
define i64 @main() {
  %v1 = call i64 @eight()
  ret i64 %v1
}
