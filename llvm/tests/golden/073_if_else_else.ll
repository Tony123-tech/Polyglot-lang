define i64 @main() {
  %v1 = icmp slt i64 2, 1
  %v2 = zext i1 %v1 to i64
  %v3 = icmp ne i64 %v2, 0
  br i1 %v3, label %then1, label %else2
then1:
  ret i64 10
else2:
  ret i64 20
merge3:
  unreachable
}
