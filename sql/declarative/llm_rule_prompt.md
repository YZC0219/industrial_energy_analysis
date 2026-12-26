# 交给模型的清洗规则

下面这段是方案三的输入。模型只允许返回 SQL，不能返回 Python。审定后可以执行的语句是 `energy_clean_duckdb.sql`；它已经按 `src/clean_data.py` 的当前口径对过 `data/raw_energy_data.csv`。不要另做一套规则。

```text
你是数据工程师。请只输出一份 DuckDB SQL，不要解释，不要 Python。

输入文件 data/raw_energy_data.csv，全部按字符串读取。它是制造企业能耗明细，不是行情或饮品数据。列：
record_date, workshop_code, workshop_name, energy_code, energy_name,
consumption, unit, unit_price, cost, output_qty, output_unit,
avg_temperature, record_status, data_source, updated_at。

脏数据包括：日期混用 YYYY-MM-DD、YYYY/MM/DD、YYYY.MM.DD、YYYY年MM月DD日和带时分秒；
车间名和能源名有简称、错别字；能源编码可能缺失；单位写法不统一；
消耗量、单价、产量有空值；单价有 0；消耗量有负数；消耗量有放大数倍的离群；
同一日期×车间×能源有重复行；费用和消耗量×单价可能对不上。

按这个顺序写 SQL：
1. 去掉全角空格、BOM、零宽空格和首尾空白，空串当空。
2. 只接受上面列出的日期格式，解析失败的行剔除。
3. 编码落在 W01–W08、E01–E06 就保留，否则用名称别名回填。编码和名称都对不上的行剔除。
4. 单位改成 E01=kWh，E02=m³，E03=t，E04=m³，E05=m³，E06=kg。
5. 业务键 record_date × workshop_code × energy_code 只留 updated_at 最新的一行。时间相同留文件里更早的一行。缺时间不能赢过有时间的行。
6. 按车间×能源，用线性分位数算 Q1、Q3。消耗量大于 Q3+3×(Q3-Q1) 的格子置空，不删行。
7. 剩余的负消耗量取绝对值。
8. 消耗量先按车间×能源×年月的中位数填，还空再用车间×能源的中位数。第二轮中位数要包含第一轮已经填上的值。
9. 单价小于等于 0 的先置空，再按能源×年月中位数填，还空再用能源中位数。同样，第二轮包含第一轮填上的值。
10. 费用先按消耗量×单价四舍五入到分。原费用为空，或相对偏差大于 5%，就改成这个值。消耗量为 0 时不算相对偏差。
11. 产量按日期×车间取中位数，单位取该组文件顺序第一行。产量为空的行不参与，也不要插补产量。
12. 日期维表至少覆盖 2024-01-01 到 2025-12-31，并标出项目里已有的法定节假日。周一=1。

舍入与 pandas/NumPy 一致：放大后取最近整数，恰好 .5 时向偶数。
中位数和分位数跳过空值，线性插值，位置是 (n-1)×q。
输出 clean_energy.csv、clean_production.csv、dim_calendar.csv。
```
