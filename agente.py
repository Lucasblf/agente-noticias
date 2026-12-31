#!/usr/bin/env python3
"""Agente de notícias do @journaldopovo e do @newsbr2.

Quem pesquisa e escreve é o Claude (veja INSTRUCOES.md). Este script só faz a parte mecânica.

No Claude:
  python3 agente.py coletar            # lista as notícias novas das fontes
  python3 agente.py abrir URL [URL..]  # baixa texto e fotos em trabalho/ e monta trabalho/fotos.jpg
  python3 agente.py previa LOTE.json   # confere as regras e monta trabalho/previa.jpg
No GitHub Actions (tem o token do Telegram):
  python3 agente.py enviar             # monta e envia o que estiver em fila/
  python3 agente.py chatid             # mostra as conversas que falaram com o bot
"""
import html, io, json, os, re, sys, time, unicodedata
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

RAIZ = Path(__file__).resolve().parent
CFG = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))
TZ = ZoneInfo("America/Sao_Paulo")
HIST = RAIZ / "historico.json"
FILA = RAIZ / "fila"
SAIDA = RAIZ / "trabalho"
TELEGRAM = os.environ.get("TELEGRAM_BASE", "https://api.telegram.org")
PAGINAS = {"jp": "@journaldopovo", "nb": "@newsbr2"}


def agora():
    return datetime.now(TZ)


def limpo(e):
    """Tira o token de mensagens de erro."""
    s = str(e)
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        s = s.replace(os.environ["TELEGRAM_BOT_TOKEN"], "***")
    return s[:400]


# ---------------- histórico ----------------
def historico():
    if HIST.exists():
        return json.loads(HIST.read_text(encoding="utf-8"))
    return {"horarios": [], "noticias": []}


def salvar(h):
    h["horarios"] = h["horarios"][-60:]
    h["noticias"] = h["noticias"][-600:]
    HIST.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------- coleta ----------------
def http(url, **kw):
    import requests
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}, timeout=25, **kw)
    r.raise_for_status()
    return r


def normal(s):
    s = unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()
    return set(w for w in re.findall(r"[a-z0-9]+", s) if len(w) > 3)


def parecido(a, b):
    a, b = normal(a), normal(b)
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.6


def coletar(hist):
    usados = {n["url"] for n in hist["noticias"]}
    titulos = [n["titulo"] for n in hist["noticias"][-150:]]
    corte = agora() - timedelta(hours=CFG["horas_para_tras"])
    itens, vistos = [], set()
    for f in CFG["fontes"]:
        try:
            raiz = ET.fromstring(http(f["url"]).content)
        except Exception as e:
            print("fonte fora do ar:", f["url"], limpo(e)); continue
        k = 0
        for it in raiz.iter("item"):
            tit = html.unescape((it.findtext("title") or "").strip())
            url = (it.findtext("link") or "").strip()
            try:
                data = parsedate_to_datetime(it.findtext("pubDate")).astimezone(TZ)
            except Exception:
                continue
            if not tit or "especial-publicitario" in url or not url or url in usados or url in vistos or data < corte:
                continue
            if any(parecido(tit, t) for t in titulos):
                continue
            res = re.sub(r"<[^>]+>", " ", html.unescape(it.findtext("description") or ""))
            vistos.add(url)
            itens.append({"titulo": tit, "url": url, "fonte": f["nome"], "data": data.isoformat(),
                          "resumo": re.sub(r"\s+", " ", res).strip()[:220]})
            k += 1
            if k >= 40:
                break
    return itens


def abrir(item):
    """Lê a matéria: texto e até 4 fotos."""
    from bs4 import BeautifulSoup
    from PIL import Image
    r = http(item["url"])
    s = BeautifulSoup(r.content, "html.parser")
    og = [m.get("content") for m in s.find_all("meta", property="og:image")]
    corpo = s.find("article") or s.find("main") or s.body
    texto = "\n".join(p.get_text(" ", strip=True) for p in corpo.find_all("p"))
    if len(texto) < 300:
        texto = "\n".join(p.get_text(" ", strip=True) for p in s.find_all("p"))
    urls = og + [i.get("data-src") or i.get("src") for i in corpo.find_all("img")]
    fotos, feitas = [], set()
    for u in urls[:14]:
        if not u or u.startswith("data:"):
            continue
        u = urljoin(r.url, u)
        if u in feitas:
            continue
        feitas.add(u)
        try:
            im = Image.open(io.BytesIO(http(u).content)).convert("RGB")
        except Exception:
            continue
        if im.width < 500 or im.height < 350:
            continue
        mini = im.resize((16, 16)).convert("L").tobytes()
        if any(sum(abs(a - b) for a, b in zip(mini, m)) / 256 < 12 for _, m, _u in fotos):
            continue
        fotos.append((im, mini, u))
        if len(fotos) == 4:
            break
    return texto[:7000], [(f, u) for f, _, u in fotos]


# ---------------- regras ----------------
def problemas(r):
    p = []
    for pg in ("jp", "nb"):
        d = r.get(pg) or {}
        t = str(d.get("titulo", "")).strip()
        if not t or ord(t[0]) < 0x2000:
            p.append(f"{pg}: o título precisa começar com emoji")
        if not 70 <= len(t) <= 145:
            p.append(f"{pg}: título com {len(t)} caracteres; precisa de 85 a 125")
        for k, a, b in (("card_curto", 20, 30), ("card_longo", 60, 70)):
            n = len(str(d.get(k, "")))
            if not a <= n <= b:
                p.append(f"{pg}: {k} com {n} caracteres; precisa de {a} a {b}")
        n = len(str(d.get("desc", "")))
        if not 60 <= n <= 700:
            p.append(f"{pg}: descrição com {n} caracteres; precisa de 60 a 700")
    if not p:
        for k in ("titulo", "card_curto", "card_longo", "desc"):
            if r["jp"][k].strip() == r["nb"][k].strip():
                p.append(f"{k} igual nas duas páginas")
    return p


# ---------------- arte ----------------
def preparar_arte():
    import noticias as N
    N.UP = str(RAIZ / "modelos") + "/"
    for k, v in N.PAGE.items():  # os caminhos dos logos são fixados quando o módulo carrega
        dono = "newsbr2/@Newsbr2_logo.png" if k == "jp" else "journaldopovo/@journaldopovo_logo.png"
        v["other_logo"] = N.UP + dono
    N.REG = str(RAIZ / "fontes" / "Inter-Regular.otf")
    N.BOLD = N.FONTB = str(RAIZ / "fontes" / "Inter-Bold.otf")
    N.WORK = str(SAIDA / "work")
    N.setup()
    return N


def recortar(im, corte):
    try:
        t, e, b, d = [max(0, min(1000, float(x))) for x in corte]
        c = im.crop((int(e * im.width / 1000), int(t * im.height / 1000),
                     int(d * im.width / 1000), int(b * im.height / 1000)))
        if c.width >= 330 and c.height >= 300:
            return c
    except Exception:
        pass
    return im


def montar(N, p, k, contagem):
    """Monta as duas artes de uma notícia do lote."""
    from PIL import Image
    fotos = []
    for j, f in enumerate(p["fotos"][:2]):
        im = Image.open(io.BytesIO(http(f["url"]).content)).convert("RGB")
        c = SAIDA / f"foto_{k}_{j}.png"
        recortar(im, f.get("corte", [0, 0, 1000, 1000])).save(c)
        fotos.append(str(c))
    # reveza entre os estilos possíveis, usando sempre o menos usado
    layout = min("ABD" if len(fotos) == 2 else "CE", key=lambda x: contagem.get(x, 0))
    contagem[layout] = contagem.get(layout, 0) + 1
    cta = {"jp": "Siga @journaldopovo para não perder nenhuma novidade e ative o 🔔",
           "nb": "Segue a @newsbr2 e ativa o 🔔 pra ficar sabendo de tudo primeiro"}
    post = {"p": p}
    for pg, arroba in PAGINAS.items():
        d = p[pg]
        card = "" if layout == "C" else d["card_longo" if layout == "A" else "card_curto"]
        out = SAIDA / f"{pg}_post_{k}.jpg"
        N.make_post(pg, layout, d["titulo"].strip(), card, fotos if pg == "jp" else fotos[::-1], str(out))
        tags = ["#" + re.sub(r"[^\w]", "", t) for t in d["tags"]][:2] + ["#" + arroba[1:]]
        post[pg] = {"arq": out, "legenda": f"{d['desc'].strip()}\n\n{cta[pg]}\n\n{p['fonte']} dia {p['dia']}\n{' '.join(tags)}"}
    return post


def conferir(lote):
    erros = []
    usados = {n["url"] for n in historico()["noticias"]}
    for i, p in enumerate(lote.get("posts", []), 1):
        e = [f"falta {k}" for k in ("url", "titulo", "fonte", "dia", "fotos", "jp", "nb") if not p.get(k)]
        e = e or problemas(p)
        if p.get("url") in usados:
            e.append("notícia já enviada antes")
        erros += [f"post {i}: {x}" for x in e]
    return erros if lote.get("posts") else ["lote sem posts"]


# ---------------- Telegram ----------------
def telegram(metodo, dados=None, arquivos=None):
    import requests
    for tentativa in range(4):
        try:
            abertos = {k: (p.name, p.read_bytes(), "image/jpeg") for k, p in (arquivos or {}).items()}
            r = requests.post(f"{TELEGRAM}/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{metodo}",
                              data=dados, files=abertos or None, timeout=90)
            j = r.json()
        except (requests.RequestException, ValueError) as e:
            if tentativa == 3:
                raise RuntimeError("Telegram: " + limpo(e)) from None
            time.sleep(5); continue
        if j.get("ok"):
            return j["result"]
        espera = (j.get("parameters") or {}).get("retry_after")
        if espera and tentativa < 3:
            time.sleep(espera + 1); continue
        raise RuntimeError("Telegram recusou: " + limpo(j.get("description")))


def chat(pg):
    c = CFG["chat_id"].get(pg)
    if not c:
        raise RuntimeError(f"falta o chat_id de {pg} no config.json")
    return c


def enviar(posts, rotulo):
    metodo, campo = ("sendPhoto", "photo") if CFG["enviar_como"] == "foto" else ("sendDocument", "document")
    falhas = 0
    for pg, arroba in PAGINAS.items():
        telegram("sendMessage", {"chat_id": chat(pg), "text": f"📰 {arroba} · {rotulo} · {len(posts)} posts"})
        for p in posts:
            try:
                telegram(metodo, {"chat_id": chat(pg), "caption": p[pg]["legenda"][:1024]}, {campo: p[pg]["arq"]})
            except RuntimeError as e:
                falhas += 1; print("falha no envio:", e)
            time.sleep(1.2)
    if falhas == len(posts) * len(PAGINAS):
        raise RuntimeError("nenhum post chegou ao Telegram")


# ---------------- comandos ----------------
def cmd_coletar():
    itens = coletar(historico())
    for x in itens:
        print(f"{x['data'][8:10]}/{x['data'][5:7]} {x['data'][11:16]} | {x['fonte']} | {x['titulo']} | {x['url']}")
    print(len(itens), "notícias")


def cmd_abrir(urls):
    from PIL import Image, ImageDraw, ImageOps
    SAIDA.mkdir(exist_ok=True)
    todas = []
    for k, u in enumerate(urls, 1):
        try:
            texto, fotos = abrir({"url": u})
        except Exception as e:
            print(f"\n===== {k} {u}\nERRO {limpo(e)}"); continue
        print(f"\n===== {k} {u}\n{texto[:2500]}")
        for j, (im, fu) in enumerate(fotos):
            print(f"FOTO {k}.{j} {im.width}x{im.height} {fu}"); todas.append((f"{k}.{j}", im))
    if todas:
        folha = Image.new("RGB", (4 * 410, 330 * ((len(todas) + 3) // 4)), "white")
        for n, (rot, im) in enumerate(todas):
            x, y = n % 4 * 410, n // 4 * 330
            folha.paste(ImageOps.contain(im, (400, 300)), (x, y + 24)); ImageDraw.Draw(folha).text((x + 4, y + 4), rot, fill="red", font_size=18)
        folha.save(SAIDA / "fotos.jpg"); print("\nfolha de fotos:", SAIDA / "fotos.jpg")


def cmd_previa(caminho):
    from PIL import Image
    lote = json.loads(Path(caminho).read_text(encoding="utf-8"))
    erros = conferir(lote)
    if erros:
        print("CORRIJA:\n" + "\n".join(erros)); sys.exit(1)
    SAIDA.mkdir(exist_ok=True); N = preparar_arte(); c = {}
    posts = [montar(N, p, k, c) for k, p in enumerate(lote["posts"], 1)]
    folha = Image.new("RGB", (410 * len(posts), 1100), "white")
    for k, p in enumerate(posts):
        for r, pg in enumerate(PAGINAS):
            folha.paste(Image.open(p[pg]["arq"]).resize((400, 537)), (k * 410, r * 550))
    folha.save(SAIDA / "previa.jpg", quality=90); print("tudo certo:", SAIDA / "previa.jpg")


def cmd_enviar():
    arquivos = sorted(FILA.glob("*.json"))
    if not arquivos:
        print("fila vazia"); return
    SAIDA.mkdir(exist_ok=True); N = preparar_arte(); falhou = False
    for arq in arquivos:
        try:
            lote = json.loads(arq.read_text(encoding="utf-8"))
            hist = historico()
            if lote["horario"] in hist["horarios"]:
                print("já enviado:", arq.name); arq.unlink(); continue
            erros = conferir(lote)
            if erros:
                raise RuntimeError("; ".join(erros))
            posts, contagem = [], {}
            for k, p in enumerate(lote["posts"], 1):
                try:
                    posts.append(montar(N, p, k, contagem))
                except Exception as e:
                    print("post fora do lote:", p["titulo"], limpo(e))
            if not posts:
                raise RuntimeError("nenhuma arte pôde ser montada")
            enviar(posts, lote["rotulo"])
            hist["horarios"].append(lote["horario"])
            hist["noticias"] += [{"url": x["p"]["url"], "titulo": x["p"]["titulo"]} for x in posts]
            salvar(hist); print("enviado:", arq.name, len(posts), "notícias")
        except Exception as e:
            falhou = True; print("ERRO:", arq.name, limpo(e))
            try:
                telegram("sendMessage", {"chat_id": chat("jp"), "text": f"⚠️ Agente de notícias: {limpo(e)}"})
            except Exception:
                pass
        arq.unlink()
    if falhou:
        (SAIDA / "falhou").touch()


def cmd_chatid():
    print("BOT: @" + telegram("getMe")["username"])
    w = telegram("getWebhookInfo")
    print("WEBHOOK:", "ligado" if w.get("url") else "desligado", "| pendentes:", w.get("pending_update_count"))
    achou = {}
    for u in telegram("getUpdates"):
        for v in u.values():
            if isinstance(v, dict) and "chat" in v:
                c = v["chat"]
                print("MSG:", c["id"], datetime.fromtimestamp(v.get("date", 0), TZ).strftime("%d/%m %H:%M"), (v.get("text") or "")[:20])
                achou[c["id"]] = f"{c.get('type')} | {c.get('title') or c.get('first_name') or ''} | {c.get('username') or ''}"
    for i, nome in achou.items():
        print("CHAT ID:", i, "|", nome)
    if not achou:
        print("Nenhuma conversa ainda: mande um oi para o bot.")


if __name__ == "__main__":
    a = sys.argv[1:] or [""]
    if a[0] == "coletar": cmd_coletar()
    elif a[0] == "abrir": cmd_abrir(a[1:])
    elif a[0] == "previa": cmd_previa(a[1])
    elif a[0] == "enviar": cmd_enviar()
    elif a[0] == "chatid": cmd_chatid()
    else: print(__doc__)
