define i64 @main() {
  %v1 = icmp slt i64 2, 1
  %v2 = zext i1 %v1 to i64
  ret i64 %v2
}
