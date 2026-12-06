%Triple = type { i64, i64, i64 }
define i64 @main() {
  %v1 = alloca %Triple
  %v2 = getelementptr inbounds %Triple, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = getelementptr inbounds %Triple, ptr %v1, i32 0, i32 1
  store i64 2, ptr %v3
  %v4 = getelementptr inbounds %Triple, ptr %v1, i32 0, i32 2
  store i64 3, ptr %v4
  %v5 = getelementptr inbounds %Triple, ptr %v1, i32 0, i32 0
  %v6 = load i64, ptr %v5
  %v7 = getelementptr inbounds %Triple, ptr %v1, i32 0, i32 1
  %v8 = load i64, ptr %v7
  %v9 = add i64 %v6, %v8
  %v10 = getelementptr inbounds %Triple, ptr %v1, i32 0, i32 2
  %v11 = load i64, ptr %v10
  %v12 = add i64 %v9, %v11
  ret i64 %v12
}
