"""Headless smoke test of the web console against a running stack.

Logs in as a seeded user, opens every console page, and fails on uncaught page errors, console errors,
failed API calls (other than expected 403s for the role) or a rendered error banner.

    python tests/e2e/smoke_console.py [--base http://127.0.0.1:3000] [--chrome /usr/bin/google-chrome] [--shots DIR]

Requires the `playwright` package (a system Chrome is used; no browser download needed).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
PAGES = ["/dashboard", "/operations", "/approvals", "/recovery", "/intents", "/exposure", "/agents", "/policies", "/twin",
         "/simulate", "/graph", "/connectors", "/incidents", "/ledger", "/settings", "/team", "/billing", "/developers",
         "/onboarding"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3000")
    ap.add_argument("--chrome", default="/usr/bin/google-chrome")
    ap.add_argument("--email", default="owner@acme.example.com")
    ap.add_argument("--shots")
    a = ap.parse_args()
    password = json.loads((ROOT / ".secrets/demo_credentials.json").read_text())["password"]
    failures: list[str] = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=a.chrome, headless=True, args=["--no-sandbox"])
        page = b.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.url}")
                if "/api/" in r.url and r.status >= 400 and r.status != 403 else None)
        page.goto(f"{a.base}/login")
        page.fill("input[autocomplete=username]", a.email)
        page.fill("input[type=password]", password)
        page.click("button:has-text('Sign in')")
        page.wait_for_url("**/dashboard", timeout=15000)
        dynamic: list[str] = []
        for path in PAGES:
            errors.clear()
            page.goto(f"{a.base}{path}")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(400)
            banner = page.locator(".bg-rose-50.text-rose-800").all_inner_texts()
            if banner:
                errors.append(f"error banner: {banner}")
            if a.shots:
                Path(a.shots).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=f"{a.shots}/{path.strip('/').replace('/', '_')}.png", full_page=True)
            if path in ("/operations", "/approvals", "/agents", "/incidents", "/intents", "/policies"):
                link = page.locator("table a").first
                if link.count():
                    dynamic.append(link.get_attribute("href") or "")
            status = "ok" if not errors else "FAIL"
            print(f"{status:4s} {path}")
            failures += [f"{path}: {e}" for e in errors]
        for path in [d for d in dynamic if d]:
            errors.clear()
            page.goto(f"{a.base}{path}")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(400)
            if a.shots:
                page.screenshot(path=f"{a.shots}/{path.strip('/').split('/')[0]}_detail.png", full_page=True)
            print(f"{'ok' if not errors else 'FAIL':4s} {path}")
            failures += [f"{path}: {e}" for e in errors]
        b.close()
    for f in failures:
        print(f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
