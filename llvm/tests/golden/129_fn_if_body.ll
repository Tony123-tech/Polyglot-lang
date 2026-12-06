define i64 @sign(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = icmp sgt i64 %v2, 0
  %v4 = zext i1 %v3 to i64
  %v5 = icmp ne i64 %v4, 0
  br i1 %v5, label %then1, label %else2
then1:
  ret i64 1
else2:
  ret i64 0
merge3:
  unreachable
}
define i64 @main() {
  %v1 = call i64 @sign(i64 3)
  %v2 = call i64 @sign(i64 0)
  %v3 = mul i64 %v2, 4
  %v4 = add i64 %v1, %v3
  ret i64 %v4
}
