"""Leitura dos dados para o painel. Mesmo papel do armazem.py, só que lendo.
Regra: sem dado = None (o painel mostra "sem leitura"). Nada é estimado aqui
sem dizer de onde veio (campo `fonte`/`nota`)."""
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "coletor"))
from config import BANCO, BRASILIA, CANAIS, CAPAS, PROJETO  # noqa: E402

PERIODOS = {"48h": 2, "7d": 7, "28d": 28, "90d": 90}
INTERVALO_MIN = 30


def conectar():
    db = sqlite3.connect(f"file:{BANCO}?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def utc(txt):
    return datetime.strptime(txt, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def agora():
    return datetime.now(timezone.utc)


# ---------- leitura manual do Studio (metricas/dados.json) ----------
# Na nuvem (espelho do Supabase) não há arquivos do PC: estes dois ficam preenchidos.
STUDIO_FIXO = None       # conteúdo de metricas/dados.json vindo da tabela studio_leitura
CAPAS_EXISTENTES = None  # caminhos de capa já no Storage


def studio_arquivo():
    caminho = PROJETO / "metricas" / "dados.json"
    return json.loads(caminho.read_text(encoding="utf-8")) if caminho.exists() else None


def studio():
    d = STUDIO_FIXO if STUDIO_FIXO is not None else studio_arquivo()
    if not d:
        return {}
    return {"lido_em": d.get("atualizado_em"), "fonte": d.get("fonte"),
            "canais": {c["id"]: c for c in d.get("canais", [])}}


MAPA_CAPAS = None        # capas_programadas.json vindo do Supabase (só o PC tem o arquivo)


def mapa_capas_programadas():
    if MAPA_CAPAS is not None:
        return MAPA_CAPAS
    arq = Path(__file__).resolve().parent.parent / "coletor" / "capas_programadas.json"
    return json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}


def capa_existe(rel):
    if CAPAS_EXISTENTES is not None:
        return rel in CAPAS_EXISTENTES
    return (CAPAS / rel).exists()


# ---------- estado das coletas ----------
def estado(db):
    linhas = db.execute("""SELECT c.* FROM coletas c JOIN (SELECT canal, plataforma, MAX(id) id
                           FROM coletas GROUP BY 1,2) u USING(id)""").fetchall()
    ultimas = [dict(r) for r in linhas]
    ok = [r["fim"] for r in ultimas if r["ok"]]
    ultima = max(ok) if ok else None
    primeira = db.execute("SELECT MIN(hora) h FROM canal_snap").fetchone()["h"]
    return {"ultima_coleta": ultima, "inicio_coleta": primeira,
            "intervalo_min": INTERVALO_MIN,
            "proxima": iso(utc(ultima) + timedelta(minutes=INTERVALO_MIN)) if ultima else None,
            "coletas": ultimas}


# ---------- snapshots ----------
def snaps(db, canal, plat, desde=None):
    q = "SELECT * FROM canal_snap WHERE canal=? AND plataforma=?"
    args = [canal, plat]
    if desde:
        q += " AND hora>=?"
        args.append(iso(desde))
    return [dict(r) for r in db.execute(q + " ORDER BY hora", args)]


def ultimo_snap(db, canal, plat):
    r = db.execute("SELECT * FROM canal_snap WHERE canal=? AND plataforma=? ORDER BY hora DESC LIMIT 1",
                   (canal, plat)).fetchone()
    return dict(r) if r else None


def snap_em(db, canal, plat, momento):
    """Snapshot mais próximo ANTES de `momento` (None se a coleta não cobre)."""
    r = db.execute("""SELECT * FROM canal_snap WHERE canal=? AND plataforma=? AND hora<=?
                      ORDER BY hora DESC LIMIT 1""", (canal, plat, iso(momento))).fetchone()
    return dict(r) if r else None


def delta_periodo(db, canal, plat, dias, campo="views_total"):
    """Crescimento nos últimos `dias` pelos snapshots; None se a coleta não cobre."""
    fim = ultimo_snap(db, canal, plat)
    ini = snap_em(db, canal, plat, agora() - timedelta(days=dias))
    if not fim or not ini or fim[campo] is None or ini[campo] is None:
        return None
    return fim[campo] - ini[campo]


def yt_dias(db, canal, dias):
    corte = (agora().astimezone(BRASILIA) - timedelta(days=dias)).strftime("%Y-%m-%d")
    return [dict(r) for r in db.execute(
        "SELECT * FROM yt_dia WHERE canal=? AND dia>? ORDER BY dia", (canal, corte))]


def soma(linhas, k):
    vals = [r[k] for r in linhas if r.get(k) is not None]
    return sum(vals) if vals else None


# ---------- resumo por canal ----------
def resumo_plataforma(db, canal, plat):
    s = ultimo_snap(db, canal, plat)
    if not s:
        return None
    contagem = {r["status"]: r["n"] for r in db.execute(
        "SELECT status, COUNT(*) n FROM videos WHERE canal=? AND plataforma=? GROUP BY 1",
        (canal, plat))}
    out = {
        "seguidores": s["seguidores"], "views_total": s["views_total"],
        "curtidas_total": s["curtidas_total"], "comentarios_total": s["comentarios_total"],
        "compart_total": s["compart_total"], "salvos_total": s["salvos_total"],
        "videos_total": s["videos_total"], "publicados": contagem.get("publicado", 0),
        "programados": contagem.get("programado", 0), "lido_em": s["hora"],
        "views_24h": delta_periodo(db, canal, plat, 1),
        "seguidores_24h": delta_periodo(db, canal, plat, 1, "seguidores"),
    }
    if plat == "yt":
        d7, d28 = yt_dias(db, canal, 7), yt_dias(db, canal, 28)
        out["views_7d"] = soma(d7, "views")
        out["views_7d_fonte"] = "YouTube Analytics (dias fechados, atraso de 2 a 3 dias)"
        out["curtidas_7d"] = soma(d7, "curtidas")
        com_v = [r for r in d28 if r["views"] and r["media_pct"] is not None]
        out["retencao_28d"] = (round(sum(r["media_pct"] * r["views"] for r in com_v)
                                     / sum(r["views"] for r in com_v), 1) if com_v else None)
        ult = db.execute("SELECT MAX(dia) d FROM yt_dia WHERE canal=?", (canal,)).fetchone()["d"]
        out["analytics_ate"] = ult
    else:
        out["views_7d"] = delta_periodo(db, canal, plat, 7)
        out["views_7d_fonte"] = ("coleta do painel" if out["views_7d"] is not None
                                 else "a coleta ainda não cobre 7 dias")
        out["curtidas_7d"] = delta_periodo(db, canal, plat, 7, "curtidas_total")
        out["retencao_28d"] = None
    return out


def resumo(db):
    st = studio()
    canais = []
    for c in CANAIS:
        sc = st.get("canais", {}).get(c["id"], {})
        canais.append({"id": c["id"], "nome": c["nome"], "tt_arroba": "@" + c["tt"] if c.get("tt") else None,
                       "yt_canal": c["yt_canal"],
                       "yt": resumo_plataforma(db, c["id"], "yt"),
                       "tt": resumo_plataforma(db, c["id"], "tt"),
                       "studio": {"lido_em": st.get("lido_em"), "youtube": sc.get("youtube"),
                                  "tiktok": sc.get("tiktok"), "situacao": sc.get("situacao")}})
    return {"estado": estado(db), "canais": canais}


# ---------- série do gráfico ----------
def serie(db, canal, plat, periodo):
    dias = PERIODOS.get(periodo, 7)
    desde = agora() - timedelta(days=dias)
    pts_snap = snaps(db, canal, plat, desde - timedelta(hours=1))
    horaria = []
    for a, b in zip(pts_snap, pts_snap[1:]):
        if a["views_total"] is None or b["views_total"] is None:
            continue
        inter = lambda s: sum(s[k] or 0 for k in ("curtidas_total", "comentarios_total",
                                                 "compart_total", "salvos_total"))
        horaria.append({"t": b["hora"], "views": max(0, b["views_total"] - a["views_total"]),
                        "interacoes": max(0, inter(b) - inter(a)),
                        "seguidores": (b["seguidores"] - a["seguidores"]
                                       if a["seguidores"] is not None and b["seguidores"] is not None
                                       else None),
                        "min": round((utc(b["hora"]) - utc(a["hora"])).total_seconds() / 60)})
    # pico por hora do dia (Brasília), só com dados da coleta
    por_hora = defaultdict(int)
    for p in horaria:
        por_hora[utc(p["t"]).astimezone(BRASILIA).hour] += p["views"]
    cobertura_h = (sum(p["min"] for p in horaria) / 60) if horaria else 0
    pico = None
    if cobertura_h >= 24 and any(por_hora.values()):
        h = max(por_hora, key=por_hora.get)
        pico = {"hora": h, "views": por_hora[h]}
    diaria = []
    if plat == "yt" and periodo != "48h":
        for r in yt_dias(db, canal, dias):
            diaria.append({"t": r["dia"], "views": r["views"],
                           "interacoes": (r["curtidas"] or 0) + (r["comentarios"] or 0)
                           + (r["compartilhamentos"] or 0),
                           "seguidores": (r["inscritos_ganhos"] or 0) - (r["inscritos_perdidos"] or 0),
                           "media_pct": r["media_pct"]})
    elif periodo != "48h":
        por_dia = defaultdict(lambda: {"views": 0, "interacoes": 0, "seguidores": 0, "min": 0})
        for p in horaria:
            d = utc(p["t"]).astimezone(BRASILIA).strftime("%Y-%m-%d")
            for k in ("views", "interacoes", "min"):
                por_dia[d][k] += p[k]
            por_dia[d]["seguidores"] += p["seguidores"] or 0
        diaria = [{"t": d, **v, "parcial": v["min"] < 23 * 60} for d, v in sorted(por_dia.items())]
    return {"canal": canal, "plataforma": plat, "periodo": periodo,
            "granularidade": "hora" if periodo == "48h" else "dia",
            "pontos": horaria if periodo == "48h" else diaria,
            "horaria": horaria, "pico_horario": pico, "cobertura_horas": round(cobertura_h, 1),
            "inicio_coleta": estado(db)["inicio_coleta"],
            "fonte": ("YouTube Analytics por dia" if plat == "yt" and periodo != "48h"
                      else "diferença entre leituras do painel (a cada 30 min)")}


# ---------- vídeos ----------
MEDIA_MAX_PCT = 300  # tempo médio / duração acima disso = leitura não confiável
def videos(db, canal, plat):
    linhas = db.execute("""
      SELECT v.*, s.hora lido_em, s.views, s.curtidas, s.comentarios, s.compartilhamentos, s.salvos,
             t.media_pct, t.media_s
      FROM videos v
      LEFT JOIN video_snap s ON s.plataforma=v.plataforma AND s.video_id=v.video_id
           AND s.hora=(SELECT MAX(hora) FROM video_snap x WHERE x.plataforma=v.plataforma AND x.video_id=v.video_id)
      LEFT JOIN yt_video_total t ON v.plataforma='yt' AND t.video_id=v.video_id
      WHERE v.canal=? AND v.plataforma=?""", (canal, plat)).fetchall()
    corte = iso(agora() - timedelta(hours=24))
    out = []
    for r in linhas:
        d = dict(r)
        ant = db.execute("""SELECT views FROM video_snap WHERE plataforma=? AND video_id=? AND hora<=?
                            ORDER BY hora DESC LIMIT 1""", (plat, d["video_id"], corte)).fetchone()
        d["views_24h"] = (d["views"] - ant["views"]) if ant and d["views"] is not None else None
        d["capa"] = f"/capas/{d['capa']}" if d.get("capa") else None
        # Tempo médio acima de 3 voltas completas não é plausível (ex.: 1.808 s num vídeo de 28 s
        # com 16 views no YouTube Analytics). Guarda o bruto e trata como sem leitura confiável.
        if d.get("media_pct") is not None and d["media_pct"] > MEDIA_MAX_PCT:
            d["media_pct_bruto"], d["media_pct"], d["media_s"] = d["media_pct"], None, None
            d["media_aviso"] = "valor fora do possível no YouTube Analytics (poucas views)"
        out.append(d)
    out.sort(key=lambda v: (v["views"] is None, -(v["views"] or 0)))
    return out


def trafego(db, canal):
    yt = defaultdict(list)
    for r in db.execute("SELECT * FROM yt_trafego WHERE canal=? ORDER BY views DESC", (canal,)):
        yt[r["periodo"]].append({"origem": r["origem"], "views": r["views"]})
    sc = studio()
    tt = (sc.get("canais", {}).get(canal, {}).get("tiktok") or {}).get("origem")
    return {"yt": yt, "tt": {"origens": [{"origem": o, "pct": p} for o, p in tt] if tt else None,
                             "fonte": "TikTok Studio, leitura manual", "lido_em": sc.get("lido_em")}}


# ---------- metas ----------
def metas(db, canal):
    yt = resumo_plataforma(db, canal, "yt") or {}
    tt = resumo_plataforma(db, canal, "tt") or {}
    d28, d90 = yt_dias(db, canal, 28), yt_dias(db, canal, 90)
    views90 = soma(d90, "views")
    ganho28 = (soma(d28, "inscritos_ganhos") or 0) - (soma(d28, "inscritos_perdidos") or 0) if d28 else None
    ritmo_insc = ganho28 / 28 if ganho28 is not None else None
    ritmo_views = (soma(d28, "views") or 0) / 28 if d28 else None
    pub90 = db.execute("""SELECT COUNT(*) n FROM videos WHERE canal=? AND plataforma='yt'
                          AND status='publicado' AND publicado>=?""",
                       (canal, iso(agora() - timedelta(days=90)))).fetchone()["n"]

    def dias_ate(atual, alvo, ritmo):
        if atual is None:
            return None
        if atual >= alvo:
            return 0
        if not ritmo or ritmo <= 0:
            return None
        return round((alvo - atual) / ritmo)

    insc = yt.get("seguidores")
    youtube = {
        "fonte": "YouTube Data API + Analytics (90 dias até " + str(yt.get("analytics_ate")) + ")",
        "inscritos": insc, "views_90d": views90, "publicados_90d": pub90,
        "ritmo_inscritos_dia": round(ritmo_insc, 2) if ritmo_insc is not None else None,
        "ritmo_views_dia": round(ritmo_views) if ritmo_views is not None else None,
        "niveis": [
            {"nome": "Nível 1: recursos de fãs", "itens": [
                {"rotulo": "Inscritos", "atual": insc, "alvo": 500,
                 "dias": dias_ate(insc, 500, ritmo_insc)},
                {"rotulo": "Vídeos públicos em 90 dias", "atual": pub90, "alvo": 3, "dias": None},
                {"rotulo": "Views de Shorts em 90 dias", "atual": views90, "alvo": 3_000_000,
                 "projecao_90d": round(ritmo_views * 90) if ritmo_views else None}]},
            {"nome": "Nível 2: anúncios (monetização)", "itens": [
                {"rotulo": "Inscritos", "atual": insc, "alvo": 1000,
                 "dias": dias_ate(insc, 1000, ritmo_insc)},
                {"rotulo": "Views de Shorts em 90 dias", "atual": views90, "alvo": 10_000_000,
                 "projecao_90d": round(ritmo_views * 90) if ritmo_views else None}]}],
        "nota": "Views em 90 dias = todas as views do canal no Analytics (os canais só têm Shorts). "
                "Confirme no YouTube Studio > Ganhar dinheiro se o Nível 1 está liberado no Brasil.",
    }
    seg = tt.get("seguidores")
    ritmo_seg = None
    s24 = delta_periodo(db, canal, "tt", 1, "seguidores")
    if s24 is not None:
        ritmo_seg = s24
    views30 = delta_periodo(db, canal, "tt", 30)
    longos = db.execute("""SELECT COUNT(*) n FROM videos WHERE canal=? AND plataforma='tt'
                           AND duracao_s>=60""", (canal,)).fetchone()["n"]
    st = (studio().get("canais", {}).get(canal, {}).get("tiktok") or {})
    tiktok = {
        "fonte": "TikTok público (coleta do painel)",
        "seguidores": seg, "views_30d": views30,
        "views_7d_studio": st.get("views_7d"), "studio_lido_em": studio().get("lido_em"),
        "videos_1min": longos, "videos_total": tt.get("publicados"),
        "ritmo_seguidores_dia": ritmo_seg,
        "itens": [
            {"rotulo": "Seguidores", "atual": seg, "alvo": 10000,
             "dias": dias_ate(seg, 10000, ritmo_seg)},
            {"rotulo": "Views nos últimos 30 dias", "atual": views30, "alvo": 100_000,
             "nota": None if views30 is not None else "a coleta ainda não cobre 30 dias"},
            {"rotulo": "Vídeos com 1 min ou mais (só esses rendem)", "atual": longos,
             "alvo": None}],
        "nota": "Creator Rewards: 18+, 10 mil seguidores e 100 mil views em 30 dias; paga só "
                "vídeos com mais de 1 min. Confirme no TikTok Studio se está disponível para a conta.",
    }
    return {"canal": canal, "youtube": youtube, "tiktok": tiktok}


# ---------- planejamento ----------
def agenda(db, canal, inicio, fim):
    evs = []
    q = """SELECT v.*, (SELECT views FROM video_snap s WHERE s.plataforma=v.plataforma
           AND s.video_id=v.video_id ORDER BY hora DESC LIMIT 1) views
           FROM videos v WHERE (canal=? OR ?='todos')"""
    for r in db.execute(q, (canal, canal)):
        quando = r["programado_para"] if r["status"] == "programado" else r["publicado"]
        if not quando:
            continue
        if not (inicio <= quando[:10] <= fim):
            continue
        evs.append({"canal": r["canal"], "plataforma": r["plataforma"], "quando": quando,
                    "status": r["status"], "titulo": r["titulo"], "views": r["views"],
                    "capa": f"/capas/{r['capa']}" if r["capa"] else None, "url": r["url"],
                    "fonte": "coleta"})
    st = studio()
    ano = (st.get("lido_em") or "2026")[:4]
    mapa_capas = mapa_capas_programadas()
    for cid, c in st.get("canais", {}).items():
        if canal not in ("todos", cid):
            continue
        for txt in c.get("programados") or []:
            try:
                dm, hm, titulo = txt.split(" ", 2)
                dt = datetime.strptime(f"{ano}-{dm[3:5]}-{dm[:2]} {hm}", "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            q_iso = iso(dt.replace(tzinfo=BRASILIA))
            if inicio <= q_iso[:10] <= fim and dt.replace(tzinfo=BRASILIA) > agora():
                capa = None
                arq = mapa_capas.get(cid, {}).get(f"{dm} {hm}")
                if arq and capa_existe(f"local/{cid}/{arq.replace('/', '__')}"):
                    capa = f"/capas/local/{cid}/{arq.replace('/', '__')}"
                evs.append({"canal": cid, "plataforma": "studio", "quando": q_iso,
                            "status": "programado", "titulo": titulo, "views": None,
                            "capa": capa, "url": None,
                            "fonte": "Studio, leitura manual de " + str(st.get("lido_em"))[:10]})
    evs.sort(key=lambda e: e["quando"])
    return evs
