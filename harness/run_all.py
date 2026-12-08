"""Run StockFlow correctness checks and fail on any error."""
import subprocess
import sys
import time
import httpx

def main():
    for url in ("http://api1:8000/health", "http://api2:8000/health"):
        for attempt in range(60):
            try:
                if httpx.get(url, timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError(f"Service unavailable: {url}")

    checks = [
        ["-m", "pytest", "tests/", "-v"],
        ["-m", "harness.verify"],
        ["-m", "harness.journal_verify"],
        ["-m", "harness.model_check"],
    ]

    for args in checks:
        print("\nRUNNING:", " ".join(args), flush=True)
        subprocess.run([sys.executable, *args], check=True)

    print("\nALL VERIFICATION CHECKS PASSED", flush=True)

if __name__ == "__main__":
    main()
