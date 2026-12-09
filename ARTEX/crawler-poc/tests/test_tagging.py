import json
from playwright.sync_api import sync_playwright

EXPECTED = {
    "role_tag": "admin",
    "account_tag": "admin01",
    "run_id": "poc-001"
}

results = []

with sync_playwright() as p:
    browser = p.chromium.launch(
        headless=True,
        proxy={"server": "http://127.0.0.1:8081"},
        args=["--proxy-bypass-list=<-loopback>"]
    )

    page = browser.new_page()
    page.goto("http://127.0.0.1:5000")

    buttons = page.locator(".features button")

    for i in range(buttons.count()):
        button = buttons.nth(i)
        label = button.inner_text().strip()

        try:
            with page.expect_response(
                lambda r: (
                    r.url.startswith(
                        "http://127.0.0.1:5000/api/"
                    )
                    and r.request.resource_type == "fetch"
                ),
                timeout=5000
            ) as response_info:
                button.click()

            response = response_info.value
            data = response.json()

            valid = (
                response.status == 200
                and all(
                    data.get(k) == v
                    for k, v in EXPECTED.items()
                )
            )

            results.append({
                "button": label,
                "url": response.url,
                "status_code": response.status,
                "received_tags": {
                    k: data.get(k) for k in EXPECTED
                },
                "tag_valid": valid
            })

            print(
                f"[{'PASS' if valid else 'FAIL'}] "
                f"{label}"
            )

        except Exception as error:
            results.append({
                "button": label,
                "tag_valid": False,
                "error": str(error)
            })

            print(f"[FAIL] {label}: {error}")

    browser.close()

total = len(results)
valid = sum(r["tag_valid"] for r in results)

report = {
    "total_tested": total,
    "valid_tags": valid,
    "invalid_tags": total - valid,
    "tagging_accuracy": (
        valid / total * 100 if total else 0
    ),
    "results": results
}

with open("results/tag_validation.json", "w") as f:
    json.dump(report, f, indent=4)

print("\n========== TAG VALIDATION ==========")
print(f"Total tested: {total}")
print(f"Valid tags: {valid}")
print(f"Invalid tags: {total - valid}")
print(f"Tagging accuracy: {report['tagging_accuracy']:.2f}%")

assert total == 10 and valid == 10
