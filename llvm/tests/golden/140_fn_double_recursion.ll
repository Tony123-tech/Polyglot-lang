define i64 @tree(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = icmp eq i64 %v2, 0
  %v4 = zext i1 %v3 to i64
  %v5 = icmp ne i64 %v4, 0
  br i1 %v5, label %then1, label %else2
then1:
  ret i64 1
else2:
  br label %merge3
merge3:
  %v6 = load i64, ptr %v1
  %v7 = sub i64 %v6, 1
  %v8 = call i64 @tree(i64 %v7)
  %v9 = load i64, ptr %v1
  %v10 = sub i64 %v9, 1
  %v11 = call i64 @tree(i64 %v10)
  %v12 = add i64 %v8, %v11
  ret i64 %v12
}
define i64 @main() {
  %v1 = call i64 @tree(i64 3)
  ret i64 %v1
}
