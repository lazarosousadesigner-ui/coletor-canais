"""YouTube: Data API (vídeos, stats, inscritos) + Analytics (dias, tráfego, retenção)."""
import re
import urllib.request
from datetime import date, timedelta

from config import CAPAS
import yt_oauth as yt  # OAuth: segredos em variável de ambiente (Actions) ou arquivos do PC

ORIGENS = {
    "SHORTS": "Feed de Shorts", "YT_SEARCH": "Pesquisa", "YT_CHANNEL": "Página do canal",
    "SUBSCRIBER": "Inscritos", "YT_OTHER_PAGE": "Outras páginas", "EXT_URL": "Externo",
    "NO_LINK_OTHER": "Direto/sem link", "NOTIFICATION": "Notificações",
    "RELATED_VIDEO": "Vídeos sugeridos", "PLAYLIST": "Playlists", "HASHTAGS": "Hashtags",
    "SOUND_PAGE": "Página do som", "END_SCREEN": "Tela final", "ANNOTATION": "Cards",
    "YT_PLAYLIST_PAGE": "Playlists", "CAMPAIGN_CARD": "Campanha", "LIVE_REDIRECT": "Live",
}


def consultar(url, params, cab):
    return yt.consultar(url, params, cab)


def duracao(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def baixar_capa(video_id, miniaturas=None, renovar=False, armazem=None):
    """Miniatura do vídeo. A API (snippet.thumbnails) devolve URLs assinadas que
    valem também para vídeos programados/privados; a vertical vem em
    'shortsAspectRatio'. Programados são baixados de novo a cada coleta (a capa
    ainda pode mudar no Studio)."""
    destino = CAPAS / "yt" / f"{video_id}.jpg"
    if not renovar and destino.exists() and destino.stat().st_size > 2000:
        return f"yt/{video_id}.jpg"
    if not renovar and armazem is not None and armazem.tem_capa(f"yt/{video_id}.jpg"):
        return f"yt/{video_id}.jpg"  # já está no Storage (coleta na nuvem)
    destino.parent.mkdir(parents=True, exist_ok=True)
    miniaturas = miniaturas or {}
    urls = [miniaturas[k]["url"] for k in ("shortsAspectRatio", "maxres", "standard", "high")
            if k in miniaturas]
    urls += [f"https://i.ytimg.com/vi/{video_id}/{n}.jpg" for n in ("oardefault", "maxresdefault", "hqdefault")]
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                dados = r.read()
            if len(dados) > 2000:
                destino.write_bytes(dados)
                return f"yt/{video_id}.jpg"
        except Exception:
            continue
    return None


def num(x):
    return int(x) if x is not None else None


def coletar(canal, armazem, hora):
    cab = yt.acesso(canal["yt_token"])
    cid = canal["yt_canal"]
    info = consultar(yt.API + "channels",
                     {"part": "snippet,statistics,contentDetails", "id": cid}, cab)
    if not info.get("items"):
        raise RuntimeError(f"canal {cid} não encontrado com o token {canal['yt_token']}")
    item = info["items"][0]
    est = item["statistics"]
    uploads = item["contentDetails"]["relatedPlaylists"]["uploads"]

    ids, pagina = [], None
    while True:
        p = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50}
        if pagina:
            p["pageToken"] = pagina
        try:
            r = consultar(yt.API + "playlistItems", p, cab)
        except RuntimeError as e:
            if "playlistNotFound" in str(e) or "cannot be found" in str(e):  # canal sem nenhum vídeo (a mensagem do Google vem cortada)
                break
            raise
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        pagina = r.get("nextPageToken")
        if not pagina:
            break

    videos = []
    for i in range(0, len(ids), 50):
        r = consultar(yt.API + "videos", {"part": "snippet,statistics,status,contentDetails",
                                          "id": ",".join(ids[i:i + 50])}, cab)
        for v in r.get("items", []):
            st, s = v.get("status", {}), v.get("statistics", {})
            priv = st.get("privacyStatus")
            status = ("programado" if priv == "private" and st.get("publishAt")
                      else "publicado" if priv == "public" else priv)
            publico = status == "publicado"
            videos.append({
                "video_id": v["id"], "titulo": v["snippet"]["title"],
                "publicado": v["snippet"].get("publishedAt") if publico else None,
                "status": status, "programado_para": st.get("publishAt"),
                "duracao_s": duracao(v.get("contentDetails", {}).get("duration")),
                "capa": baixar_capa(v["id"], v["snippet"].get("thumbnails"), renovar=status == "programado", armazem=armazem), "url": f"https://youtube.com/shorts/{v['id']}",
                "views": num(s.get("viewCount")) if publico else None,
                "curtidas": num(s.get("likeCount")) if publico else None,
                "comentarios": num(s.get("commentCount")) if publico else None,
                "compartilhamentos": None, "salvos": None,
            })

    if canal.get("yt_publico"):  # canal sem token próprio: só dados públicos, sem Analytics
        armazem.gravar_leitura(hora, canal["id"], "yt", {
            "seguidores": num(est.get("subscriberCount")),
            "videos_total": num(est.get("videoCount")), "curtidas_total": None,
        }, videos)
        return len(videos)

    hoje = date.today()
    base = {"ids": "channel==" + cid, "endDate": str(hoje)}
    # Compartilhamentos e retenção por vídeo (vida toda)
    tot = consultar(yt.ANALYTICS, {**base, "startDate": "2020-01-01", "dimensions": "video",
                                   "metrics": "views,shares,averageViewPercentage,"
                                              "averageViewDuration,subscribersGained",
                                   "sort": "-views", "maxResults": 200}, cab)
    por_video = []
    for row in tot.get("rows", []) or []:
        por_video.append({"video_id": row[0], "views": row[1], "compartilhamentos": row[2],
                          "media_pct": row[3], "media_s": row[4], "inscritos_ganhos": row[5]})
    shares = {d["video_id"]: d["compartilhamentos"] for d in por_video}
    for v in videos:
        if v["status"] == "publicado" and v["video_id"] in shares:
            v["compartilhamentos"] = shares[v["video_id"]]

    armazem.gravar_leitura(hora, canal["id"], "yt", {
        "seguidores": num(est.get("subscriberCount")),
        "videos_total": num(est.get("videoCount")), "curtidas_total": None,
    }, videos)
    armazem.gravar_yt_video_total(canal["id"], por_video)

    dias = consultar(yt.ANALYTICS, {**base, "startDate": str(hoje - timedelta(days=120)),
                                    "dimensions": "day", "sort": "day",
                                    "metrics": "views,likes,comments,shares,subscribersGained,"
                                               "subscribersLost,estimatedMinutesWatched,"
                                               "averageViewPercentage,averageViewDuration"}, cab)
    chaves = ["dia", "views", "curtidas", "comentarios", "compartilhamentos", "inscritos_ganhos",
              "inscritos_perdidos", "minutos", "media_pct", "media_s"]
    armazem.gravar_yt_dias(canal["id"], [dict(zip(chaves, r)) for r in dias.get("rows", []) or []])

    for periodo, n in (("7d", 7), ("28d", 28), ("90d", 90)):
        t = consultar(yt.ANALYTICS, {**base, "startDate": str(hoje - timedelta(days=n)),
                                     "dimensions": "insightTrafficSourceType",
                                     "metrics": "views", "sort": "-views"}, cab)
        armazem.gravar_yt_trafego(canal["id"], periodo,
                                  [(ORIGENS.get(o, o), v) for o, v in t.get("rows", []) or [] if v])
    return len(videos)
