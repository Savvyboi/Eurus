"""Make site/assets/img/og-card.png, the 1200 × 630 picture that link previews show (Open Graph / Twitter card;
eurus/prerender.py points to it), from the site's own colours, fonts and masthead:

    pip install playwright      # with its Chromium: python -m playwright install chromium
    python tools/og_card.py

Falls back to system Chrome or Edge in headless mode if Playwright is not installed. Run once; commit result."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "assets" / "img" / "og-card.png"


def card_html() -> str:
    masthead = (ROOT / "site" / "partials" / "masthead.html").read_text(encoding="utf-8")
    rose = re.search(r'<svg class="windrose".*?</svg>', masthead, re.S).group(0)
    css = (ROOT / "site" / "assets" / "css" / "eurus.css").as_uri()
    return f"""<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=EB+Garamond:ital,wght@0,500;1,400&family=IBM+Plex+Sans:wght@400;600;700&family=Noto+Serif:ital,wght@0,400;1,400&display=swap">
<link rel="stylesheet" href="{css}">
<style>
  html, body {{ margin: 0; width: 1200px; height: 630px; overflow: hidden; }}
  .masthead {{ position: absolute; inset: 0; border: 0; }}
  .windrose {{ right: 76px; top: 84px; width: 320px; height: 320px; opacity: .45; }}
  .card {{ position: absolute; left: 90px; top: 170px; right: 440px; }}
  .w {{ font: 500 118px/1 var(--display); letter-spacing: .32em; text-transform: uppercase; color: var(--text); }}
  .sub {{ font: italic 400 40px/1.25 var(--display); color: var(--text-2); margin-top: 22px; }}
  .what {{ font: 400 24px/1.45 var(--sans); color: var(--text-3); margin-top: 44px; }}
  .what b {{ color: var(--gilt-text); font-weight: 700; }}
  .rule {{ position: absolute; left: 90px; right: 90px; bottom: 56px; border-top: 1px solid var(--rule-2); }}
</style></head><body>
<div class="masthead">{rose}</div>
<div class="card">
  <div class="w">Eurus</div>
  <div class="sub">A chronicle of the Turkish state &amp; pro-gov press</div>
  <div class="what">Every day since 13 December 2026: headlines, <b>political framings</b> and a searchable,
  citable archive, in English, Turkish and Greek.</div>
</div>
<div class="rule"></div>
</body></html>"""


def _find_browser() -> str | None:
    for cand in (
        os.environ.get("CHROMIUM"),
        shutil.which("chrome"),
        shutil.which("chromium"),
        shutil.which("msedge"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ):
        if cand and Path(cand).exists():
            return str(cand)
    return None


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    page_file = OUT.with_suffix(".html")
    page_file.write_text(card_html(), encoding="utf-8")
    try:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
                page = browser.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=1)
                page.goto(page_file.as_uri(), wait_until="networkidle")
                page.evaluate("document.fonts.ready")
                page.screenshot(path=str(OUT))
                browser.close()
        except ImportError:
            exe = _find_browser()
            if not exe:
                raise RuntimeError("Neither playwright nor Chrome/Edge found to render og-card.png")
            subprocess.run(
                [
                    exe,
                    "--headless=new",
                    "--disable-gpu",
                    "--hide-scrollbars",
                    "--window-size=1200,630",
                    f"--screenshot={OUT}",
                    page_file.as_uri(),
                ],
                check=True,
            )
            # wait briefly for file flush if needed
            for _ in range(10):
                if OUT.exists() and OUT.stat().st_size > 10_000:
                    break
                time.sleep(0.2)
    finally:
        if page_file.exists():
            page_file.unlink()
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
