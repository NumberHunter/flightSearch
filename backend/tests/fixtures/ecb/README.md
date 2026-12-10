# European Central Bank reference rates

`eurofxref-daily.xml` is a live capture of
<https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml>, taken on 2026-12-07.
Its rates are dated 2026-12-04, the last working day before the capture.

- One `<Cube time="YYYY-MM-DD">` holds a `<Cube currency=".." rate=".."/>` for each of
  the 29 currencies. Each rate is the number of units one euro buys (GBP 0.83413).
- The ECB updates the file once per working day, around 16:00 CET. No key, cookies or
  headers are needed.
- `parse_ecb_daily` adds two pegged currencies the ECB doesn't publish: BAM (1.95583
  per euro) and AED (3.6725 per US dollar).
- Wizz Air currencies with no rate here: ALL, GEL, MDL, MKD and RSD.

Used by `tests/test_exchange_rates.py`.
