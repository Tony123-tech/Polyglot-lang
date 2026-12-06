define i64 @main() {
  %v1 = icmp ne i64 1, 1
  %v2 = zext i1 %v1 to i64
  ret i64 %v2
}
