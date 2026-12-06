define i64 @main() {
  %v1 = icmp sle i64 2, 2
  %v2 = zext i1 %v1 to i64
  ret i64 %v2
}
