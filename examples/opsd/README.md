# 三块购电总表与 24 块辅助电表 / Three grid meters and 24 auxiliary meters

[打开工作台 / Explore the data](https://yzc0219.github.io/industrial_energy_analysis/opsd/) · [回测与归因 / Backtest and evidence](../../docs/opsd-models.md) · [原四周基准 / Original baseline](../../docs/opsd-meter-replay.md)

来源 / Source · Open Power System Data. 2020. [Data Package Household Data, version 2020-04-15](https://data.open-power-system-data.org/household_data/2020-04-15/). [DOI 10.25832/household_data/2020-04-15](https://doi.org/10.25832/household_data/2020-04-15). [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [下载记录 / Download record](../../experiments/bigdata_benchmark/data/provenance.json).

能迹从已发布的分钟累计读数中选取三块工业购电总表，按 UTC 汇总到小时和天。只统计从电网购入的电量。光伏自用、储能和设备分表不叠加。工作台直接读取 [grid_import_utc.csv](grid_import_utc.csv)，不需要原始大文件。

EnergyTrace selected three cumulative industrial grid import meters from the minute file and aggregated differences into UTC hours and days. This measures grid imports. On-site generation, storage and equipment submeters are excluded. The app reads the compact CSV directly.

| 字段 / Field | 说明 / Definition |
|---|---|
| `meter`, `date_utc` | 每块表每天一行。One row per UTC date and meter, from `DE_KN_industrial1_grid_import` through `DE_KN_industrial3_grid_import`. |
| `missing_intervals`, `counter_drops`, `spikes` | 缺读、倒退、突增的分钟区间数。Counts of intervals with missing endpoints, negative differences or increases above 50 kWh per minute. |
| `reconciled` | 上述计数均为零，且 24 小时之和等于午夜表差。All checks pass and the hourly sum matches the change between midnight readings. |
| `daily_kwh`, `h00_kwh` … `h23_kwh` | 日购电量与逐小时购电量。Daily and hourly energy in kWh. Excluded days have empty cells. Measured zeros stay zero. |
| `h00_estimated` … `h23_estimated` | 每小时涉及来源插补的分钟区间数。A minute interval counts once if either endpoint was marked as interpolated for that meter by OPSD. |

## 同厂分表 / Related meters

[context_hourly_wh.csv](context_hourly_wh.csv) 由能迹从同一份 OPSD 分钟文件汇总。每行是一块辅助表在一个 UTC 日的记录，工厂 1 有 2 块光伏表，工厂 2 有 3 块光伏及储能表，工厂 3 有 19 块区域、设备及光伏表。辅助表只用于解释变化，不作预测特征，也不累加到购电量里。

EnergyTrace aggregated 24 auxiliary channels from the same minute file. These support comparisons only. They are excluded from the forecasting inputs and grid totals. The 13,923 complete meter-days include 265 with upstream estimates. Meter comparisons reject those dates.

- `site`、`date_utc`、`channel` 唯一定位一条记录，原列名为 `DE_KN_{site}_{channel}`。These fields identify the original channel and UTC date.
- `h00_wh` … `h23_wh` 为 24 个小时的整数瓦时，除以 1,000 得 kWh。Values are integer Wh. Divide by 1,000 to obtain kWh.
- `estimated_intervals` 是读数端点涉及插补的分钟区间总数。只保留通过总表相同完整性检查的日期。未收录的日期不作零处理。This counts one-minute intervals with an estimated endpoint. Excluded days remain absent.

## 逐时参考价 / Hourly reference rates

[移峰试算与实测复核 / Shift scenarios and checks](../../docs/opsd-shift.md) · [reference_hourly_cny.csv](reference_hourly_cny.csv)

Open Power System Data. 2020. [Data Package Time series, version 2020-10-06](https://doi.org/10.25832/time_series/2020-10-06). Primary data from ENTSO-E Transparency. [Source fields and attribution](https://data.open-power-system-data.org/time_series/2020-10-06/).

能迹将 `AT_price_day_ahead` 的奥地利日前报价按 UTC 小时对齐德国电表。电表所在时段缺少 `DE_LU_price_day_ahead` 报价。按 `max(0.02, EUR/MWh ÷ 1000 + 0.10) × 7.80` 换算为元/kWh。这个情景沿用已有费用表的加价、下限和汇率假设，逐小时换算，独立于按日均价计算的历史报表。685 个自然日中有 683 天报价齐全，缺失小时留空。

The 685 UTC dates match the meter calendar. The reference rates use Austrian day-ahead quotes, the existing illustrative adder, floor and conversion rate. The 24 columns `h00_cny_kwh` to `h23_cny_kwh` hold four-decimal hourly prices. Two days have missing quotes, left blank. The existing daily ledger still applies the conversion to daily means. These prices are a comparison scenario. The actual factory tariff is unknown.

- [原始逐时文件 / Source CSV](https://data.open-power-system-data.org/time_series/2020-10-06/time_series_60min_singleindex.csv) SHA-256 · `6a7f2bc571314cbf9c321cc03437691cd4be95c3a6f075e60ff99e8035c704c8`
- 派生价格 / Derived reference CSV SHA-256 · `4e4bf17cd9f6bdc54a9667adf77fb6be87434f00dc1c3b2e0a301434d4d1add3`

```powershell
python -m tools.opsd_tariffs --input experiments/bigdata_benchmark/data/time_series_60min_singleindex.csv --output tmp/opsd-01/reference_hourly_cny.csv
Get-FileHash -Algorithm SHA256 tmp/opsd-01/reference_hourly_cny.csv
```

## 从原始读数重算 / Rebuild from source

只在重算时需要[原始分钟文件](https://data.open-power-system-data.org/household_data/2020-04-15/household_data_1min_singleindex.csv)。将它放到 `bigdata_benchmark/data/`，也可用 `--input` 指定其他位置。在仓库根目录运行，选择不存在的输出文件。

To rebuild, put the original `household_data_1min_singleindex.csv` in `bigdata_benchmark/data/` or supply its location with `--input`. Use a new output file. Run from the repository root.

```powershell
python -m tools.opsd_meter_audit --output tmp/opsd-01/meters.csv
python -m tools.opsd_context_audit --output tmp/opsd-01/channels.csv
Get-FileHash -Algorithm SHA256 tmp/opsd-01/meters.csv, tmp/opsd-01/channels.csv
```

- 原文件 / Source SHA-256 · `4f460aa6f43916d602672571926336b08ff6e48a92230bbd922999c844a74d2e`
- 小时汇总 / Derived CSV SHA-256 (UTF-8, LF) · `8d58ee7d95a8a74ef6cb33d6130f220557b7ffe57199727945f89304b1bb4156`
- 辅助表 / Channel CSV SHA-256 (UTF-8, LF) · `1fc3090ce5d6deeb13da28af190349d099575f88ffcb1e16932432b1912a125a`

[工作台读取层](../../apps/opsd.py)会校验文件内容。购电总表不可用时，页面提示重试。若只有辅助文件不可用，保留购电回测，暂停分表判断。Missing grid data triggers a retry. A missing or invalid auxiliary file disables meter leads while grid forecasts remain available.

## UTC weather

[多日核验 / Multi-day reviews](../../docs/opsd-periods.md) · [konstanz_weather_utc.csv](konstanz_weather_utc.csv) · [原始请求 / Source request](https://archive-api.open-meteo.com/v1/archive?latitude=47.66&longitude=9.18&start_date=2015-11-28&end_date=2017-10-12&daily=temperature_2m_mean&timezone=GMT&models=era5)

来源 / Attribution · [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) · ERA5 · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [使用条款 / Terms](https://open-meteo.com/en/terms). Contains modified Copernicus Climate Change Service information (2015–2017). Neither the European Commission nor ECMWF is responsible for any use of the information.

按康斯坦茨市区坐标 47.66°N、9.18°E 查询，返回网格 47.75°N、9.25°E。使用 GMT 日界线，取 2015-11-28 至 2017-10-12 的 685 个日均 2 米气温。把响应中的 `daily.time` 和 `daily.temperature_2m_mean` 对齐写成两列 `date_utc,mean_temp_c`，单位 °C，UTF-8、LF 换行。这个网格表示区域天气。只用于公开回放，现场任务另填生产记录和当地温度。原有按柏林当地日汇总的天气数据保持原样。

The Konstanz request at 47.66°N, 9.18°E returned the grid at 47.75°N, 9.25°E. The file pairs `daily.time` and `daily.temperature_2m_mean` from the response as `date_utc,mean_temp_c` in UTF-8 with LF endings. It covers 685 daily means at 2 m in °C from 2015-11-28 to 2017-10-12 inclusive, at UTC day boundaries. This regional estimate is used only in public historical comparisons. The field workflow uses supplied site records. The separate Berlin-local daily weather table is unchanged.

SHA-256 · `821d3f7a0d28765d4d9b77d035120faced0578a0a8eaac27a3fb69748961b10b`
