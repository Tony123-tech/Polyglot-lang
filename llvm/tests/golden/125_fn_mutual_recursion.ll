define i64 @is_even(i64 %arg0) {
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
  %v8 = call i64 @is_odd(i64 %v7)
  ret i64 %v8
}
define i64 @is_odd(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = icmp eq i64 %v2, 0
  %v4 = zext i1 %v3 to i64
  %v5 = icmp ne i64 %v4, 0
  br i1 %v5, label %then1, label %else2
then1:
  ret i64 0
else2:
  br label %merge3
merge3:
  %v6 = load i64, ptr %v1
  %v7 = sub i64 %v6, 1
  %v8 = call i64 @is_even(i64 %v7)
  ret i64 %v8
}
define i64 @main() {
  %v1 = call i64 @is_even(i64 10)
  %v2 = mul i64 %v1, 10
  %v3 = call i64 @is_odd(i64 10)
  %v4 = add i64 %v2, %v3
  ret i64 %v4
}
