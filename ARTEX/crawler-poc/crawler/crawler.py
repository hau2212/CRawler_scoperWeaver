
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

TARGET_URL = "http://127.0.0.1:5000"
OUTPUT_DIR = Path("results")

api_inventory = {}
requests_log = []
actions_log = []

target = urlsplit(TARGET_URL)


def capture_response(response):
    request = response.request
    parsed = urlsplit(request.url)

    # Only collect traffic from the local test lab.
    if parsed.netloc != target.netloc:
        return

    if parsed.scheme != target.scheme:
        return

    # Identify API-like traffic without an API list.
    content_type = response.headers.get("content-type", "")

    if request.resource_type not in ("xhr", "fetch"):
        if "application/json" not in content_type:
            return

    api_key = f"{request.method} {parsed.path}"

    record = {
        "method": request.method,
        "url": request.url,
        "path": parsed.path,
        "status_code": response.status,
        "resource_type": request.resource_type
    }

    requests_log.append(record)

    if api_key not in api_inventory:
        api_inventory[api_key] = record

        print(
            f"[API] {request.method} "
            f"{parsed.path} "
            f"-> {response.status}"
        )


def run_crawler():
    OUTPUT_DIR.mkdir(exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            proxy={
                "server": "http://127.0.0.1:8081"
            },
            args=["--proxy-bypass-list=<-loopback>"]
        )

        context = browser.new_context()

        page = context.new_page()

        page.on("response", capture_response)

        print("[START] Crawling local test lab")
        print(f"[TARGET] {TARGET_URL}")

        page.goto(TARGET_URL)

        # V1: buttons inside the controlled lab feature panel.
        buttons = page.locator(".features button")

        total_buttons = buttons.count()

        print(f"[DISCOVERY] Found {total_buttons} buttons")

        for index in range(total_buttons):
            button = buttons.nth(index)
            label = button.inner_text().strip()

            print(f"[ACTION] Click: {label}")

            try:
                with page.expect_response(
                    lambda r: (
                        urlsplit(r.url).netloc == target.netloc
                        and r.request.resource_type in ("xhr", "fetch")
                    ),
                    timeout=5000
                ):
                    button.click()

                actions_log.append({
                    "button": label,
                    "status": "completed"
                })

            except Exception as error:
                actions_log.append({
                    "button": label,
                    "status": "failed",
                    "error": str(error)
                })

                print(f"[ERROR] {label}: {error}")

        browser.close()

    result = {
        "target": TARGET_URL,
        "total_buttons": total_buttons,
        "completed_actions": sum(
            a["status"] == "completed"
            for a in actions_log
        ),
        "total_requests": len(requests_log),
        "unique_apis": len(api_inventory),
        "apis": list(api_inventory.values()),
        "actions": actions_log
    }

    output_file = OUTPUT_DIR / "api_inventory.json"

    output_file.write_text(
        json.dumps(result, indent=4),
        encoding="utf-8"
    )

    (OUTPUT_DIR / "requests.json").write_text(
        json.dumps(requests_log, indent=4),
        encoding="utf-8"
    )

    print("\n========== CRAWL SUMMARY ==========")
    print(f"Total buttons: {total_buttons}")
    print(f"Completed actions: {result['completed_actions']}")
    print(f"Total requests: {len(requests_log)}")
    print(f"Unique APIs: {len(api_inventory)}")
    print(f"Output: {output_file}")


if __name__ == "__main__":
    run_crawler()
