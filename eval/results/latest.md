# Coding-task eval

- Embedder: `fastembed`
- Suite hits: 10/10
- Baseline hits: 9/10
- Suite tokens: 16472
- Baseline tokens: 288739
- Suite time: 2396.2 ms
- Baseline time: 396.7 ms
- Suite grep fallbacks: 0
- Stale misses before ensure: 3
- Stale recovered after ensure: 3

| Task                 | Kind                | Suite hit | Baseline hit | Suite tokens | Baseline tokens | Suite edit |
| :------------------- | :------------------ | :-------- | :----------- | -----------: | --------------: | :--------- |
| `ms-find-escape`     | find_symbol         | yes       | yes          |         1562 |            4294 | n/a        |
| `ms-call-path`       | call_path           | yes       | yes          |         1288 |            8608 | n/a        |
| `ms-failing-test`    | failing_test        | yes       | yes          |         3592 |           10732 | yes        |
| `ms-change-callers`  | change_with_callers | yes       | yes          |         1829 |            6424 | yes        |
| `ms-api-lookup`      | api_lookup          | yes       | yes          |          592 |           89308 | yes        |
| `ufo-find-parseurl`  | find_symbol         | yes       | yes          |         1413 |           29491 | n/a        |
| `ufo-call-path`      | call_path           | yes       | yes          |         1529 |           29491 | n/a        |
| `ufo-change-callers` | change_with_callers | yes       | no           |         1587 |               0 | yes        |
| `mux-find-router`    | find_symbol         | yes       | yes          |         1766 |           48184 | n/a        |
| `mux-call-path`      | call_path           | yes       | yes          |         1314 |           62207 | n/a        |
