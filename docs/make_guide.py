"""Builds ui/guide.html (the in-app, offline guide) from docs/GUIDE.md.
Run after editing the guide:  py docs\\make_guide.py   (needs: py -m pip install markdown)"""
import os

import markdown

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "GUIDE.md"), encoding="utf-8").read()
md = markdown.Markdown(extensions=["toc", "tables", "sane_lists"], extension_configs={"toc": {"toc_depth": "2-2"}})
body = md.convert(src)
toc = md.toc
html = f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Money Bot: setup guide</title>
<style>
:root{{--bg:#070b14;--card:#0f1729;--line:rgba(148,163,184,.18);--text:#e8eefc;--muted:#a3afc9;--dim:#6b7796;--accent:#5ad1ff;--up:#2ee6a6;--gold:#ffc65c}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.65 "Inter","Segoe UI",system-ui,-apple-system,sans-serif}}
.wrap{{display:grid;grid-template-columns:250px minmax(0,1fr);gap:28px;max-width:1080px;margin:0 auto;padding:24px 20px 60px}}
nav{{position:sticky;top:16px;align-self:start;max-height:calc(100vh - 32px);overflow:auto;font-size:13.5px;
  background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px}}
nav ul{{list-style:none;margin:0;padding:0}} nav ul ul{{display:none}}
nav li{{margin:4px 0}} nav a{{color:var(--muted);text-decoration:none}} nav a:hover{{color:var(--text)}}
nav .brand{{font-weight:800;color:var(--text);margin-bottom:8px;display:block}}
h1{{font-size:30px;margin:0 0 4px;letter-spacing:-.01em}} h1+p em{{color:var(--dim);font-style:normal}}
h2{{font-size:21px;margin:34px 0 10px;padding-top:8px;border-top:1px solid var(--line)}}
h3{{font-size:16px;margin:22px 0 6px;color:var(--accent)}}
a{{color:var(--accent)}} strong{{color:#fff}}
code{{font-family:"Cascadia Mono",Consolas,monospace;font-size:13px;background:rgba(148,163,184,.14);padding:1px 6px;border-radius:6px}}
blockquote{{margin:16px 0;padding:12px 16px;border-left:3px solid var(--gold);background:rgba(255,198,92,.08);border-radius:0 12px 12px 0;color:var(--text)}}
blockquote p{{margin:0}}
hr{{display:none}} li{{margin:4px 0}} ol,ul{{padding-left:22px}}
@media (max-width:760px){{.wrap{{grid-template-columns:1fr}} nav{{position:static;max-height:none}}}}
</style></head><body><div class="wrap">
<nav><span class="brand">Money Bot guide</span>{toc}</nav>
<main>{body}</main></div></body></html>"""
open(os.path.join(HERE, "..", "ui", "guide.html"), "w", encoding="utf-8").write(html)
print("ui/guide.html written")
