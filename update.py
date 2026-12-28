import os, re, json, html, time, datetime as dt
from urllib.parse import quote
import requests, feedparser

UA = {"User-Agent": "Mozilla/5.0 (compatible; AgroDash/1.2)"}
PT = "hl=pt-BR&gl=BR&ceid=BR:pt-419"
EN = "hl=en-US&gl=US&ceid=US:en"
TOPICS = {
    "Soja": [("soja preço mercado Brasil", PT), ("soja Rio Grande do Sul safra", PT), ("soybean futures Brazil", EN)],
    "Milho": [("milho preço mercado Brasil", PT), ("corn futures Brazil crop", EN)],
    "Trigo": [("trigo preço mercado Brasil", PT), ("wheat futures prices", EN)],
    "Boi gordo": [("boi gordo arroba preço", PT), ("Brazil cattle beef exports", EN)],
    "Boi magro": [("boi magro bezerro reposição preço", PT)],
    "Leite": [("leite preço pago ao produtor", PT), ("Conseleite leite Rio Grande do Sul", PT)],
    "Geral": [("agronegócio dólar câmbio commodities", PT), ("crédito rural Plano Safra juros", PT),
              ("clima La Niña El Niño safra Sul do Brasil", PT)],
}
DIRECT = ["https://www.canalrural.com.br/feed/", "https://globorural.globo.com/rss/ultimas/feed.xml"]
KEYS = {"Soja": ["soja"], "Milho": ["milho"], "Trigo": ["trigo"], "Boi gordo": ["boi gordo", "arroba"],
        "Boi magro": ["boi magro", "bezerro", "reposição"], "Leite": ["leite", "lácteo"]}

SYMS = [
    ("Soja (CBOT em R$)", "ZS=F", "R$/saca 60kg", (60 / 27.2155) / 100, 2),
    ("Milho (CBOT em R$)", "ZC=F", "R$/saca 60kg", (60 / 25.4012) / 100, 2),
    ("Trigo (CBOT em R$)", "ZW=F", "R$/saca 60kg", (60 / 27.2155) / 100, 2),
    ("Boi gordo (CME em R$)", "LE=F", "R$/@ (ref. internacional)", (15 * 2.20462) / 100, 2),
    ("Leite (Classe III em R$)", "DC=F", "R$/litro (ref. internacional)", 1.032 / 45.3592, 3),
]
COMMS = ["Soja", "Milho", "Trigo", "Boi gordo", "Boi magro", "Leite"]
NOW = dt.datetime.now(dt.timezone.utc)
CUTOFF = NOW - dt.timedelta(days=4)
GROQ = "https://api.groq.com/openai/v1"


def fetch_news():
    items, seen = [], set()

    def add(com, e, lang, google):
        title = html.unescape(e.get("title", "")).strip()
        source = (e.get("source") or {}).get("title") or "Canal"
        if google:
            title = re.sub(r"\s+-\s+[^-]+$", "", title)
        key = re.sub(r"\W+", "", title.lower())[:60]
        if not title or key in seen:
            return
        p = e.get("published_parsed")
        d = dt.datetime(*p[:6], tzinfo=dt.timezone.utc) if p else None
        if d and d < CUTOFF:
            return
        seen.add(key)
        items.append({"commodity": com, "title": title, "source": source if google else (e.get("source", {}).get("title") or "Feed"),
                      "link": e.get("link", ""), "published": d.isoformat() if d else "", "lang": lang})

    for com, qs in TOPICS.items():
        for q, loc in qs:
            try:
                url = f"https://news.google.com/rss/search?q={quote(q + ' when:3d')}&{loc}"
                f = feedparser.parse(requests.get(url, headers=UA, timeout=25).content)
                for e in f.entries[:10]:
                    add(com, e, "EN" if loc == EN else "PT", True)
            except Exception as ex:
                print("erro feed", q, ex)
    for u in DIRECT:
        try:
            f = feedparser.parse(requests.get(u, headers=UA, timeout=25).content)
            for e in f.entries[:40]:
                txt = (e.get("title", "") + " " + e.get("summary", "")).lower()
                for com, ks in KEYS.items():
                    if any(k in txt for k in ks):
                        add(com, e, "PT", False)
                        break
        except Exception as ex:
            print("erro direto", u, ex)
    items.sort(key=lambda x: x["published"], reverse=True)
    out, cnt = [], {}
    for it in items:
        cnt[it["commodity"]] = cnt.get(it["commodity"], 0) + 1
        if cnt[it["commodity"]] <= 12:
            out.append(it)
    for i, it in enumerate(out, 1):
        it["id"] = f"n{i}"
    return out


def get_series(sym):
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                     params={"range": "1mo", "interval": "1d"}, headers=UA, timeout=25).json()
    res = r["chart"]["result"][0]
    out = []
    for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
        if c is not None:
            out.append((dt.datetime.fromtimestamp(ts, dt.timezone.utc).date(), c))
    return out


def fetch_quotes():
    out, fx = [], []
    try:
        fx = get_series("BRL=X")
    except Exception as ex:
        print("erro dólar", ex)

    def fx_on(d):
        v = None
        for dd, c in fx:
            if dd <= d:
                v = c
            else:
                break
        return v if v is not None else (fx[0][1] if fx else None)

    for name, sym, unit, k, nd in SYMS:
        try:
            conv = []
            for d, c in get_series(sym):
                f = fx_on(d)
                if f:
                    conv.append(c * k * f)
            if len(conv) < 2:
                raise ValueError("dados insuficientes")
            out.append({"name": name, "symbol": sym, "unit": unit, "price": round(conv[-1], nd),
                        "chg": (conv[-1] / conv[-2] - 1) * 100, "series": [round(c, nd) for c in conv]})
        except Exception as ex:
            print("erro cotação", sym, ex)
            out.append({"name": name, "symbol": sym, "unit": unit, "price": None, "chg": None, "series": []})

    if len(fx) >= 2:
        cl = [c for _, c in fx]
        out.append({"name": "Dólar", "symbol": "BRL=X", "unit": "R$", "price": round(cl[-1], 4),
                    "chg": (cl[-1] / cl[-2] - 1) * 100, "series": [round(c, 4) for c in cl]})
    else:
        out.append({"name": "Dólar", "symbol": "BRL=X", "unit": "R$", "price": None, "chg": None, "series": []})
    return out


def fetch_weather():
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": -27.36, "longitude": -53.39, "timezone": "America/Sao_Paulo", "forecast_days": 7,
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max"}, timeout=25).json()["daily"]
        return {"days": [{"date": r["time"][i], "tmax": r["temperature_2m_max"][i], "tmin": r["temperature_2m_min"][i],
                          "rain": r["precipitation_sum"][i], "prob": r["precipitation_probability_max"][i]}
                         for i in range(len(r["time"]))]}
    except Exception as ex:
        print("erro clima", ex)
        return {"days": []}


def list_models():
    """Descobre os modelos de texto disponíveis na conta Groq."""
    prefer = ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3-32b",
              "llama-3.1-8b-instant"]
    try:
        r = requests.get(GROQ + "/models", headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]}, timeout=30)
        if r.status_code != 200:
            print("erro lista modelos", r.status_code, r.text[:300])
            return prefer
        ids = [m["id"] for m in r.json().get("data", [])]
        print("Modelos disponíveis:", ids)
        bad = ["whisper", "guard", "tts", "playai", "orpheus", "embed", "safeguard"]
        ids = [i for i in ids if not any(b in i for b in bad)]
        ordered = [m for m in prefer if m in ids] + [i for i in ids if i not in prefer]
        return ordered or prefer
    except Exception as ex:
        print("erro lista modelos", ex)
        return prefer


def call_groq(messages, model, js=True):
    body = {"model": model, "messages": messages, "temperature": 0.3, "max_tokens": 3500}
    if js:
        body["response_format"] = {"type": "json_object"}
    r = None
    for t in range(2):
        r = requests.post(GROQ + "/chat/completions", headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]},
                          json=body, timeout=120)
        if r.status_code == 429 and t == 0:
            print("limite atingido, aguardando 30s")
            time.sleep(30)
            continue
        break
    if r.status_code != 200:
        print("erro Groq", model, r.status_code, r.text[:500])
        if js and r.status_code == 400:
            return call_groq(messages, model, False)
        raise RuntimeError(f"{model}: {r.status_code}")
    txt = r.json()["choices"][0]["message"]["content"] or ""
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ValueError("resposta sem JSON")
    return json.loads(m.group(0))


def analyze(news, quotes, weather):
    if not os.environ.get("GROQ_API_KEY"):
        return {"erro": "Chave GROQ_API_KEY não configurada."}
    q = "; ".join(f"{x['name']}: {x['price']} {x['unit']} ({x['chg']:.1f}%)" for x in quotes if x["price"] is not None)
    w = "; ".join(f"{d['date'][5:]}: {d['tmin']}-{d['tmax']}C {d['rain']}mm" for d in weather["days"])
    nw = []
    for c in COMMS + ["Geral"]:
        for n in [n for n in news if n["commodity"] == c][:6]:
            nw.append(f"{n['id']} [{c}] {n['title'][:130]} ({n['source']})")
    prompt = f"""Hoje é {dt.datetime.now().strftime('%d/%m/%Y')}. Você é analista sênior de commodities agrícolas para um produtor de Frederico Westphalen (RS), Brasil.
Use APENAS os dados abaixo. Não invente preços nem números. Se faltar dado, diga que é insuficiente e use confiança baixa.
As cotações são bolsas internacionais (CBOT/CME) convertidas para reais: referência, NÃO o preço físico pago no RS.
COTAÇÕES: {q}
CLIMA 7 DIAS: {w}
NOTÍCIAS (id [categoria] título):
""" + "\n".join(nw) + """

Responda SOMENTE JSON, em português do Brasil, neste formato:
{"resumo":"5 a 8 linhas com os pontos mais importantes do dia",
"cenarios":[{"commodity":"Soja|Milho|Trigo|Boi gordo|Boi magro|Leite","vies":"alta|baixa|lateral","confianca":0-100,
"leitura":"2-3 frases","raciocinio":["motivo 1","motivo 2"],"decisao":"o que o produtor pode considerar","fontes":["ids, ex: n3"]}],
"alertas":[{"nivel":"alto|medio|baixo","texto":"risco","fontes":["ids"]}],
"whatsapp":"mensagem de até 700 caracteres, com emojis, resumindo o dia e o viés de cada commodity"}
Inclua as 6 commodities em cenarios."""
    msgs = [{"role": "user", "content": prompt}]
    for model in list_models()[:5]:
        try:
            res = call_groq(msgs, model)
            if res.get("cenarios") or res.get("resumo"):
                print("IA OK com", model)
                return res
        except Exception as ex:
            print("erro IA", model, ex)
    return {"erro": "Falha ao gerar análise de IA hoje."}


def send_whatsapp(text):
    phone, key = os.environ.get("WHATSAPP_PHONE"), os.environ.get("CALLMEBOT_KEY")
    if not (phone and key and text):
        print("WhatsApp não configurado")
        return
    try:
        site = os.environ.get("SITE_URL", "")
        r = requests.get("https://api.callmebot.com/whatsapp.php",
                         params={"phone": phone, "text": (text[:900] + "\n\n" + site), "apikey": key}, timeout=60)
        print("WhatsApp:", r.status_code)
    except Exception as ex:
        print("erro whatsapp", ex)


if __name__ == "__main__":
    news, quotes, weather = fetch_news(), fetch_quotes(), fetch_weather()
    ai = analyze(news, quotes, weather)
    data = {"updated": NOW.isoformat(), "quotes": quotes, "weather": weather, "news": news, "ai": ai}
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    send_whatsapp(ai.get("whatsapp", ""))
    print("OK", len(news), "notícias")
