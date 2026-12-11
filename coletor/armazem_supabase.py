"""Gravação no Supabase (PostgREST + Storage), mesma interface do Armazem (SQLite).

Variáveis de ambiente:
  SUPABASE_URL          https://<ref>.supabase.co
  SUPABASE_SERVICE_KEY  chave service_role (só no coletor: GitHub Secrets ou PC; nunca no painel)
  PAINEL_ORIGEM         'pc' ou 'actions' (vai na tabela coletas)
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from armazem import COLUNAS_CANAL, agora_utc, linha_canal
from config import CAPAS

BUCKET = "capas"


def configurado():
    return bool(os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_KEY"))


class ErroSupabase(RuntimeError):
    pass


class Supabase:
    """Cliente REST mínimo (só biblioteca padrão)."""

    def __init__(self, url=None, chave=None):
        self.url = (url or os.environ["SUPABASE_URL"]).rstrip("/")
        self.chave = chave or os.environ["SUPABASE_SERVICE_KEY"]

    def _pedir(self, metodo, caminho, corpo=None, cabecalhos=None, bruto=False):
        cab = {"apikey": self.chave, "Authorization": "Bearer " + self.chave}
        cab.update(cabecalhos or {})
        dados = corpo if isinstance(corpo, (bytes, type(None))) else json.dumps(corpo).encode()
        if dados is not None and not bruto:
            cab.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.url + caminho, data=dados, headers=cab, method=metodo)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                txt = r.read()
                return r.headers, (json.loads(txt) if txt and not bruto else txt)
        except urllib.error.HTTPError as e:
            raise ErroSupabase(f"{metodo} {caminho.split('?')[0]}: {e.code} "
                               f"{e.read().decode('utf-8', 'replace')[:300]}") from None

    def upsert(self, tabela, linhas, chave):
        for i in range(0, len(linhas), 500):
            self._pedir("POST", f"/rest/v1/{tabela}?on_conflict={chave}", linhas[i:i + 500],
                        {"Prefer": "resolution=merge-duplicates,return=minimal"})

    def inserir(self, tabela, linhas):
        self._pedir("POST", f"/rest/v1/{tabela}", linhas, {"Prefer": "return=minimal"})

    def apagar(self, tabela, filtros):
        self._pedir("DELETE", f"/rest/v1/{tabela}?" + urllib.parse.urlencode(filtros),
                    cabecalhos={"Prefer": "return=minimal"})

    def ler(self, tabela, filtros=None, colunas="*", pagina=1000):
        """Lê tudo, paginando (o PostgREST devolve no máximo 1000 por vez)."""
        q = {"select": colunas, **(filtros or {})}
        todas, ini = [], 0
        while True:
            _, lote = self._pedir("GET", f"/rest/v1/{tabela}?" + urllib.parse.urlencode(q),
                                  cabecalhos={"Range-Unit": "items",
                                              "Range": f"{ini}-{ini + pagina - 1}"})
            todas += lote
            if len(lote) < pagina:
                return todas
            ini += pagina

    def enviar_arquivo(self, caminho, dados, tipo="image/jpeg"):
        self._pedir("POST", f"/storage/v1/object/{BUCKET}/{urllib.parse.quote(caminho)}", dados,
                    {"Content-Type": tipo, "x-upsert": "true", "Cache-Control": "max-age=3600"},
                    bruto=True)


def _bool(x):
    return None if x is None else bool(x)


class ArmazemSupabase:
    def __init__(self):
        self.sb = Supabase()
        self.origem = os.environ.get("PAINEL_ORIGEM", "pc")
        self.enviadas = {r["caminho"] for r in self.sb.ler("capas", colunas="caminho")}

    def fechar(self):
        pass

    # --- capas no Storage ---
    def tem_capa(self, caminho):
        return caminho in self.enviadas

    def enviar_capa(self, caminho, forcar=False):
        arq = CAPAS / caminho
        if not arq.exists() or (caminho in self.enviadas and not forcar):
            return False
        self.sb.enviar_arquivo(caminho, arq.read_bytes())
        self.sb.upsert("capas", [{"caminho": caminho, "enviado_em": agora_utc()}], "caminho")
        self.enviadas.add(caminho)
        return True

    def enviar_capas_locais(self):
        """Capas 3:4 dos programados do TikTok (copiadas pelo coletor do PC)."""
        n = 0
        pasta = CAPAS / "local"
        for arq in pasta.rglob("*.jpg") if pasta.exists() else []:
            n += self.enviar_capa(arq.relative_to(CAPAS).as_posix())
        return n

    def capa_salva(self, plataforma, video_id):
        r = self.sb.ler("videos", {"plataforma": f"eq.{plataforma}", "video_id": f"eq.{video_id}"},
                        colunas="capa")
        return r[0]["capa"] if r else None

    # --- coletas ---
    def registrar_coleta(self, inicio, canal, plataforma, ok, erro=None, itens=0):
        self.sb.inserir("coletas", [{"inicio": inicio, "fim": agora_utc(), "canal": canal,
                                     "plataforma": plataforma, "ok": bool(ok), "erro": erro,
                                     "itens": itens, "origem": self.origem}])

    # --- leitura de um canal ---
    def gravar_leitura(self, hora, canal, plataforma, perfil, videos):
        videos = list({v["video_id"]: v for v in videos}.values())  # sem repetidos no lote
        c = linha_canal(hora, canal, plataforma, perfil, videos)
        self.sb.upsert("canal_snap", [{k: c[k] for k in COLUNAS_CANAL}], "hora,canal,plataforma")
        base = lambda v: {"plataforma": plataforma, "video_id": v["video_id"], "canal": canal,
                          "titulo": v.get("titulo"), "publicado": v.get("publicado"),
                          "status": v.get("status"), "programado_para": v.get("programado_para"),
                          "duracao_s": v.get("duracao_s"), "url": v.get("url"),
                          "fixado": bool(v.get("fixado")), "visto_em": hora}
        # sem capa nesta leitura = não apaga a capa que já existe
        com = [{**base(v), "capa": v["capa"]} for v in videos if v.get("capa")]
        sem = [base(v) for v in videos if not v.get("capa")]
        if com:
            self.sb.upsert("videos", com, "plataforma,video_id")
        if sem:
            self.sb.upsert("videos", sem, "plataforma,video_id")
        snaps = [{"hora": hora, "plataforma": plataforma, "video_id": v["video_id"],
                  "views": v.get("views"), "curtidas": v.get("curtidas"),
                  "comentarios": v.get("comentarios"), "compartilhamentos": v.get("compartilhamentos"),
                  "salvos": v.get("salvos")} for v in videos if v.get("views") is not None]
        if snaps:
            self.sb.upsert("video_snap", snaps, "hora,plataforma,video_id")
        for v in videos:
            if v.get("capa"):
                self.enviar_capa(v["capa"], forcar=v.get("status") == "programado")

    # --- YouTube Analytics ---
    def gravar_yt_dias(self, canal, linhas):
        hora = agora_utc()
        if linhas:
            self.sb.upsert("yt_dia", [{**d, "canal": canal, "atualizado": hora} for d in linhas],
                           "canal,dia")

    def gravar_yt_trafego(self, canal, periodo, origens):
        hora = agora_utc()
        self.sb.apagar("yt_trafego", {"canal": f"eq.{canal}", "periodo": f"eq.{periodo}"})
        soma = {}
        for o, v in origens:  # duas origens do YouTube podem ter o mesmo rótulo (ex.: Playlists)
            soma[o] = soma.get(o, 0) + (v or 0)
        origens = list(soma.items())
        if origens:
            self.sb.upsert("yt_trafego", [{"canal": canal, "periodo": periodo, "origem": o,
                                           "views": v, "atualizado": hora} for o, v in origens],
                           "canal,periodo,origem")

    def gravar_yt_video_total(self, canal, linhas):
        hora = agora_utc()
        if linhas:
            self.sb.upsert("yt_video_total", [{**d, "canal": canal, "atualizado": hora} for d in linhas],
                           "video_id")

    # --- leitura manual dos Studios (só o PC tem o arquivo) ---
    def gravar_studio(self, dados, chave="atual"):
        self.sb.upsert("studio_leitura", [{"id": chave, "dados": dados, "enviado_em": agora_utc()}], "id")

    # --- documentos prontos para o painel ---
    def gravar_cache(self, docs):
        hora = agora_utc()
        self.sb.upsert("painel_cache", [{"chave": k, "dados": v, "atualizado": hora}
                                        for k, v in docs.items()], "chave")


class ArmazemDuplo:
    """PC: grava no SQLite (principal) e também no Supabase.
    Falha no Supabase não derruba a gravação local; fica registrada em `avisos`."""

    def __init__(self, local, nuvem):
        self.local, self.nuvem, self.avisos = local, nuvem, []

    def __getattr__(self, nome):
        if nome in ("tem_capa", "capa_salva"):
            return getattr(self.local, nome)
        f_local = getattr(self.local, nome, None)
        f_nuvem = getattr(self.nuvem, nome, None)

        def ambos(*a, **k):
            r = f_local(*a, **k) if f_local else None
            if f_nuvem:
                try:
                    f_nuvem(*a, **k)
                except Exception as e:  # noqa: BLE001
                    self.avisos.append(f"supabase.{nome}: {e}")
            return r
        return ambos


def janela(horas):
    return (datetime.now(timezone.utc) - timedelta(hours=horas)).strftime("%Y-%m-%dT%H:%M:%SZ")
