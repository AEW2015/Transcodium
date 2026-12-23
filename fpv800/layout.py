"""Keep the exported measurement report offline and add shortcuts to the interactive views."""
import re
from pathlib import Path
def layout(page):
    page=re.sub(r'<script\b[^>]*>.*?</script\s*>','',page,flags=re.S|re.I)
    page=page.replace('<title>Notebook</title>','<title>Transcodium · CertusPro-NX AV1 at 800 kb/s</title>')
    if 'id="fpvnav"' in page:return page
    css="""<style>
body.jp-Notebook{max-width:1280px;margin:auto;padding:12px 18px 48px}body .jp-RenderedHTMLCommon{line-height:1.6}
body .jp-RenderedHTMLCommon p{max-width:98ch}body .jp-RenderedHTMLCommon h2{border-top:1px solid #b2c7d5;padding-top:20px}
#fpvnav{padding:15px 22px;background:#091523;color:#59e6c2;font:600 14px system-ui;display:flex;align-items:center;gap:20px;flex-wrap:wrap;border-radius:10px;margin:8px 0 18px}
#fpvnav a{color:#eff6ff;text-decoration:none}#fpvnav a:hover{text-decoration:underline}#fpvnav b{margin-right:auto}
</style>"""
    nav="""<nav id="fpvnav"><b>TRANSCODIUM &nbsp; / &nbsp; CERTUSPRO-NX</b>
<a href="#Board-measurements">Board</a><a href="#Controlled-retest-of-360p-and-480p">Retest</a><a href="#Camera-and-visual-checks">Camera</a>
<a href="radar.html">Radars</a><a href="frames.html">Frames</a><a href="architecture.pdf">Diagram</a><a href="board-comparison.mp4">Video</a></nav>"""
    page=page.replace('</head>',css+'</head>')
    return re.sub(r'(<body\b[^>]*>)',r'\1'+nav,page,count=1)
if __name__=='__main__':
    p=Path(__file__).resolve().parent/'reports/study.html'
    p.write_text(layout(p.read_text()))
