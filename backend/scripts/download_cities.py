"""Downloads the DB-IP City Lite database (https://db-ip.com, CC BY 4.0), about 120 MB.

Usage: python download_cities.py cities.mmdb

The Dockerfile runs this. The app works without the file, so if the download fails, this
prints a warning and leaves an empty file instead of stopping the build.
"""

import gzip
import shutil
import sys
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

URL = "https://download.db-ip.com/free/dbip-city-lite-{month:%Y-%m}.mmdb.gz"


def main() -> None:
    target = Path(sys.argv[1])
    this_month = datetime.now(UTC).replace(day=1)
    # A new month's file may not be out yet on the first days.
    for month in (this_month, this_month - timedelta(days=1)):
        url = URL.format(month=month)
        request = urllib.request.Request(url, headers={"User-Agent": "flightsearch/0.1"})
        try:
            with (
                urllib.request.urlopen(request, timeout=60) as response,
                gzip.open(response) as unpacked,
                target.open("wb") as file,
            ):
                shutil.copyfileobj(unpacked, file)
        except (OSError, EOFError) as exc:
            print(f"{url}: {exc}")
            continue
        print(f"Saved {url} ({target.stat().st_size / 1e6:.0f} MB)")
        return
    print("WARNING: no city database; the app will run without it.")
    target.write_bytes(b"")


if __name__ == "__main__":
    main()
