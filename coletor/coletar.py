"""Roda uma coleta completa (YouTube + TikTok dos 4 canais) e grava no SQLite.

Uso:  python coletar.py            (tudo)
      python coletar.py --so yt    (só YouTube)   --so tt (só TikTok)
      python coletar.py --canal arquiba90
      python coletar.py --destino nuvem   (GitHub Actions: só Supabase)
Destino padrão: 'ambos' (SQLite + Supabase) quando SUPABASE_URL e
SUPABASE_SERVICE_KEY existem no ambiente; senão 'local' (só SQLite).
O Agendador do Windows chama isto a cada 30 min (ver agendar.ps1).
"""
import argparse
import os
import sys
import time
import traceback

from armazem import Armazem, agora_utc
from config import BANCO, CANAIS, DADOS, LOGS, ORIGEM_CANAIS


# Repositório público (Actions): log sem números, títulos ou mensagens de erro.
# O detalhe completo fica só na tabela `coletas` do Supabase (privada).
DISCRETO = os.environ.get("LOG_DISCRETO") == "1"


def contagem(n):
    return "ok" if DISCRETO else f"{n} vídeos"


def falha(e):
    if not DISCRETO:
        return f"ERRO {e}"
    import re
    cod = re.search(r": (\d{3}) ", str(e))  # só o código HTTP, sem detalhes
    return f"ERRO ({type(e).__name__}{' ' + cod.group(1) if cod else ''})"


def erro_passageiro(e):
    import re
    return bool(re.search(r"\berro 5\d\d\b|\b(500|502|503|504)\b.*(backendError|INTERNAL|UNAVAILABLE|Internal error)", str(e)))


def log(msg):
    LOGS.mkdir(parents=True, exist_ok=True)
    linha = f"{agora_utc()} {msg}"
    print(linha, flush=True)
    with open(LOGS / f"coleta-{agora_utc()[:7]}.log", "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def trava():
    """Evita duas coletas ao mesmo tempo (trava vencida após 25 min)."""
    caminho = DADOS / "coleta.lock"
    DADOS.mkdir(parents=True, exist_ok=True)
    if caminho.exists() and time.time() - caminho.stat().st_mtime < 25 * 60:
        return None
    caminho.write_text(str(os.getpid()))
    return caminho


def copiar_capas_locais():
    """Copia as capas 3:4 dos programados do TikTok (mapa em capas_programadas.json)
    para dados/capas/local/<canal>/, que a API serve."""
    import json
    import shutil
    from config import AQUI, CAPAS, PROJETO
    arq = AQUI / "capas_programadas.json"
    if not arq.exists():  # só o PC tem o mapa
        return 0
    mapa = json.loads(arq.read_text(encoding="utf-8"))
    n = 0
    for canal, itens in mapa.items():
        if canal.startswith("_"):
            continue
        for caminho in itens.values():
            origem = PROJETO / caminho
            destino = CAPAS / "local" / canal / caminho.replace("/", "__")
            if origem.exists() and (not destino.exists() or destino.stat().st_mtime < origem.stat().st_mtime):
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origem, destino)
                n += 1
    return n


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--so", choices=["yt", "tt"])
    p.add_argument("--canal")
    p.add_argument("--destino", choices=["local", "nuvem", "ambos"])
    a = p.parse_args()
    import armazem_supabase as sbm
    destino = a.destino or ("ambos" if sbm.configurado() else "local")
    canais = [c for c in CANAIS if not a.canal or c["id"] == a.canal]
    lock = trava()
    if not lock:
        log("outra coleta em andamento; saindo")
        return 0
    falhas = 0
    nuvem = None
    if destino in ("nuvem", "ambos"):
        try:
            nuvem = sbm.ArmazemSupabase()
        except Exception as e:
            if destino == "nuvem":
                log(f"supabase: {falha(e)}")
                lock.unlink(missing_ok=True)
                return 1
            log(f"supabase indisponível, gravando só no SQLite: {falha(e)}")
    if destino == "nuvem":
        armazem = nuvem
    elif nuvem:
        armazem = sbm.ArmazemDuplo(Armazem(BANCO), nuvem)
    else:
        armazem = Armazem(BANCO)
    log(f"destino: {destino if nuvem or destino == 'local' else 'local'} · canais: {ORIGEM_CANAIS}")
    try:
        hora = agora_utc()[:16] + ":00Z"
        if destino != "nuvem":  # arquivos do PC (capas produzidas, leitura dos Studios)
            try:
                log(f"capas locais copiadas: {copiar_capas_locais()}")
            except Exception as e:
                log(f"capas locais: {falha(e)}")
            if nuvem:
                try:
                    log(f"capas locais enviadas ao Storage: {nuvem.enviar_capas_locais()}")
                    from config import PROJETO
                    import json
                    dj = PROJETO / "metricas" / "dados.json"
                    if dj.exists():
                        nuvem.gravar_studio(json.loads(dj.read_text(encoding="utf-8")))
                    from config import AQUI
                    mp = AQUI / "capas_programadas.json"
                    if mp.exists():
                        nuvem.gravar_studio(json.loads(mp.read_text(encoding="utf-8")), "capas_programadas")
                except Exception as e:
                    log(f"supabase (arquivos do PC): {falha(e)}")
        if a.so != "tt":
            import coleta_youtube
            for c in canais:
                if not c.get("yt_canal") or not c.get("yt_token"):  # sem canal ou sem token: segue
                    log(f"yt {c['id']}: sem leitura ({'sem canal' if not c.get('yt_canal') else 'sem token'})")
                    continue
                inicio = agora_utc()
                for tentativa in (1, 2):
                    try:
                        n = coleta_youtube.coletar(c, armazem, hora)
                        armazem.registrar_coleta(inicio, c["id"], "yt", True, itens=n)
                        log(f"yt {c['id']}: {contagem(n)}")
                        break
                    except (Exception, SystemExit) as e:
                        # Erro 5xx do Google (ex.: 500 backendError) costuma passar: tenta de novo 1 vez após 20 s.
                        if tentativa == 1 and erro_passageiro(e):
                            time.sleep(20)
                            continue
                        falhas += 1
                        armazem.registrar_coleta(inicio, c["id"], "yt", False, str(e)[:500])
                        log(f"yt {c['id']}: {falha(e)}")
                        break
        if a.so != "yt" and os.environ.get("COLETAR_TIKTOK", "1") != "0":
            import coleta_tiktok
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                nav = coleta_tiktok.abrir_navegador(pw)
                for c in canais:
                    if not c.get("tt"):
                        log(f"tt {c['id']}: sem leitura (sem perfil)")
                        continue
                    inicio = agora_utc()
                    for tentativa in (1, 2):
                        try:
                            n = coleta_tiktok.coletar(c, armazem, hora, nav)
                            armazem.registrar_coleta(inicio, c["id"], "tt", True, itens=n)
                            log(f"tt {c['id']}: {contagem(n)}")
                            break
                        except coleta_tiktok.ParcialError as e:
                            if tentativa == 2:
                                armazem.registrar_coleta(inicio, c["id"], "tt", True,
                                                         "parcial: " + str(e), e.itens)
                                log(f"tt {c['id']}: PARCIAL" + ("" if DISCRETO else f" {e}"))
                        except Exception as e:
                            if tentativa == 2:
                                falhas += 1
                                armazem.registrar_coleta(inicio, c["id"], "tt", False,
                                                         str(e)[:500])
                                log(f"tt {c['id']}: {falha(e)}")
                nav.close()
        if nuvem:
            avisos = getattr(armazem, "avisos", [])
            if DISCRETO and avisos:
                log(f"AVISO: {len(avisos)} falha(s) de gravação no Supabase")
            else:
                for aviso in avisos:
                    log(f"AVISO {aviso}")
            docs = None
            try:
                import publicar
                docs = publicar.publicar(nuvem)
                log("painel online atualizado")
            except Exception as e:
                falhas += destino == "nuvem"
                log(f"publicar painel: {falha(e)}")
            try:  # push para os membros (só números da coleta; texto do log sem números)
                import notificar
                log("push: " + notificar.notificar(nuvem.sb, (docs or {}).get("resumo"),
                                                   falhou=bool(falhas) or docs is None, docs=docs))
            except Exception as e:
                log(f"push: {falha(e)}")
    except Exception:
        log("ERRO GERAL " + (f"({sys.exc_info()[0].__name__})" if DISCRETO else traceback.format_exc()))
        falhas += 1
    finally:
        armazem.fechar()
        lock.unlink(missing_ok=True)
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
