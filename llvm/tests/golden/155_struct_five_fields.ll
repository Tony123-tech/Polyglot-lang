%Five = type { i64, i64, i64, i64, i64 }
define i64 @main() {
  %v1 = alloca %Five
  %v2 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 1
  store i64 2, ptr %v3
  %v4 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 2
  store i64 3, ptr %v4
  %v5 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 3
  store i64 4, ptr %v5
  %v6 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 4
  store i64 5, ptr %v6
  %v7 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 0
  %v8 = load i64, ptr %v7
  %v9 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 1
  %v10 = load i64, ptr %v9
  %v11 = add i64 %v8, %v10
  %v12 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 2
  %v13 = load i64, ptr %v12
  %v14 = add i64 %v11, %v13
  %v15 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 3
  %v16 = load i64, ptr %v15
  %v17 = add i64 %v14, %v16
  %v18 = getelementptr inbounds %Five, ptr %v1, i32 0, i32 4
  %v19 = load i64, ptr %v18
  %v20 = add i64 %v17, %v19
  ret i64 %v20
}
