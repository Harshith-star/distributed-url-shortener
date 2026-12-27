"""
Measure how many requests a limiter admits around a window boundary.

A fixed window admits up to twice its limit here; a sliding window must not.
Takes about one window. Run it when this machine's IP has made no anonymous
request to the target during the previous window:

  python performance/burst_accuracy.py http://localhost:8001
"""

import argparse
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import urlopen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("host")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--window", type=int, default=60)
    args = parser.parse_args()

    def hit(_=None) -> tuple[float, bool]:
        # Anonymous call: 401 means the limiter let it through.
        try:
            status = urlopen(f"{args.host}/api/v1/urls/").status
        except HTTPError as error:
            status = error.code
        if status not in (401, 429):
            raise SystemExit(f"Unexpected HTTP {status}")
        return time.monotonic(), status == 401

    with ThreadPoolExecutor(20) as pool:
        start = time.monotonic()
        results = [hit()]  # Opens the first window
        for offset in (-2, 0.5):  # Just before, then just after it would reset
            time.sleep(max(0, start + args.window + offset - time.monotonic()))
            results += pool.map(hit, range(args.limit))

    admitted = sorted(moment for moment, allowed in results if allowed)
    peak = max(
        sum(1 for other in admitted if moment <= other < moment + args.window)
        for moment in admitted
    )
    print(
        f"{args.host}: limit {args.limit}/{args.window}s, sent {len(results)}, "
        f"peak admitted in any {args.window}s: {peak} ({peak / args.limit:.0%} of limit)"
    )


if __name__ == "__main__":
    main()
