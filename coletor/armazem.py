"""Camada de gravação. Hoje: SQLite local. Depois: trocar por Supabase
implementando a mesma classe (os coletores só falam com `Armazem`).

Horas sempre em UTC ISO ("2026-12-10T23:30:00Z").
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

ESQUEMA = """
CREATE TABLE IF NOT EXISTS coletas(
  id INTEGER PRIMARY KEY, inicio TEXT, fim TEXT, canal TEXT, plataforma TEXT,
  ok INTEGER, erro TEXT, itens INTEGER);
CREATE TABLE IF NOT EXISTS canal_snap(
  hora TEXT, canal TEXT, plataforma TEXT, seguidores INTEGER, views_total INTEGER,
  curtidas_total INTEGER, comentarios_total INTEGER, compart_total INTEGER,
  salvos_total INTEGER, videos_total INTEGER, videos_lidos INTEGER,
  PRIMARY KEY(hora, canal, plataforma));
CREATE TABLE IF NOT EXISTS videos(
  plataforma TEXT, video_id TEXT, canal TEXT, titulo TEXT, publicado TEXT,
  status TEXT, programado_para TEXT, duracao_s REAL, capa TEXT, url TEXT,
  fixado INTEGER DEFAULT 0, visto_em TEXT,
  PRIMARY KEY(plataforma, video_id));
CREATE TABLE IF NOT EXISTS video_snap(
  hora TEXT, plataforma TEXT, video_id TEXT, views INTEGER, curtidas INTEGER,
  comentarios INTEGER, compartilhamentos INTEGER, salvos INTEGER,
  PRIMARY KEY(hora, plataforma, video_id));
CREATE TABLE IF NOT EXISTS yt_dia(
  canal TEXT, dia TEXT, views INTEGER, curtidas INTEGER, comentarios INTEGER,
  compartilhamentos INTEGER, inscritos_ganhos INTEGER, inscritos_perdidos INTEGER,
  minutos REAL, media_pct REAL, media_s REAL, atualizado TEXT,
  PRIMARY KEY(canal, dia));
CREATE TABLE IF NOT EXISTS yt_trafego(
  canal TEXT, periodo TEXT, origem TEXT, views INTEGER, atualizado TEXT,
  PRIMARY KEY(canal, periodo, origem));
CREATE TABLE IF NOT EXISTS yt_video_total(
  video_id TEXT PRIMARY KEY, canal TEXT, views INTEGER, compartilhamentos INTEGER,
  media_pct REAL, media_s REAL, inscritos_ganhos INTEGER, atualizado TEXT);
CREATE INDEX IF NOT EXISTS ix_vsnap ON video_snap(plataforma, video_id, hora);
CREATE INDEX IF NOT EXISTS ix_csnap ON canal_snap(canal, plataforma, hora);
"""


def agora_utc():
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


COLUNAS_CANAL = ["hora", "canal", "plataforma", "seguidores", "views_total", "curtidas_total",
                 "comentarios_total", "compart_total", "salvos_total", "videos_total", "videos_lidos"]


def linha_canal(hora, canal, plataforma, perfil, videos):
    """Linha de canal_snap: perfil + somas dos vídeos públicos lidos."""
    publicos = [v for v in videos if v.get("views") is not None]

    def soma(k):
        vals = [v[k] for v in publicos if v.get(k) is not None]
        return sum(vals) if vals else None

    curtidas = perfil.get("curtidas_total")
    return {"hora": hora, "canal": canal, "plataforma": plataforma,
            "seguidores": perfil.get("seguidores"), "views_total": soma("views"),
            "curtidas_total": curtidas if curtidas is not None else soma("curtidas"),
            "comentarios_total": soma("comentarios"), "compart_total": soma("compartilhamentos"),
            "salvos_total": soma("salvos"), "videos_total": perfil.get("videos_total"),
            "videos_lidos": len(videos)}


class Armazem:
    """SQLite local (modo PC)."""
    def __init__(self, caminho):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(caminho, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(ESQUEMA)

    def fechar(self):
        self.db.close()

    @contextmanager
    def transacao(self):
        try:
            yield
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    # --- registro de cada coleta ---
    def registrar_coleta(self, inicio, canal, plataforma, ok, erro=None, itens=0):
        with self.transacao():
            self.db.execute(
                "INSERT INTO coletas(inicio,fim,canal,plataforma,ok,erro,itens) VALUES(?,?,?,?,?,?,?)",
                (inicio, agora_utc(), canal, plataforma, int(ok), erro, itens))

    # --- leitura de um canal numa plataforma (tudo de uma vez) ---
    def gravar_leitura(self, hora, canal, plataforma, perfil, videos):
        """perfil: seguidores, videos_total (None quando não lido).
        videos: dicts com video_id, titulo, publicado, status, programado_para,
        duracao_s, capa, url, fixado, views, curtidas, comentarios,
        compartilhamentos, salvos."""
        c = linha_canal(hora, canal, plataforma, perfil, videos)
        with self.transacao():
            self.db.execute(
                "INSERT OR REPLACE INTO canal_snap VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                tuple(c[k] for k in COLUNAS_CANAL))
            for v in videos:
                self.db.execute(
                    """INSERT INTO videos(plataforma,video_id,canal,titulo,publicado,status,
                       programado_para,duracao_s,capa,url,fixado,visto_em)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(plataforma,video_id) DO UPDATE SET titulo=excluded.titulo,
                       publicado=excluded.publicado,status=excluded.status,
                       programado_para=excluded.programado_para,duracao_s=excluded.duracao_s,
                       capa=COALESCE(excluded.capa,videos.capa),url=excluded.url,
                       fixado=excluded.fixado,visto_em=excluded.visto_em""",
                    (plataforma, v["video_id"], canal, v.get("titulo"), v.get("publicado"),
                     v.get("status"), v.get("programado_para"), v.get("duracao_s"),
                     v.get("capa"), v.get("url"), int(bool(v.get("fixado"))), hora))
                if v.get("views") is not None:
                    self.db.execute(
                        "INSERT OR REPLACE INTO video_snap VALUES(?,?,?,?,?,?,?,?)",
                        (hora, plataforma, v["video_id"], v.get("views"), v.get("curtidas"),
                         v.get("comentarios"), v.get("compartilhamentos"), v.get("salvos")))

    def tem_capa(self, caminho):
        from config import CAPAS
        f = CAPAS / caminho
        return f.exists() and f.stat().st_size > 2000

    def capa_salva(self, plataforma, video_id):
        r = self.db.execute("SELECT capa FROM videos WHERE plataforma=? AND video_id=?",
                            (plataforma, video_id)).fetchone()
        return r["capa"] if r else None

    # --- YouTube Analytics ---
    def gravar_yt_dias(self, canal, linhas):
        hora = agora_utc()
        with self.transacao():
            for d in linhas:
                self.db.execute(
                    "INSERT OR REPLACE INTO yt_dia VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (canal, d["dia"], d.get("views"), d.get("curtidas"), d.get("comentarios"),
                     d.get("compartilhamentos"), d.get("inscritos_ganhos"),
                     d.get("inscritos_perdidos"), d.get("minutos"), d.get("media_pct"),
                     d.get("media_s"), hora))

    def gravar_yt_trafego(self, canal, periodo, origens):
        hora = agora_utc()
        with self.transacao():
            self.db.execute("DELETE FROM yt_trafego WHERE canal=? AND periodo=?", (canal, periodo))
            for origem, views in origens:
                self.db.execute("INSERT INTO yt_trafego VALUES(?,?,?,?,?)",
                                (canal, periodo, origem, views, hora))

    def gravar_yt_video_total(self, canal, linhas):
        hora = agora_utc()
        with self.transacao():
            for d in linhas:
                self.db.execute(
                    "INSERT OR REPLACE INTO yt_video_total VALUES(?,?,?,?,?,?,?,?)",
                    (d["video_id"], canal, d.get("views"), d.get("compartilhamentos"),
                     d.get("media_pct"), d.get("media_s"), d.get("inscritos_ganhos"), hora))
