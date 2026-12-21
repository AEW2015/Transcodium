"""Optional Jupyter display helpers. The transport has no Jupyter dependency."""
from html import escape


def render(event):
    labels = {"check":"Checking the input", "encode":"Encoding on HawkEye",
              "close":"Releasing HawkEye", "verify":"Verifying video and audio"}
    title = escape(labels[event.stage])
    fraction = max(0, min(100, 100*event.fraction))
    frames = f"{event.completed:,} / {event.total:,} frames" if event.total else "Reading the sample"
    if event.input_fraction is not None:
        frames = f"{event.input_fraction:.0%} of input checked"
    eta = f" · about {event.eta_seconds:,.0f}s of encoding left" if event.eta_seconds is not None else ""
    return f"""
    <section style="max-width:710px;background:#10253b;color:#eff7ff;border-radius:14px;
                    padding:20px 24px;font:15px/1.5 system-ui,sans-serif">
      <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px">
        <b>{title}</b><span style="color:#a5e4d4">{frames}</span>
      </div>
      <div role="progressbar" aria-label="{title}" aria-valuenow="{fraction:.2f}"
           aria-valuemin="0" aria-valuemax="100"
           style="margin:14px 0;background:#2d4962;height:10px;border-radius:5px;overflow:hidden">
        <div style="width:{fraction:.2f}%;background:#4cd8b4;height:100%"></div>
      </div>
      <div style="display:flex;gap:26px;flex-wrap:wrap;font-variant-numeric:tabular-nums">
        <span><b>{event.encode_fps:,.1f}</b> fps</span>
        <span><b>{event.host_cpu_seconds:,.1f}</b> host CPU-s</span>
        <span><b>{event.elapsed_seconds:,.1f}</b>s elapsed{eta}</span>
      </div>
    </section>"""


class ProgressBar:
    """Use a fresh ProgressBar for each call to encode() or load()."""
    def __init__(self):
        self.handle = None

    def __call__(self, event):
        from IPython.display import HTML, display
        html = HTML(render(event))
        if self.handle is None:
            self.handle = display(html, display_id=True)
        else:
            self.handle.update(html)

    def finish(self, text):
        from IPython.display import HTML
        if self.handle:
            self.handle.update(HTML(f"<strong>{escape(text)}</strong>"))
