define i64 @pick(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = icmp eq i64 %v2, 1
  %v4 = zext i1 %v3 to i64
  %v5 = icmp ne i64 %v4, 0
  br i1 %v5, label %then1, label %else2
then1:
  ret i64 1
else2:
  %v6 = load i64, ptr %v1
  %v7 = icmp eq i64 %v6, 2
  %v8 = zext i1 %v7 to i64
  %v9 = icmp ne i64 %v8, 0
  br i1 %v9, label %then4, label %else5
then4:
  ret i64 2
else5:
  ret i64 3
merge6:
  unreachable
merge3:
  unreachable
}
define i64 @main() {
  %v1 = call i64 @pick(i64 3)
  ret i64 %v1
}
