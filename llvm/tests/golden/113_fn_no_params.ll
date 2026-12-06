define i64 @seven() {
  ret i64 7
}
define i64 @main() {
  %v1 = call i64 @seven()
  ret i64 %v1
}
