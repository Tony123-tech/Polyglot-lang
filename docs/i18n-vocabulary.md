# Translation vocabulary

This table keeps diagnostic terms consistent across the catalogs in `i18n/`.
Use these words when you add or edit a translated message.

| English | 繁體中文 | 简体中文 | 日本語 |
| --- | --- | --- | --- |
| type mismatch | 型別不符 | 类型不匹配 | 型の不一致 |
| termination could not be proved | 無法證明會終止 | 无法证明会终止 | 終了を証明できない |
| translation error | 翻譯錯誤 | 翻译错误 | 変換エラー |
| generated Rust failed to compile | 產生的 Rust 編譯失敗 | 生成的 Rust 编译失败 | 生成された Rust のコンパイル失敗 |
| schema version | 結構版本 | 模式版本 | スキーマ版 |
| backend | 後端 | 后端 | バックエンド |
| diagnostic | 診斷 | 诊断 | 診断 |

`tools/i18n_coverage.py` reports missing keys for each catalog.
Run `python3 tools/i18n_coverage.py --check` before a release.
