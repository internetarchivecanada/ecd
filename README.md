# Environmental Compliance Database, rebuilt

USAID's Environmental Compliance Database (ecd.usaid.gov) rebuilt from Wayback Machine captures by Wayback Machine Labs
at the Internet Archive. Live at https://wayback-labs.sf.archive.org/ecd/ (studio service `ecd`, port 8398).
Not a USAID website.

## What it has
- The catalogue: 16,666 environmental review documents (file number, activity title, start/end, approval date, bureau,
  fiscal year), parsed from the 312 bureau-and-year browse pages the Wayback Machine saved (newest Sept 2024).
- 2,428 of them with a saved file, plus 200 saved files no saved page lists, plus the side collections: FAA 118/119
  analyses (246), country regulatory frameworks (102), MDB Team reports to Congress (49), field review reports (43).
- Search of titles and file numbers, and of the text inside every saved file (OCR for scans).

## Rebuild
    python3 tools/harvest.py cdx      # capture list (to Apr 14, 2025; the site answered 503 from Apr 15)
    python3 tools/harvest.py browse   # newest saved copy of each browse page -> src/browse/
    python3 tools/harvest.py parse    # src/records.csv, files.csv, bureaus.csv
    python3 tools/build_db.py         # ecd.db
    python3 tools/files.py run        # on the studio: copy files from the Wayback Machine, read text, OCR, thumbnails
                                      # -> /Volumes/8tb-ext/data/ecd (files/, thumbs/, text.db)

`ecd.db` goes to `/opt/services/ecd/data/ecd.db` on the studio (not in git). Deploy code with
`ssh studioj sudo -n /opt/services/_scripts/deploy-tile plan|deploy ecd --expect <sha>`.
