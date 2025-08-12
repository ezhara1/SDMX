# SDMX Vector Extractor (Statistics Canada)

This tool extracts StatCan SDMX vector IDs from StatCan product (table) IDs and can optionally fetch the time series for each vector.

References: https://www.statcan.gc.ca/en/developers/sdmx/user-guide

## How it works
- Maps product IDs (e.g., `17100005`) to StatCan dataflows (`DF_17100005`).
- Reads the dataset structure to infer series dimensions.
- Calls the SDMX Data (cube) endpoint with a wildcard key to enumerate series and parse `VECTOR_ID`.
  - Endpoint: `https://www150.statcan.gc.ca/t1/wds/sdmx/statcan/rest/data/DF_<PRODUCT_ID>/<key>`
  - Params supported: `startPeriod`, `endPeriod`, `firstNObservations`, `lastNObservations`.
  - Accept: `application/vnd.sdmx.data+json;version=1.0.0-wd`.
- Optionally calls the SDMX Vector endpoint per vector to fetch observations.
  - Endpoint: `https://www150.statcan.gc.ca/t1/wds/sdmx/statcan/rest/vector/v<VECTOR_ID>`

## Install
```bash
python -m pip install -r requirements.txt --user
```

## Usage
```bash
# List vectors for a product ID (prints CSV lines: product_id,vector_id)
python sdmx_vectors.py 17100005 --last 1

# Multiple products
python sdmx_vectors.py 17100005 18100002 --last 1 --out vectors.csv

# Limit date range
python sdmx_vectors.py 18100002 --start 2018-01 --end 2018-05

# Fetch series data for each vector as JSONL
python sdmx_vectors.py 17100005 --last 1 --fetch-data --data-out data.jsonl
```

Notes:
- Product IDs can be specified as digits (e.g., `17100005`) or `DF_17100005`.
- If series dimension count cannot be detected, the tool falls back to 3 dimensions.
- Date formats follow ISO 8601 per StatCan SDMX (e.g., `YYYY`, `YYYY-MM`, `YYYY-MM-DD`).

## Output
- Standard output: CSV lines `product_id,vector_id`.
- `--out` writes a CSV `product_id,vector_id` file.
- With `--fetch-data`, `--data-out` is required; appends JSON lines objects `{product_id, vector_id, data}`.

## Example (from guide)
- Vector example: `https://www150.statcan.gc.ca/t1/wds/sdmx/statcan/rest/vector/v466670`
- Data cube example: `https://www150.statcan.gc.ca/t1/wds/sdmx/statcan/rest/data/DF_17100005/1.1.1`
