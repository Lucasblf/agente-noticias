#!/usr/bin/env python3
"""Gerador de posts/Reels do @journaldopovo e @newsbr2.

Uso:
  python3 noticias.py setup                      # instala emojis iPhone (npm) e confere fontes
  python3 noticias.py fetch ID [ID...]           # baixa tweet(s): json, fotos e vídeo em WORK/news/
  python3 noticias.py sheet VIDEO [N] [ALTURA]   # folha de quadros com horário -> VIDEO_sheet.jpg
  python3 noticias.py frame VIDEO SEG SAIDA.png  # extrai um quadro em tamanho real
  python3 noticias.py spec VIDEO                 # espectrograma do áudio (ver se tem música) -> VIDEO_spec.png
  python3 noticias.py preview lote.json          # gera só os posts e uma folha de prévia (para conferir)
  python3 noticias.py build lote.json            # gera tudo + descricoes.txt e imprime a lista para device_commit_files

lote.json:
{"data": "30-11-2026",
 "posts": [{"layout": "A|B|C|D|E", "fonte": "Choquei dia 30",
            "imgs": ["caminho.jpg", ["caminho.png", [x0,y0,x1,y1]]],
            "jp": {"title": "...", "card": "...", "desc": "...", "tags": "#a #b #journaldopovo"},
            "nb": {"title": "...", "card": "...", "desc": "...", "tags": "#a #b #newsbr2"}}],
 "reels": [{"video": "v.mp4", "mute": false, "trim": 90, "fonte": "@perfil dia 30",
            "jp": {"title": "...", "desc": "...", "tags": "..."}, "nb": {...}}]}
Layouts: A = 2 fotos + card longo (60-70 car.) | B, D = 2 fotos + card curto (20-30) | C = 1 foto sem card | E = 1 foto + card curto.
Na News BR2 as 2 fotos saem invertidas automaticamente.
"""
import sys, os, json, subprocess, shutil
from PIL import Image, ImageDraw, ImageFont, ImageOps
import numpy as np

HOME = os.path.expanduser("~")
WORK = os.environ.get("NOTICIAS_WORK", "/home/claude/noticias")
UP = os.environ.get("NOTICIAS_TPL", "/mnt/user-data/uploads/pagina_noticias/")
OUTS = "/mnt/user-data/outputs/"
DEVICE_ROOT = r"D:\pagina_noticias"
EMOJI = os.path.join(HOME, "emoji", "package")
REG = "/usr/share/fonts/opentype/inter/Inter-Regular.otf"
BOLD = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"
FONTB = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


# ---------------- setup / emojis ----------------
def setup():
    os.makedirs(WORK + "/news", exist_ok=True)
    if not os.path.exists(EMOJI + "/emoji.json"):
        d = os.path.join(HOME, "emoji"); os.makedirs(d, exist_ok=True)
        sh(["npm", "pack", "emoji-datasource-apple@latest", "--silent"], cwd=d)
        tgz = [f for f in os.listdir(d) if f.endswith(".tgz")][0]
        sh(["tar", "xzf", tgz], cwd=d)
    for f in (REG, BOLD):
        if not os.path.exists(f):
            print("FALTA FONTE:", f, "-> instale: apt-get install -y fonts-inter  (ou pip/baixe Inter)")
    print("ok: emojis em", EMOJI)


_EMAP = None
def emap():
    global _EMAP, _MAXL
    if _EMAP is None:
        _EMAP = {}
        for e in json.load(open(EMOJI + "/emoji.json")):
            if e.get("has_img_apple"):
                p = EMOJI + "/img/apple/64/" + e["image"]
                _EMAP["".join(chr(int(c, 16)) for c in e["unified"].split("-"))] = p
                if e.get("non_qualified"):
                    _EMAP["".join(chr(int(c, 16)) for c in e["non_qualified"].split("-"))] = p
        _MAXL = max(len(k) for k in _EMAP)
    return _EMAP


def tokens(text):
    E = emap(); out, i, buf = [], 0, ""
    while i < len(text):
        hit = None
        for L in range(min(_MAXL, len(text) - i), 0, -1):
            if ord(text[i]) > 0x2000 and text[i:i + L] in E:
                hit = L; break
        if hit:
            if buf: out.append(("t", buf)); buf = ""
            out.append(("e", E[text[i:i + hit]])); i += hit
        else:
            buf += text[i]; i += 1
    if buf: out.append(("t", buf))
    return out


def rlen(d, text, f):
    return sum(d.textlength(v, font=f) if k == "t" else f.size * 1.18 for k, v in tokens(text))


def rdraw(im, xy, text, f):
    d = ImageDraw.Draw(im); x, y = xy; es = int(f.size * 1.12)
    for k, v in tokens(text):
        if k == "t":
            d.text((x, y), v, font=f, fill="black"); x += d.textlength(v, font=f)
        else:
            e = Image.open(v).convert("RGBA").resize((es, es), Image.LANCZOS)
            im.paste(e, (int(x), int(y + f.size * 0.06)), e); x += f.size * 1.18


def wrap(d, text, f, maxw):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if rlen(d, t, f) <= maxw: cur = t
        else: lines.append(cur); cur = w
    lines.append(cur)
    return lines


def circle_logo(path, dm):
    lg = Image.open(path).convert("RGBA").resize((dm, dm), Image.LANCZOS)
    m = Image.new("L", (dm, dm), 0); ImageDraw.Draw(m).ellipse((0, 0, dm - 1, dm - 1), fill=255)
    o = Image.new("RGBA", (dm, dm), (0, 0, 0, 0)); o.paste(lg, (0, 0), m); return o


# ---------------- layouts (modelos 1080x1450) ----------------
L = {
    "A": dict(tx=200, top=64, limit=480, slots=[(15, 489, 537, 1441), (544, 489, 1067, 1441)], card=(80, 1171, 1033, 1337), long=True),
    "B": dict(tx=178, top=86, limit=262, slots=[(3, 272, 537, 1434), (543, 272, 1077, 1434)], card=(47, 1259, 1033, 1433)),
    "C": dict(tx=178, top=86, limit=540, slots=[(18, 549, 1063, 1385)], card=None),
    "D": dict(tx=178, top=86, limit=336, slots=[(34, 344, 538, 1434), (557, 344, 1059, 1434)], card=(43, 1235, 1030, 1411)),
    "E": dict(tx=178, top=86, limit=280, slots=[(15, 289, 1065, 1429)], card=(43, 1180, 1030, 1356)),
}
# numeração dos arquivos de modelo de cada página para cada layout
STYLE_OF = {"jp": {"A": 1, "B": 2, "C": 3, "D": 4, "E": 5}, "nb": {"A": 1, "D": 2, "B": 3, "C": 4, "E": 5}}
PAGE = {
    "jp": dict(tpl=lambda k: UP + f"journaldopovo/@journaldopovo_post/@journaldopovo_estilo{k}.jpg",
               reels=UP + "journaldopovo/@journaldopovo_reels/journaldopovo_reels.png",
               cta=UP + "journaldopovo/@journaldopovo_post/journaldopovo_cta.jpg",
               name="Journaldopovo", other_logo=UP + "newsbr2/@Newsbr2_logo.png", other="newsbr2",
               folder="journaldopovo"),
    "nb": dict(tpl=lambda k: UP + f"newsbr2/@Newsbr2_post/@newsbr2_estilo_{k}.jpg",
               reels=UP + "newsbr2/@newsbr2_reels/newsbr2_reels.png",
               cta=UP + "newsbr2/@Newsbr2_post/newsbr2_cta.jpg",
               name="Newsbr2", other_logo=UP + "journaldopovo/@journaldopovo_logo.png", other="journaldopovo",
               folder="newsbr2"),
}
CARD_LIM = {"A": (60, 70), "B": (20, 30), "D": (20, 30), "E": (20, 30)}


def load(spec):
    if isinstance(spec, (list, tuple)):
        p, box = spec
        return Image.open(p).convert("RGB").crop(tuple(box))
    return Image.open(spec).convert("RGB")


def find_badge(arr):
    a = arr[:95].astype(int)
    blue = (a[..., 2] > 200) & (a[..., 0] < 120) & (a[..., 1] > 110) & (a[..., 1] < 200)
    ys, xs = np.where(blue)
    return xs.min(), ys.min(), xs.max(), ys.max()


def make_post(page, layout, title, card, images, out):
    g = dict(L[layout]); P = PAGE[page]
    if page == "nb" and layout == "A":
        g.update(tx=178, top=88)
    base = Image.open(P["tpl"](STYLE_OF[page][layout])).convert("RGB")
    bx0, by0, bx1, by1 = find_badge(np.array(base))
    badge = base.crop((bx0 - 2, by0 - 2, bx1 + 3, by1 + 3))
    im = base.copy(); d = ImageDraw.Draw(im)
    slot_top = min(s[1] for s in g["slots"])
    if layout != "A" or page == "nb":  # redesenha o nome (modelos 2-5 do JP têm "Journadopovo")
        d.rectangle((g["tx"] - 4, 14, 1080, by1 + 8), fill="white")
        fn = ImageFont.truetype(BOLD, 44)
        d.text((g["tx"], 22), P["name"], font=fn, fill="black")
        im.paste(badge, (int(g["tx"] + d.textlength(P["name"], font=fn) + 6), by0 - 2))
    d.rectangle((g["tx"] - 6, g["top"] - 6, 1080, slot_top - 1), fill="white")
    # título: maior fonte que termina logo acima das fotos
    lh_k = 1.30
    for size in range(80, 30, -1):
        f = ImageFont.truetype(REG, size); lh = round(size * lh_k)
        lines = wrap(d, title, f, 1045 - g["tx"])
        bottom = g["top"] + (len(lines) - 1) * lh + round(size * 1.22)
        if bottom <= g["limit"]: break
    extra = min((g["limit"] - bottom) / (len(lines) - 1), size * 0.35) if len(lines) > 1 else 0
    y = g["top"]
    for ln in lines:
        rdraw(im, (g["tx"], round(y)), ln, f); y += lh + extra
    for (x0, y0, x1, y1), spec in zip(g["slots"], images):
        im.paste(ImageOps.fit(load(spec), (x1 - x0, y1 - y0), Image.LANCZOS, centering=(0.5, 0.35)), (x0, y0))
    if g["card"]:
        cx0, cy0, cx1, cy1 = g["card"]
        d.rounded_rectangle(g["card"], radius=22, fill="white")
        lg = circle_logo(P["other_logo"], 104); im.paste(lg, (cx0 + 11, cy0 + 12), lg)
        fb = ImageFont.truetype(BOLD, 38); ft = ImageFont.truetype(REG, 38); tx = cx0 + 132
        cl = wrap(d, card, ft, cx1 - 25 - tx)[:2]
        off = 25 if (len(cl) == 1 and not g.get("long")) else 0
        d.text((tx, cy0 + 10 + off), P["other"], font=fb, fill="black")
        im.paste(badge.resize((36, 36), Image.LANCZOS), (int(tx + d.textlength(P["other"], font=fb) + 8), cy0 + 17 + off))
        yy = cy0 + 57 + off
        for ln in cl:
            rdraw(im, (tx, yy), ln, ft); yy += 51
    im.save(out, quality=95)


def make_reels(page, title, video, out, mute=False, trim=None):
    base = Image.open(PAGE[page]["reels"]).convert("RGB"); d = ImageDraw.Draw(base)
    d.rectangle((258, 400, 1080, 640), fill="white")
    f = ImageFont.truetype(REG, 36); y = 402
    for ln in wrap(d, title, f, 1000 - 263):
        rdraw(base, (263, y), ln, f); y += 50
    frame = out[:-4] + "_frame.png"; base.save(frame)
    cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", frame] + (["-t", str(trim)] if trim else []) + \
          ["-i", video, "-filter_complex",
           "[1:v]scale=926:980:force_original_aspect_ratio=increase,crop=926:980,setsar=1[v];[0:v][v]overlay=74:647:shortest=1,format=yuv420p[o]",
           "-map", "[o]"] + ([] if mute else ["-map", "1:a?"]) + \
          ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-maxrate", "1800k", "-bufsize", "3600k",
           "-c:a", "aac", "-b:a", "128k", "-r", "30", "-movflags", "+faststart", out]
    sh(cmd); os.remove(frame)


# ---------------- coleta ----------------
def curl(u, o=None):
    r = subprocess.run(["curl", "-sfL", u] + (["-o", o] if o else []), capture_output=True)
    if r.returncode: raise RuntimeError("curl falhou " + u)
    return r.stdout


def fetch(ids):
    nd = WORK + "/news"; os.makedirs(nd, exist_ok=True)
    for i in ids:
        try:
            d = json.loads(curl(f"https://cdn.syndication.twimg.com/tweet-result?id={i}&lang=pt&token=4"))
        except Exception as e:
            print(i, "ERRO", e); continue
        json.dump(d, open(f"{nd}/{i}.json", "w"))
        info = []
        for k, m in enumerate(d.get("mediaDetails", [])):
            oi = m.get("original_info", {}); url = m["media_url_https"]
            if m["type"] == "photo":
                curl(url + "?name=orig", f"{nd}/{i}_{k}.jpg"); info.append(f"foto{k}:{oi.get('width')}x{oi.get('height')}")
            else:
                vs = [v for v in m.get("video_info", {}).get("variants", []) if v.get("bitrate")]
                if vs:
                    try:
                        curl(max(vs, key=lambda v: v["bitrate"])["url"], f"{nd}/{i}_{k}.mp4")
                        info.append(f"video{k}:{oi.get('width')}x{oi.get('height')}")
                    except Exception:
                        info.append(f"video{k}:BLOQUEADO")
        card = d.get("card", {}).get("binding_values", {})
        for key in ("photo_image_full_size_large", "summary_photo_image_large", "thumbnail_image_large"):
            if key in card:
                curl(card[key]["image_value"]["url"], f"{nd}/{i}_card.jpg"); info.append("card"); break
        print(i, d.get("created_at", "")[:16], info, "|", d.get("text", "")[:160].replace("\n", " "))


def sheet(video, n=10, h=220):
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                               capture_output=True, text=True).stdout)
    out = video[:-4] + "_sheet.jpg"
    sh(["ffmpeg", "-y", "-v", "error", "-i", video, "-vf",
        f"fps={n}/{dur},scale=-2:{h},drawtext=fontfile={FONTB}:text='%{{pts\\:hms}}':x=3:y=3:fontsize=14:fontcolor=yellow:box=1:boxcolor=black,tile={n}x1",
        "-frames:v", "1", out])
    print(out, "duração", round(dur, 1))


def frame(video, t, out):
    sh(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", video, "-frames:v", "1", out])
    print(out, Image.open(out).size)


def spec(video):
    out = video[:-4] + "_spec.png"
    sh(["ffmpeg", "-y", "-v", "error", "-i", video, "-lavfi", "showspectrumpic=s=1200x240:legend=0:scale=log:fscale=log", out])
    print(out, "(linhas horizontais contínuas + batidas regulares = música -> use mute)")


# ---------------- lote ----------------
def check(lote):
    ok = True
    for i, p in enumerate(lote["posts"], 1):
        lim = CARD_LIM.get(p["layout"])
        for pg in ("jp", "nb"):
            c = p[pg].get("card", "")
            if lim and not (lim[0] <= len(c) <= lim[1]):
                print(f"AVISO post {i} {pg}: card com {len(c)} caracteres (pede {lim[0]}-{lim[1]}): {c}"); ok = False
        if p["jp"]["title"] == p["nb"]["title"] or p["jp"]["desc"] == p["nb"]["desc"]:
            print(f"AVISO post {i}: título/descrição iguais entre as páginas"); ok = False
    return ok


def posts(lote, outdir):
    os.makedirs(outdir, exist_ok=True)
    for i, p in enumerate(lote["posts"], 1):
        for pg in ("jp", "nb"):
            imgs = p["imgs"] if pg == "jp" else list(reversed(p["imgs"]))
            make_post(pg, p["layout"], p[pg]["title"], p[pg].get("card", ""), imgs, f"{outdir}/{pg}_post{i}.jpg")


def preview(path):
    lote = json.load(open(path)); check(lote)
    outdir = f"{OUTS}lote_{lote['data']}"; posts(lote, outdir)
    n = len(lote["posts"]); cols = 5; rows = (n + cols - 1) // cols
    for pg in ("jp", "nb"):
        c = Image.new("RGB", (310 * cols, 413 * rows), "white")
        for k in range(n):
            c.paste(Image.open(f"{outdir}/{pg}_post{k + 1}.jpg").resize((300, 403)), ((k % cols) * 310, (k // cols) * 413))
        c.save(f"{OUTS}{pg}_previa_{lote['data']}.jpg", quality=88)
        print("prévia:", f"{OUTS}{pg}_previa_{lote['data']}.jpg")


def build(path):
    lote = json.load(open(path)); check(lote)
    data = lote["data"]; outdir = f"{OUTS}lote_{data}"; posts(lote, outdir)
    commits = []
    for pg in ("jp", "nb"):
        root = f"{DEVICE_ROOT}\\{PAGE[pg]['folder']}\\posts prontos\\{data}\\"
        txt = []
        for i, p in enumerate(lote["posts"], 1):
            commits.append({"stagedPath": f"{outdir}/{pg}_post{i}.jpg", "devicePath": root + f"post {i}.jpg"})
            txt.append(f"===== POST {i} =====\n\n{p[pg]['desc']}\n\n{p['fonte']}\n{p[pg]['tags']}")
        for i, r in enumerate(lote.get("reels", []), 1):
            out = f"{outdir}/{pg}_reels{i}.mp4"
            make_reels(pg, r[pg]["title"], r["video"], out, mute=r.get("mute", False), trim=r.get("trim"))
            if os.path.getsize(out) > 24 * 1024 * 1024:
                print("AVISO:", out, "passou de 24 MB; use trim menor")
            commits.append({"stagedPath": out, "devicePath": root + f"reels {i}.mp4"})
            extra = "\n\n(🎵 Reels sem áudio: escolha uma música da biblioteca do Instagram na hora de postar)" if r.get("mute") else ""
            txt.append(f"===== REELS {i} ====={extra}\n\n{r[pg]['desc']}\n\n{r['fonte']}\n{r[pg]['tags']}")
        shutil.copy(PAGE[pg]["cta"], f"{outdir}/{pg}_cta.jpg")
        commits.append({"stagedPath": f"{outdir}/{pg}_cta.jpg", "devicePath": root + "cta.jpg"})
        open(f"{outdir}/{pg}_descricoes.txt", "w", encoding="utf-8").write("\n\n\n".join(txt) + "\n")
        commits.append({"stagedPath": f"{outdir}/{pg}_descricoes.txt", "devicePath": root + "descricoes.txt"})
    json.dump(commits, open(f"{outdir}/commits.json", "w"), ensure_ascii=False)
    print(json.dumps(commits, ensure_ascii=False))


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a: print(__doc__); sys.exit()
    cmd = a[0]
    if cmd == "setup": setup()
    elif cmd == "fetch": fetch(a[1:])
    elif cmd == "sheet": sheet(a[1], int(a[2]) if len(a) > 2 else 10, int(a[3]) if len(a) > 3 else 220)
    elif cmd == "frame": frame(a[1], a[2], a[3])
    elif cmd == "spec": spec(a[1])
    elif cmd == "preview": preview(a[1])
    elif cmd == "build": build(a[1])
    else: print(__doc__)
