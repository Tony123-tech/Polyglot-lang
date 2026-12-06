define i64 @fib(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = icmp slt i64 %v2, 2
  %v4 = zext i1 %v3 to i64
  %v5 = icmp ne i64 %v4, 0
  br i1 %v5, label %then1, label %else2
then1:
  %v6 = load i64, ptr %v1
  ret i64 %v6
else2:
  br label %merge3
merge3:
  %v7 = load i64, ptr %v1
  %v8 = sub i64 %v7, 1
  %v9 = call i64 @fib(i64 %v8)
  %v10 = load i64, ptr %v1
  %v11 = sub i64 %v10, 2
  %v12 = call i64 @fib(i64 %v11)
  %v13 = add i64 %v9, %v12
  ret i64 %v13
}
define i64 @main() {
  %v1 = call i64 @fib(i64 10)
  ret i64 %v1
}
