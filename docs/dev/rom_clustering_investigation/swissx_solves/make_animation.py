"""
Make a simple animation of five time-reduction methods for energy system models.

This is a very simple visualization. It shows the principle of each method, not the exact algorithm. The data is synthetic.

Output (in the folder "out"):
  time_reduction.html  interactive page, no internet connection necessary
  time_reduction.gif   animation for a GitHub README

The data is synthetic: one week of residual load (demand minus solar power).
Run:  python make_animation.py
"""

import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.animation import FuncAnimation, PillowWriter  # noqa: E402

D, H = 7, 24
N = D * H
DAYS = ["Mon", "Tue", "Wed", "Thu (holiday)", "Fri", "Sat", "Sun"]
HOLIDAY = 3  # Thursday

# --------------------------------------------------------------------------
# 1. Synthetic data: one week of residual load
# --------------------------------------------------------------------------
rng = np.random.default_rng(3)
sun = [0.7, 1.3, 0.4, 1.0, 1.6, 0.9, 0.5]  # how sunny each day is
load = []
for d in range(D):
    free = d >= 5 or d == HOLIDAY
    for h in range(H):
        v = 50.0 - (12 if free else 0)
        if 7 <= h <= 20:
            v += 10 if free else 22
        if h in (8, 18):
            v += 8
        v -= max(0.0, np.sin((h - 6) / 12 * np.pi)) * 30 * sun[d]
        v += rng.uniform(-3, 3)
        load.append(v)
load = np.array(load)


def from_groups(groups):
    """Each hour gets the average of its group."""
    groups = np.asarray(groups)
    model = np.zeros(N)
    for g in np.unique(groups):
        model[groups == g] = load[groups == g].mean()
    return model, len(np.unique(groups))


# --------------------------------------------------------------------------
# 2. The five methods
# --------------------------------------------------------------------------
def ehubx():
    """Similar hours in one group (sorted by value), highest and lowest hour alone."""
    i_max, i_min = int(load.argmax()), int(load.argmin())
    rest = [i for i in np.argsort(load) if i not in (i_max, i_min)]
    groups = np.zeros(N, dtype=int)
    k = 8
    for r, i in enumerate(rest):
        groups[i] = r * k // len(rest)
    groups[i_max], groups[i_min] = k, k + 1
    return from_groups(groups)


def stem():
    """Working day, Saturday, Sunday (holiday = Sunday): one average day each."""
    groups = []
    for d in range(D):
        day_type = 2 if (d == 6 or d == HOLIDAY) else 1 if d == 5 else 0
        groups += [day_type * H + h for h in range(H)]
    return from_groups(groups)


def pypsa_seg(n_seg=24):
    """Join neighbouring hours with similar values into blocks."""
    seg = [[i, i] for i in range(N)]

    def sse(a, b):
        x = load[a : b + 1]
        return ((x - x.mean()) ** 2).sum()

    while len(seg) > n_seg:
        cost = [
            sse(seg[j][0], seg[j + 1][1]) - sse(*seg[j]) - sse(*seg[j + 1])
            for j in range(len(seg) - 1)
        ]
        j = int(np.argmin(cost))
        seg[j : j + 2] = [[seg[j][0], seg[j + 1][1]]]
    groups = np.zeros(N, dtype=int)
    for k, (a, b) in enumerate(seg):
        groups[a : b + 1] = k
    return from_groups(groups)


def mango(k=2):
    """Group similar days, one real day per group (k-medoids), peak day alone."""
    days = load.reshape(D, H)
    peak = int(days.max(axis=1).argmax())
    pool = [d for d in range(D) if d != peak]
    dist = lambda a, b: ((days[a] - days[b]) ** 2).sum()  # noqa: E731
    medoids = [pool[0], pool[-1]][:k]
    for _ in range(10):
        assign = {d: min(medoids, key=lambda m: dist(d, m)) for d in pool}
        medoids = [
            min(
                [d for d in pool if assign[d] == m],
                key=lambda c: sum(dist(x, c) for x in pool if assign[x] == m),
            )
            for m in medoids
        ]
    rep = {d: min(medoids, key=lambda m: dist(d, m)) for d in pool}
    rep[peak] = peak
    model = np.concatenate([days[rep[d]] for d in range(D)])
    return model, (k + 1) * H


def nexus_e():
    """Use every second day. The next day is a copy of the day before."""
    days = load.reshape(D, H)
    model = np.concatenate([days[d - d % 2] for d in range(D)])
    return model, ((D + 1) // 2) * H


METHODS = [
    ("ehubX", ehubx,
     "The model puts hours with similar values into one group. Each group gets "
     "the average value. The highest hour and the lowest hour stay alone."),
    ("STEM", stem,
     "Each day is a working day, a Saturday or a Sunday. A holiday is a Sunday. "
     "Each day type gets one average day."),
    ("PyPSA-Eur", pypsa_seg,
     "The model joins neighbouring hours with similar values into blocks. "
     "Each block gets the average value. The time order stays the same."),
    ("MANGO", mango,
     "The model puts similar days into groups. One real day represents each group. "
     "The peak day stays alone."),
    ("Nexus-e", nexus_e,
     "The model uses every second day. The next day is a copy of the day before."),
]

results = []
for name, func, text in METHODS:
    model, steps = func()
    results.append({"name": name, "text": text, "model": model.round(2).tolist(),
                    "steps": int(steps)})

os.makedirs("out", exist_ok=True)

# --------------------------------------------------------------------------
# 3. HTML page (self-contained)
# --------------------------------------------------------------------------
HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Five ways to reduce the time steps of an energy system model</title>
<style>
body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#222}
h1{font-size:20px;font-weight:500}
button{font:inherit;font-size:14px;padding:6px 12px;border:1px solid #bbb;background:#fff;border-radius:6px;cursor:pointer}
button.on{background:#e6f1fb;border-color:#378add}
#txt{font-size:16px;line-height:1.6;min-height:3.2em}
#info{font-size:14px;color:#555}
canvas{width:100%;height:320px;display:block}
.key span{display:inline-block;width:22px;height:3px;vertical-align:middle;margin:0 6px 0 14px}
</style></head><body>
<h1>Five ways to reduce the time steps of an energy system model</h1>
<p id="btns"></p>
<p id="txt"></p>
<canvas id="cv"></canvas>
<p class="key" style="font-size:14px"><span style="background:#b4b2a9"></span>Real data (168 hours)
<span style="background:#185fa5;height:4px"></span>What the model uses</p>
<p id="info"></p>
<p style="font-size:13px;color:#777">This is a very simple visualization. It shows the principle of each method, not the exact algorithm. The data is synthetic. One week of residual load (demand minus solar power).</p>
<script>
const LOAD=__LOAD__, R=__RES__, DAYS=__DAYS__, N=LOAD.length;
let cur=0,t0=0,raf=0;const cv=document.getElementById("cv"),c=cv.getContext("2d");
R.forEach((r,i)=>{const b=document.createElement("button");b.textContent=r.name;b.onclick=()=>show(i);
document.getElementById("btns").appendChild(b);document.getElementById("btns").append(" ")});
const rb=document.createElement("button");rb.textContent="Replay";rb.onclick=()=>show(cur);
document.getElementById("btns").appendChild(rb);
function show(i){cur=i;[...document.querySelectorAll("#btns button")].forEach((b,j)=>b.classList.toggle("on",j===i));
document.getElementById("txt").textContent=R[i].text;
document.getElementById("info").textContent="Time steps in the model: "+R[i].steps+" of "+N+" hours.";
t0=performance.now();cancelAnimationFrame(raf);loop()}
function loop(){const t=(performance.now()-t0)/1000;draw(Math.min(1,Math.max(0,(t-0.8)/1.5)));if(t<2.5)raf=requestAnimationFrame(loop)}
function draw(p){const d=window.devicePixelRatio||1,W=cv.clientWidth,Hh=320;cv.width=W*d;cv.height=Hh*d;c.setTransform(d,0,0,d,0,0);
const L=10,Rr=W-10,T=10,B=290,lo=Math.min(...LOAD)-4,hi=Math.max(...LOAD)+4,x=i=>L+(Rr-L)*(i+.5)/N,y=v=>B-(B-T)*(v-lo)/(hi-lo);
c.clearRect(0,0,W,Hh);c.strokeStyle="#e5e5e5";c.fillStyle="#666";c.font="12px system-ui";
for(let k=0;k<=7;k++){const xx=L+(Rr-L)*k/7;c.beginPath();c.moveTo(xx,T);c.lineTo(xx,B);c.stroke();if(k<7)c.fillText(DAYS[k],xx+6,B+18)}
c.lineWidth=1.5;c.strokeStyle="#b4b2a9";c.beginPath();LOAD.forEach((v,i)=>i?c.lineTo(x(i),y(v)):c.moveTo(x(i),y(v)));c.stroke();
if(p>0){c.lineWidth=2.5;c.strokeStyle="#185fa5";c.beginPath();LOAD.forEach((v,i)=>{const m=v+(R[cur].model[i]-v)*p;i?c.lineTo(x(i),y(m)):c.moveTo(x(i),y(m))});c.stroke()}}
window.onresize=()=>draw(1);show(0);
</script></body></html>"""
html = (HTML.replace("__LOAD__", json.dumps(load.round(2).tolist()))
        .replace("__RES__", json.dumps(results))
        .replace("__DAYS__", json.dumps(DAYS)))
with open("out/time_reduction.html", "w", encoding="utf8") as f:
    f.write(html)

# --------------------------------------------------------------------------
# 4. GIF for the README: the methods one after the other
# --------------------------------------------------------------------------
FPS = 15
F_REAL, F_MOVE, F_HOLD = 12, 22, 36  # frames: real data, change, result
F_ONE = F_REAL + F_MOVE + F_HOLD

fig, ax = plt.subplots(figsize=(9, 4.2), dpi=90)
fig.subplots_adjust(left=0.03, right=0.97, top=0.70, bottom=0.16)
x = np.arange(N)


def frame(f):
    k, j = divmod(f, F_ONE)
    r = results[k]
    p = 0.0 if j < F_REAL else min(1.0, (j - F_REAL) / F_MOVE)
    p = 0.5 - 0.5 * np.cos(np.pi * p)
    ax.clear()
    for d in range(D + 1):
        ax.axvline(d * H - 0.5, color="#e5e5e5", lw=1)
    for d in range(D):
        ax.text(d * H + H / 2, ax.get_ylim()[0] if False else load.min() - 9,
                DAYS[d], ha="center", va="top", fontsize=9, color="#666")
    ax.plot(x, load, color="#b4b2a9", lw=1.5, label="Real data (168 hours)")
    if p > 0:
        m = load + (np.array(r["model"]) - load) * p
        ax.plot(x, m, color="#185fa5", lw=2.5, label="What the model uses")
    ax.set_ylim(load.min() - 12, load.max() + 4)
    ax.set_xlim(-1, N)
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_visible(False)
    ax.legend(loc="upper right", fontsize=9, frameon=False, ncol=2,
              bbox_to_anchor=(1.0, 1.16))
    fig.texts.clear()
    fig.text(0.03, 0.94, f"{r['name']}  ({k + 1}/5)", fontsize=14, weight="bold")
    fig.text(0.03, 0.80, r["text"], fontsize=10, wrap=True, va="bottom")
    fig.text(0.97, 0.94, f"Time steps: {r['steps']} of {N}", fontsize=10,
             ha="right", color="#185fa5")
    fig.text(0.03, 0.03, "This is a very simple visualization. It shows the principle of each method, not the exact algorithm. The data is synthetic.", fontsize=8.5, color="#777")


anim = FuncAnimation(fig, frame, frames=F_ONE * len(results))
anim.save("out/time_reduction.gif", writer=PillowWriter(fps=FPS))
print("Written out/time_reduction.html and out/time_reduction.gif")
for r in results:
    err = np.sqrt(((np.array(r["model"]) - load) ** 2).mean())
    print(f"{r['name']:10s} steps {r['steps']:4d}  RMS error {err:5.2f}")
