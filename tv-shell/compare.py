import sys, base64, io, subprocess, time, json
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright
srv = subprocess.Popen([sys.executable, '-m', 'http.server', '8765', '-d', 'page'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1)
modes = sys.argv[1:] or ['idle', 'listening', 'listenSpin', 'thinking', 'responding']
T = 10.3
res = {}
try:
  with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    for m in modes:
      imgs = {}
      for r in ['1', '0']:
        pg = b.new_page(viewport={"width": 960, "height": 540}, device_scale_factor=2)
        errs = []
        pg.on("console", lambda msg: errs.append(msg.text) if 'ERROR' in msg.text else None)
        pg.goto(f"http://localhost:8765/index.html?ref={r}&mode={m}&freeze={T}")
        pg.wait_for_function("window.HEARTH_DONE === true", timeout=120000)
        url = pg.evaluate("document.getElementById('gl').toDataURL('image/png')")
        im = Image.open(io.BytesIO(base64.b64decode(url.split(',')[1]))).convert('RGB')
        imgs['ref' if r == '1' else 'light'] = im
        if errs: print(m, r, errs[:3])
        pg.close()
      a = np.asarray(imgs['ref'], dtype=np.float32); c = np.asarray(imgs['light'], dtype=np.float32)
      mse = ((a - c) ** 2).mean(); psnr = 10 * np.log10(255**2 / max(mse, 1e-9))
      # the region around her, where the differences matter
      r0, r1, x0, x1 = 20, 820, 260, 1660
      ys, xs = slice(r0, r1), slice(x0, x1)
      mseR = ((a[ys, xs] - c[ys, xs]) ** 2).mean(); psnrR = 10 * np.log10(255**2 / max(mseR, 1e-9))
      res[m] = {'psnr_full': round(float(psnr), 1), 'psnr_her': round(float(psnrR), 1), 'max_diff': int(np.abs(a - c).max())}
      both = Image.new('RGB', (1920, 2160)); both.paste(imgs['ref'], (0, 0)); both.paste(imgs['light'], (0, 1080))
      both.save(f'cmp_{m}.png')
      crop = Image.new('RGB', (1400, 1600)); crop.paste(imgs['ref'].crop((x0, r0, x1, r1)), (0, 0)); crop.paste(imgs['light'].crop((x0, r0, x1, r1)), (0, 800))
      crop.save(f'crop_{m}.png')
    b.close()
finally:
  srv.terminate()
print(json.dumps(res, indent=1))
