#!/usr/bin/env python3
"""Radar de citações: procura o nome da Fran na internet e avisa no Slack.

Roda sem dependências externas (só a biblioteca padrão do Python 3.9+).

Variáveis de ambiente (todas opcionais):
  SLACK_WEBHOOK_URL  webhook de entrada do Slack para os avisos
  BRAVE_API_KEY      chave da Brave Search API (busca web mais completa)
  SERPAPI_KEY        chave da SerpAPI (resultados do Google)
  YOUTUBE_API_KEY    chave da YouTube Data API v3
  RADAR_DRY_RUN=1    não envia nada ao Slack, só mostra no terminal
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
DATA_FILE = ROOT / "data" / "mentions.json"
UA = "Mozilla/5.0 (compatible; radar-citacoes/1.0)"
TIMEOUT = 25


# ---------------------------------------------------------------- utilidades
def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text.lower()).strip()


def strip_tags(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", text or "")).strip()


def has_term(text_norm: str, term: str) -> bool:
    t = norm(term)
    return re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", text_norm) is not None


def canonical_url(url: str) -> str:
    p = urllib.parse.urlsplit(url.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref"))]
    host = p.netloc.lower().removeprefix("www.").removeprefix("m.")
    return urllib.parse.urlunsplit(("https", host, p.path.rstrip("/"), urllib.parse.urlencode(q), ""))


def fetch(url: str, headers: dict | None = None) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.6", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")


def fetch_json(url: str, headers: dict | None = None):
    return json.loads(fetch(url, {"Accept": "application/json", **(headers or {})}))


# ------------------------------------------------------------------- fontes
def _rss(url: str, fonte: str):
    root = ET.fromstring(fetch(url))
    for item in root.iter("item"):
        src = item.find("source")
        yield {
            "titulo": strip_tags(item.findtext("title", "")),
            "url": item.findtext("link", "").strip(),
            "trecho": strip_tags(item.findtext("description", "")),
            "data": item.findtext("pubDate", ""),
            "fonte": fonte,
            "veiculo": src.text if src is not None else "",
        }


def google_news(q):
    yield from _rss("https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"}), "Google Notícias")


def bing_web(q):
    yield from _rss("https://www.bing.com/search?" + urllib.parse.urlencode({"q": q, "format": "rss", "setlang": "pt-BR", "count": 50}), "Bing")


def bing_news(q):
    yield from _rss("https://www.bing.com/news/search?" + urllib.parse.urlencode({"q": q, "format": "rss", "setlang": "pt-BR"}), "Bing Notícias")


def duckduckgo(q):
    page = fetch("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q, "kl": "br-pt"}))
    for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', page, re.S):
        href = html.unescape(m.group(1))
        if "uddg=" in href:
            href = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("uddg", [href])[0])
        yield {"titulo": strip_tags(m.group(2)), "url": href, "trecho": strip_tags(m.group(3)), "data": "", "fonte": "DuckDuckGo"}


def reddit(q):
    d = fetch_json("https://www.reddit.com/search.json?" + urllib.parse.urlencode({"q": q, "sort": "new", "limit": 50}))
    for c in d.get("data", {}).get("children", []):
        p = c["data"]
        yield {"titulo": p.get("title", ""), "url": "https://www.reddit.com" + p.get("permalink", ""), "trecho": (p.get("selftext") or "")[:400],
               "data": dt.datetime.fromtimestamp(p.get("created_utc", 0), dt.timezone.utc).isoformat(), "fonte": "Reddit", "veiculo": "r/" + p.get("subreddit", "")}


def hacker_news(q):
    d = fetch_json("https://hn.algolia.com/api/v1/search_by_date?" + urllib.parse.urlencode({"query": q, "tags": "(story,comment)"}))
    for h in d.get("hits", []):
        yield {"titulo": h.get("title") or h.get("story_title") or "Comentário no Hacker News", "url": f"https://news.ycombinator.com/item?id={h['objectID']}",
               "trecho": strip_tags(h.get("comment_text") or "")[:400], "data": h.get("created_at", ""), "fonte": "Hacker News"}


def openalex(q):
    d = fetch_json("https://api.openalex.org/works?" + urllib.parse.urlencode({"search": q.strip('"'), "per-page": 50, "sort": "publication_date:desc"}))
    for w in d.get("results", []):
        autores = ", ".join(a["author"]["display_name"] for a in w.get("authorships", [])[:8])
        yield {"titulo": w.get("display_name") or "", "url": w.get("doi") or w.get("id"), "trecho": "Autores: " + autores,
               "data": w.get("publication_date", ""), "fonte": "OpenAlex (acadêmico)", "veiculo": ((w.get("primary_location") or {}).get("source") or {}).get("display_name", "")}


def crossref(q):
    d = fetch_json("https://api.crossref.org/works?" + urllib.parse.urlencode({"query.bibliographic": q.strip('"'), "rows": 40, "sort": "published", "order": "desc"}))
    for w in d.get("message", {}).get("items", []):
        autores = ", ".join(f"{a.get('given', '')} {a.get('family', '')}".strip() for a in w.get("author", [])[:8])
        parts = (w.get("published") or {}).get("date-parts", [[None]])[0]
        yield {"titulo": " ".join(w.get("title") or [""]), "url": w.get("URL", ""), "trecho": "Autores: " + autores,
               "data": "-".join(str(p) for p in parts if p), "fonte": "Crossref (acadêmico)", "veiculo": " ".join(w.get("container-title") or [])}


def brave(q):
    key = os.environ.get("BRAVE_API_KEY")
    if not key:
        return
    d = fetch_json("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": q, "count": 20, "country": "BR", "search_lang": "pt-br"}),
                   {"X-Subscription-Token": key})
    for r in d.get("web", {}).get("results", []):
        yield {"titulo": strip_tags(r.get("title", "")), "url": r.get("url", ""), "trecho": strip_tags(r.get("description", "")), "data": r.get("page_age", ""), "fonte": "Brave"}


def serpapi(q):
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        return
    d = fetch_json("https://serpapi.com/search.json?" + urllib.parse.urlencode({"q": q, "hl": "pt-BR", "gl": "br", "num": 50, "api_key": key}))
    for r in d.get("organic_results", []):
        yield {"titulo": r.get("title", ""), "url": r.get("link", ""), "trecho": r.get("snippet", ""), "data": r.get("date", ""), "fonte": "Google (SerpAPI)"}


def youtube(q):
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        return
    d = fetch_json("https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode({"part": "snippet", "q": q, "maxResults": 25, "order": "date", "type": "video", "key": key}))
    for it in d.get("items", []):
        s = it["snippet"]
        yield {"titulo": s.get("title", ""), "url": f"https://www.youtube.com/watch?v={it['id']['videoId']}", "trecho": s.get("description", ""),
               "data": s.get("publishedAt", ""), "fonte": "YouTube", "veiculo": s.get("channelTitle", "")}


TIPOS = {"pessoa": "cita você", "marca": "cita a studio2high", "perfil": "seu perfil/post", "registro": "cadastro de empresa"}

FONTES = [google_news, bing_web, bing_news, duckduckgo, reddit, hacker_news, openalex, crossref, brave, serpapi, youtube]
ACADEMICAS = {openalex, crossref}


# --------------------------------------------------------------- classificação
def classificar(item: dict):
    """Devolve (tipo, termos) ou None se o resultado não fala de você."""
    texto = norm(" ".join([item.get("titulo", ""), item.get("trecho", ""), item.get("url", ""), item.get("veiculo", "")]))
    if any(has_term(texto, t) for t in CONFIG["excluir"]):
        return None
    fortes = [t for t in CONFIG["termos_fortes"] if has_term(texto, t)]
    fracos = [t for t in CONFIG["termos_fracos"] if has_term(texto, t)]
    contexto = [t for t in CONFIG["contexto"] if has_term(texto, t)]
    marca = [t for t in CONFIG["termos_marca"] if has_term(texto, t)]
    host = urllib.parse.urlsplit(item.get("url", "")).netloc.lower()
    proprio = any(host.endswith(d) for d in CONFIG["dominios_proprios"]) or "frandecampos" in host
    url = item.get("url", "").lower()
    if fortes or (fracos and (contexto or marca)):
        termos = fortes + fracos + marca
        if "frandecampos" in url.split("?")[0]:
            return ("perfil", termos)  # seus próprios perfis e posts
        if "cnpj" in url or "empresas.serasaexperian" in url:
            return ("registro", termos)  # cadastros de empresa (CNPJ)
        return ("pessoa", termos)
    if marca and not proprio:
        return ("marca", marca)
    return None


def tom(item: dict) -> str:
    t = norm(item.get("titulo", "") + " " + item.get("trecho", ""))
    neg = ["golpe", "fraude", "denuncia", "processo", "reclamacao", "reclame aqui", "polemica", "critica", "calote", "investigacao", "presa", "acusada"]
    pos = ["premio", "destaque", "referencia", "parabens", "recomendo", "entrevista", "palestra", "convidada", "case de sucesso"]
    if any(w in t for w in neg):
        return "atenção"
    if any(w in t for w in pos):
        return "positivo"
    return "neutro"


# ------------------------------------------------------------------ dados
def load() -> dict:
    if DATA_FILE.exists():
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return {"atualizado_em": None, "varreduras": [], "mencoes": []}


def save(db: dict) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    db["mencoes"].sort(key=lambda m: m.get("encontrado_em", ""), reverse=True)
    DATA_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def mention_id(url: str) -> str:
    return hashlib.sha1(canonical_url(url).encode()).hexdigest()[:12]


# ------------------------------------------------------------------- slack
def slack(novas: list[dict], erros: list[str], total: int) -> None:
    hook = os.environ.get("SLACK_WEBHOOK_URL")
    hoje = dt.date.today().strftime("%d/%m/%Y")
    painel = os.environ.get("RADAR_PAINEL_URL", "")
    if novas:
        head = f":mag: *Radar de citações · {hoje}*\n{len(novas)} citaç{'ão nova' if len(novas) == 1 else 'ões novas'} esta semana ({total} no total)."
    else:
        head = f":mag: *Radar de citações · {hoje}*\nNenhuma citação nova esta semana ({total} no total)."
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": head}}]
    emoji = {"atenção": ":warning:", "positivo": ":sparkles:", "neutro": ":speech_balloon:"}
    for m in novas[:20]:
        titulo = m["titulo"][:150].replace("<", "‹").replace(">", "›").replace("|", "/") or m["url"]
        linha = f"{emoji[m['tom']]} *<{m['url']}|{titulo}>*\n_{m['fonte']}{' · ' + m['veiculo'] if m.get('veiculo') else ''}_ · {TIPOS.get(m['tipo'], m['tipo'])}"
        if m.get("trecho"):
            linha += f"\n> {m['trecho'][:220]}"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": linha}})
    if len(novas) > 20:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"…e mais {len(novas) - 20} no painel."}]})
    rodape = []
    if painel:
        rodape.append(f"<{painel}|Abrir o painel>")
    if erros:
        rodape.append(f"{len(erros)} fonte(s) falharam nesta rodada")
    if rodape:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": " · ".join(rodape)}]})
    payload = {"text": head, "blocks": blocks}
    if os.environ.get("RADAR_DRY_RUN") or not hook:
        print("\n[Slack não enviado: " + ("modo teste" if hook else "SLACK_WEBHOOK_URL não configurado") + "]")
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:3000])
        return
    req = urllib.request.Request(hook, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=TIMEOUT).read()
    print("Aviso enviado ao Slack.")


# -------------------------------------------------------------------- main
def main() -> int:
    db = load()
    conhecidas = {m["id"] for m in db["mencoes"]}
    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    novas, erros, vistos = [], [], 0
    for fonte in FONTES:
        buscas = [b for b in CONFIG["buscas"] if "studio2high" not in b.lower() or b.startswith('"')] if fonte in ACADEMICAS else CONFIG["buscas"]
        for q in buscas:
            try:
                for item in fonte(q) or []:
                    vistos += 1
                    if not item.get("url"):
                        continue
                    r = classificar(item)
                    if not r:
                        continue
                    mid = mention_id(item["url"])
                    if mid in conhecidas:
                        continue
                    conhecidas.add(mid)
                    m = {"id": mid, **item, "tipo": r[0], "termos": sorted(set(r[1])), "tom": tom(item), "encontrado_em": agora, "busca": q, "lida": False}
                    novas.append(m)
            except Exception as e:  # uma fonte fora do ar não derruba a varredura
                erros.append(f"{fonte.__name__}: {type(e).__name__}: {e}"[:200])
            time.sleep(1.2)
    db["mencoes"].extend(novas)
    db["atualizado_em"] = agora
    db["varreduras"].append({"em": agora, "resultados_vistos": vistos, "novas": len(novas), "erros": erros[:30]})
    db["varreduras"] = db["varreduras"][-60:]
    save(db)
    print(f"{vistos} resultados vistos, {len(novas)} citações novas, {len(erros)} erros.")
    for e in erros:
        print("  erro:", e)
    slack(novas, erros, len(db["mencoes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
