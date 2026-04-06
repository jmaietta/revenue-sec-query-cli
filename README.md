# revenue_ceorater

Pull annual issuer revenue from the SEC `companyfacts` API using either issuer CIKs or a ticker-only list.

## What It Does

The script:

- reads `Ticker`, `Company Name`, and `Issuer CIK`
- or reads a one-column ticker list and resolves issuer CIKs from the SEC ticker map
- queries `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`
- selects the best matching annual revenue fact for a target fiscal year
- writes an auditable output CSV with the chosen concept, form, filing date, and status

## Files

- `pull_sec_annual_revenue.py`: dependency-free Python CLI
- `.gitignore`: excludes local Python cache files and generated CSV output
- `LICENSE`: MIT license

## Default Input

`C:\Users\jmaie\OneDrive\Desktop\Misc\CEO Identity-Grid view.csv`

Required columns:

- `Ticker`
- `Company Name` optional if `Issuer CIK` is present
- `Issuer CIK` optional if input is ticker-only

Ticker-only input is also supported as plain text or CSV with a single `Ticker` column.

## Default Output

`.\fy2025_revenue_output.csv`

## Usage

Run against the default file for fiscal year 2025:

```powershell
python .\pull_sec_annual_revenue.py --user-agent "Your Name your.email@example.com"
```

Test a smaller sample first:

```powershell
python .\pull_sec_annual_revenue.py --limit 10 --user-agent "Your Name your.email@example.com"
```

Write to a custom output file:

```powershell
python .\pull_sec_annual_revenue.py --output .\fy2025_revenue_sample.csv --user-agent "Your Name your.email@example.com"
```

## Notes

- The script uses `Issuer CIK`, not CEO CIK.
- The target year is fiscal year 2025. For many issuers, that appears in a 10-K filed during 2026.
- Revenue tagging is not fully standardized across issuers, so the script checks common SEC revenue concepts first and then uses a narrower heuristic fallback.
- The SEC expects a descriptive `User-Agent` that includes contact information.
- The script rate-limits requests by default to `5` per second and retries transient failures.
