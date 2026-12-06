define i64 @main() {
  %v1 = icmp sgt i64 3, 2
  %v2 = zext i1 %v1 to i64
  ret i64 %v2
}
