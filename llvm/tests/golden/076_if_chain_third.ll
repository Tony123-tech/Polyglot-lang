define i64 @main() {
  %v1 = alloca i64
  store i64 3, ptr %v1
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
  %v10 = load i64, ptr %v1
  %v11 = icmp eq i64 %v10, 3
  %v12 = zext i1 %v11 to i64
  %v13 = icmp ne i64 %v12, 0
  br i1 %v13, label %then7, label %else8
then7:
  ret i64 33
else8:
  ret i64 4
merge9:
  unreachable
merge6:
  unreachable
merge3:
  unreachable
}
