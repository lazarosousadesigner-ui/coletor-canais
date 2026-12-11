"""Notificação push (Web Push/VAPID) para os membros depois de cada coleta.

Regras:
  - silêncio das 23h às 7h (Brasília);
  - só envia se os totais mudaram desde a última notificação enviada;
  - "Coleta com erro" no máximo uma vez a cada 6 h, sem detalhes (entre um aviso e outro,
    segue notificando o que mudou nos canais que foram lidos);
  - vídeo "fora da curva" (mais de 3× a média de views do canal na plataforma, publicado há até
    7 dias): um aviso por vídeo, uma vez só (fica marcado em push_estado.dados.fora_ja);
  - PC e nuvem podem rodar juntos: o último envio fica em push_estado (Supabase) e quem
    envia primeiro "reserva" o envio (PATCH condicionado), o outro desiste.

Variáveis: VAPID_PRIVATE_KEY, VAPID_SUBJECT (mailto:...). No PC vêm de
C:\\Users\\<você>\\painel-canais\\push.env (config.py lê). No GitHub Actions, dos secrets.

Uso manual:
  python notificar.py --teste                 manda uma notificação de teste para todas as inscrições
  python notificar.py --assinatura arq.json   manda o teste só para a inscrição do arquivo (teste local)
"""
import json
import os
import time
import urllib.parse
from datetime import datetime, timedelta

from config import BRASILIA

TITULO = "Canais atualizados"
TAG = "coleta"
URL = "/"
ERRO_INTERVALO = timedelta(hours=6)
FORA_FATOR = 3          # views acima de 3× a média do canal na plataforma
FORA_JANELA = timedelta(days=7)
FORA_MIN_BASE = 3       # precisa de pelo menos 3 outros vídeos para ter média
FORA_MIN_VIEWS = 100    # abaixo disso o "3×" é ruído
PLAT = {"yt": "YouTube", "tt": "TikTok"}
ID_ESTADO = "ultimo"


def configurado():
    return bool(os.environ.get("VAPID_PRIVATE_KEY") and os.environ.get("VAPID_SUBJECT"))


def silencio(agora):
    """23:00 até 06:59 no horário de Brasília."""
    h = agora.astimezone(BRASILIA).hour
    return h >= 23 or h < 7


# ---------- números ----------
def totais(resumo):
    """Somas dos 4 canais, iguais às do topo da Visão geral. None = sem leitura."""
    campos = {"yt_views": ("yt", "views_total"), "tt_views": ("tt", "views_total"),
              "yt_inscritos": ("yt", "seguidores"), "tt_seguidores": ("tt", "seguidores")}
    out = {}
    for nome, (plat, k) in campos.items():
        vals = [(c.get(plat) or {}).get(k) for c in (resumo or {}).get("canais", [])]
        vals = [v for v in vals if v is not None]
        out[nome] = sum(vals) if vals else None
    return out if any(v is not None for v in out.values()) else None


def numero(n):
    """1240 -> '1.240'; 31400 -> '31,4 mil'; 1250000 -> '1,2 mi' (pt-BR, sem arredondar para cima)."""
    a = abs(n)
    if a < 10_000:
        return f"{a:,}".replace(",", ".")
    if a < 1_000_000:
        return f"{int(a / 100) / 10:.1f}".replace(".", ",").replace(",0", "") + " mil"
    return f"{int(a / 100_000) / 10:.1f}".replace(".", ",").replace(",0", "") + " mi"


def _parte(d, um, varios, prefixo=""):
    sinal = "+" if d > 0 else "-"
    return f"{prefixo}{sinal}{numero(d)} {um if abs(d) == 1 else varios}"


def diferencas(antes, agora):
    """Lista de textos só com o que mudou, na ordem: views YT, views TT, inscritos, seguidores."""
    partes = []
    for k, rot in (("yt_views", ("YouTube ", "view", "views")), ("tt_views", ("TikTok ", "view", "views")),
                   ("yt_inscritos", ("", "inscrito", "inscritos")),
                   ("tt_seguidores", ("", "seguidor no TikTok", "seguidores no TikTok"))):
        a, b = (antes or {}).get(k), (agora or {}).get(k)
        if a is None or b is None or a == b:
            continue
        partes.append(_parte(b - a, rot[1], rot[2], rot[0]))
    return partes


# ---------- estado no Supabase ----------
def ler_estado(sb):
    r = sb.ler("push_estado", {"id": f"eq.{ID_ESTADO}"}, colunas="dados,enviado_em")
    return r[0] if r else None


def reservar(sb, estado, dados, agora):
    """Grava o novo estado só se ninguém gravou depois da nossa leitura. True = podemos enviar."""
    novo = {"dados": dados, "enviado_em": agora.isoformat()}
    if estado is None:
        _, r = sb._pedir("POST", "/rest/v1/push_estado?on_conflict=id", [{"id": ID_ESTADO, **novo}],
                         {"Prefer": "resolution=ignore-duplicates,return=representation"})
    else:
        filtro = urllib.parse.urlencode({"id": f"eq.{ID_ESTADO}", "enviado_em": f"eq.{estado['enviado_em']}"})
        _, r = sb._pedir("PATCH", f"/rest/v1/push_estado?{filtro}", novo,
                         {"Prefer": "return=representation"})
    return bool(r)


def decidir(estado, resumo, falhou, agora):
    """Devolve (motivo, dados_novos, notificacao). notificacao None = não envia."""
    dados = (estado or {}).get("dados") or {}
    if silencio(agora):
        return "silêncio noturno", None, None
    ultimo = dados.get("erro_em")
    if falhou and not (ultimo and agora - datetime.fromisoformat(ultimo) < ERRO_INTERVALO):
        return "erro", {**dados, "erro_em": agora.isoformat()}, {"title": "Coleta com erro",
                                                                  "body": "Abra o painel para ver os detalhes.",
                                                                  "tag": TAG, "url": URL}
    # erro já avisado há menos de 6 h: segue normal (o que mudou nos canais que leram ainda vale)
    tot = totais(resumo)
    if not tot:
        return "sem totais", None, None
    if not dados.get("totais"):
        return "primeira leitura (base gravada)", {**dados, "totais": tot}, None
    partes = diferencas(dados["totais"], tot)
    if not partes:
        return "sem mudança", None, None
    return "mudou", {**dados, "totais": tot}, {"title": TITULO, "body": " · ".join(partes),
                                                "tag": TAG, "url": URL}


# ---------- vídeo fora da curva ----------
def _quando(txt):
    try:
        d = datetime.fromisoformat(str(txt).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=BRASILIA)
    except (TypeError, ValueError):
        return None


def fora_da_curva(docs, agora, ja=()):
    """Vídeos recentes com views acima de FORA_FATOR × a média dos outros vídeos publicados do
    mesmo canal e plataforma. Devolve [(chave, notificação)], sem os já avisados."""
    nomes = {c.get("id"): c.get("nome") or c.get("id") for c in ((docs or {}).get("resumo") or {}).get("canais", [])}
    achados = []
    for k, vids in (docs or {}).items():
        if not k.startswith("videos:") or not isinstance(vids, list):
            continue
        _, cid, plat = k.split(":")
        pub = [v for v in vids if v.get("status") == "publicado" and v.get("views") is not None and _quando(v.get("publicado"))]
        for v in pub:
            chave = f"{plat}:{v.get('video_id')}"
            if chave in ja or agora - _quando(v["publicado"]) > FORA_JANELA or v["views"] < FORA_MIN_VIEWS:
                continue
            outros = [x["views"] for x in pub if x is not v]
            if len(outros) < FORA_MIN_BASE:
                continue
            media = sum(outros) / len(outros)
            if media <= 0 or v["views"] <= FORA_FATOR * media:
                continue
            vezes = f"{v['views'] / media:.1f}".replace(".", ",").replace(",0", "")
            titulo = (v.get("titulo") or "vídeo").strip()
            titulo = titulo if len(titulo) <= 60 else titulo[:59] + "…"
            achados.append((chave, {"title": f"Fora da curva: {nomes.get(cid, cid)}",
                                    "body": f"\u201c{titulo}\u201d tem {numero(v['views'])} views no {PLAT.get(plat, plat)}, {vezes}× a média do canal.",
                                    "tag": f"fora-{chave}", "url": f"/#/{cid}/metricas/{plat}"}))
    return achados


# ---------- envio ----------
def _vapid():
    from py_vapid import Vapid01
    return Vapid01.from_raw(os.environ["VAPID_PRIVATE_KEY"].strip().encode())


def enviar(inscricoes, notif, ao_sumir=None):
    """Manda para cada inscrição. Endpoint 404/410 (desinstalou, trocou de navegador) chama ao_sumir."""
    from pywebpush import WebPushException, webpush
    vapid, ok, sumiram = _vapid(), 0, 0
    claims = {"sub": os.environ["VAPID_SUBJECT"].strip()}
    def um(s):
        webpush({"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}},
                json.dumps(notif, ensure_ascii=False), vapid_private_key=vapid,
                vapid_claims=dict(claims), ttl=3 * 3600, headers={"Urgency": "normal"})

    for s in inscricoes:
        try:
            try:
                um(s)
            except WebPushException as e:
                # 404 às vezes é passageiro no FCM: tenta de novo antes de dar a inscrição como vencida
                if getattr(e.response, "status_code", None) != 404:
                    raise
                time.sleep(3)
                um(s)
            ok += 1
        except WebPushException as e:
            cod = getattr(e.response, "status_code", None)
            if cod in (404, 410):
                sumiram += 1
                if ao_sumir:
                    ao_sumir(s["endpoint"])
            else:
                raise RuntimeError(f"push recusado (HTTP {cod})") from None
    return ok, sumiram


def notificar(sb, resumo, falhou, agora=None, docs=None):
    """Chamado no fim da coleta. Devolve um texto curto (sem números nem títulos) para o log."""
    if not configurado():
        return "push não configurado"
    agora = agora or datetime.now(BRASILIA)
    estado = ler_estado(sb)
    motivo, dados, notif = decidir(estado, resumo, falhou, agora)
    # Fora da curva: fora do silêncio noturno (avisa de manhã), uma vez por vídeo.
    base = dados if dados is not None else dict((estado or {}).get("dados") or {})
    ja = list(base.get("fora_ja") or [])
    fora = [] if silencio(agora) or not docs else fora_da_curva(docs, agora, set(ja))
    if fora:
        dados = {**base, "fora_ja": (ja + [k for k, _ in fora])[-300:]}
        motivo = motivo if notif else "fora da curva"
    if dados is None:
        return motivo
    if not reservar(sb, estado, dados, agora):
        return "outro coletor já tratou esta coleta"
    avisos_fora = [n for _, n in fora]
    if len(avisos_fora) > 2:  # vários de uma vez (ex.: primeira coleta com a regra): um aviso só
        canais = list(dict.fromkeys(n["title"].split(": ", 1)[1] for n in avisos_fora))
        avisos_fora = [{"title": f"{len(avisos_fora)} vídeos fora da curva",
                        "body": "Acima de 3× a média do canal: " + ", ".join(canais) + ". Abra o painel para ver.",
                        "tag": "fora-varios", "url": URL}]
    notifs = ([notif] if notif else []) + avisos_fora
    if not notifs:
        return motivo
    inscricoes = sb.ler("push_inscricoes", colunas="endpoint,p256dh,auth")
    if not inscricoes:
        return "ninguém com o sino ligado"
    sumiram = 0
    for nt in notifs:
        _, s_ = enviar(inscricoes, nt, lambda ep: sb.apagar("push_inscricoes", {"endpoint": f"eq.{ep}"}))
        sumiram += s_
        if s_:
            inscricoes = sb.ler("push_inscricoes", colunas="endpoint,p256dh,auth")
    extra = ", fora da curva" if fora and notif else ""
    return f"enviado ({motivo}{extra})" + (", inscrição vencida apagada" if sumiram else "")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--teste", action="store_true")
    g.add_argument("--assinatura")
    a = p.parse_args()
    teste = {"title": "Teste do painel", "body": "As notificações dos canais estão ligadas.", "tag": TAG, "url": URL}
    if a.assinatura:
        s = json.load(open(a.assinatura, encoding="utf-8"))
        s = {"endpoint": s["endpoint"], "p256dh": s["keys"]["p256dh"], "auth": s["keys"]["auth"]} if "keys" in s else s
        print("enviadas: %d, vencidas: %d" % enviar([s], teste))
    else:
        from armazem_supabase import Supabase
        sb = Supabase()
        ins = sb.ler("push_inscricoes", colunas="endpoint,p256dh,auth")
        print("enviadas: %d, vencidas: %d" % enviar(ins, teste,
              lambda ep: sb.apagar("push_inscricoes", {"endpoint": f"eq.{ep}"})))
