"""TikTok público: perfil + todos os vídeos via /api/post/item_list (Chrome headless)."""
import json
from datetime import datetime, timezone

from config import CAPAS

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def inteiro(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def abrir_navegador(pw):
    return pw.chromium.launch(headless=True, channel="chrome",
                              args=["--disable-blink-features=AutomationControlled"])


def ler_perfil(pagina):
    try:
        bruto = pagina.locator("#__UNIVERSAL_DATA_FOR_REHYDRATION__").inner_text(timeout=8000)
        info = json.loads(bruto)["__DEFAULT_SCOPE__"]["webapp.user-detail"]["userInfo"]
        return info.get("stats") or {}, info.get("statsV2") or {}
    except Exception:
        return {}, {}


def baixar_capa(contexto, armazem, item):
    vid = item["id"]
    destino = CAPAS / "tt" / f"{vid}.jpg"
    if destino.exists() and destino.stat().st_size > 2000:
        return f"tt/{vid}.jpg"
    if armazem.tem_capa(f"tt/{vid}.jpg"):
        return f"tt/{vid}.jpg"  # já está no Storage (coleta na nuvem)
    video = item.get("video") or {}
    for url in (video.get("originCover"), video.get("cover"), video.get("dynamicCover")):
        if not url:
            continue
        try:
            r = contexto.request.get(url, timeout=30000)
            if r.ok and len(r.body()) > 2000:
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(r.body())
                return f"tt/{vid}.jpg"
        except Exception:
            continue
    return armazem.capa_salva("tt", vid)


def coletar(canal, armazem, hora, navegador):
    arroba = canal["tt"]
    contexto = navegador.new_context(locale="pt-BR", user_agent=UA,
                                     viewport={"width": 1280, "height": 900})
    itens = {}

    def resposta(r):
        if "/api/post/item_list" in r.url:
            try:
                for it in r.json().get("itemList") or []:
                    itens[it["id"]] = it
            except Exception:
                pass

    try:
        pagina = contexto.new_page()
        pagina.on("response", resposta)
        pagina.goto(f"https://www.tiktok.com/@{arroba}", wait_until="domcontentloaded",
                    timeout=60000)
        pagina.wait_for_timeout(6000)
        stats, stats2 = ler_perfil(pagina)
        total = inteiro(stats2.get("videoCount")) or inteiro(stats.get("videoCount"))
        parado = 0
        for _ in range(80):
            antes = len(itens)
            pagina.mouse.wheel(0, 5000)
            pagina.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            pagina.wait_for_timeout(1800)
            if total and len(itens) >= total:
                break
            parado = parado + 1 if len(itens) == antes else 0
            if parado >= 6:
                break
        if not stats:
            raise RuntimeError(f"perfil @{arroba} não leu (título: {pagina.title()!r})")

        videos = []
        for it in itens.values():
            s, s2 = it.get("stats") or {}, it.get("statsV2") or {}
            pega = lambda k: inteiro(s2.get(k)) if s2.get(k) is not None else inteiro(s.get(k))
            criado = inteiro(it.get("createTime"))
            videos.append({
                "video_id": it["id"],
                "titulo": (it.get("desc") or "").strip(),
                "publicado": (datetime.fromtimestamp(criado, timezone.utc)
                              .strftime("%Y-%m-%dT%H:%M:%SZ") if criado else None),
                "status": "publicado", "programado_para": None,
                "duracao_s": inteiro((it.get("video") or {}).get("duration")),
                "capa": baixar_capa(contexto, armazem, it),
                "url": f"https://www.tiktok.com/@{arroba}/video/{it['id']}",
                "fixado": bool(it.get("isPinnedItem") or it.get("isPinned")),
                "views": pega("playCount"), "curtidas": pega("diggCount"),
                "comentarios": pega("commentCount"), "compartilhamentos": pega("shareCount"),
                "salvos": pega("collectCount"),
            })
        perfil = {
            "seguidores": inteiro(stats2.get("followerCount")) or inteiro(stats.get("followerCount")),
            "curtidas_total": inteiro(stats2.get("heartCount")) or inteiro(stats.get("heartCount")),
            "videos_total": total,
        }
        armazem.gravar_leitura(hora, canal["id"], "tt", perfil, videos)
        if total and len(videos) < total:
            raise ParcialError(f"leu {len(videos)} de {total} vídeos", len(videos))
        return len(videos)
    finally:
        contexto.close()


class ParcialError(RuntimeError):
    def __init__(self, msg, itens):
        super().__init__(msg)
        self.itens = itens
