import asyncio, hashlib, os, shutil, time
from pathlib import Path

async def capture(url: str, output: Path, timeout_ms: int = 20000) -> dict:
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        from playwright.async_api import async_playwright
    except Exception as e:
        return {'ok':False,'error':f'PLAYWRIGHT_UNAVAILABLE: {e}'}
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, executable_path=shutil.which('chromium') or None)
            page = await browser.new_page(viewport={'width':1440,'height':1000}, device_scale_factor=1)
            await page.goto(url, wait_until='networkidle', timeout=timeout_ms)
            await page.screenshot(path=str(output), full_page=True)
            await browser.close()
        raw=output.read_bytes(); return {'ok':True,'path':str(output),'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'captured_at':time.time()}
    except Exception as e:
        return {'ok':False,'error':str(e)}
