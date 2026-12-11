"""Monta os documentos do painel (os mesmos JSON da API local) e grava em painel_cache.

Fonte = Supabase (todas as coletas, PC e nuvem): baixa a fatia necessária para um
SQLite em memória e roda a mesma lógica de api/leitura.py. Assim o painel online
mostra exatamente o que o painel local mostraria.

Uso:  python publicar.py            (precisa de SUPABASE_URL e SUPABASE_SERVICE_KEY)
"""
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))  # repo do painel; no repo público leitura.py fica ao lado
import leitura  # noqa: E402
from armazem import ESQUEMA  # noqa: E402
from armazem_supabase import Supabase, janela  # noqa: E402
from config import CANAIS  # noqa: E402

TABELAS = {  # tabela: (colunas na ordem do SQLite, filtro, colunas de data/hora)
    "coletas": (["id", "inicio", "fim", "canal", "plataforma", "ok", "erro", "itens"],
                {"order": "id.desc", "limit": "400"}, ["inicio", "fim"]),
    "canal_snap": (["hora", "canal", "plataforma", "seguidores", "views_total", "curtidas_total",
                    "comentarios_total", "compart_total", "salvos_total", "videos_total", "videos_lidos"],
                   {"hora": f"gte.{janela(24 * 92)}"}, ["hora"]),
    "videos": (["plataforma", "video_id", "canal", "titulo", "publicado", "status", "programado_para",
                "duracao_s", "capa", "url", "fixado", "visto_em"], {},
               ["publicado", "programado_para", "visto_em"]),
    "video_snap": (["hora", "plataforma", "video_id", "views", "curtidas", "comentarios",
                    "compartilhamentos", "salvos"], {"hora": f"gte.{janela(27)}"}, ["hora"]),
    "yt_dia": (["canal", "dia", "views", "curtidas", "comentarios", "compartilhamentos",
                "inscritos_ganhos", "inscritos_perdidos", "minutos", "media_pct", "media_s",
                "atualizado"], {"dia": f"gte.{date.today() - timedelta(days=130)}"}, ["atualizado"]),
    "yt_trafego": (["canal", "periodo", "origem", "views", "atualizado"], {}, ["atualizado"]),
    "yt_video_total": (["video_id", "canal", "views", "compartilhamentos", "media_pct", "media_s",
                        "inscritos_ganhos", "atualizado"], {}, ["atualizado"]),
}


def z(txt):
    """'2026-12-10T23:45:00+00:00' (Postgres) -> '2026-12-10T23:45:00Z' (formato do SQLite)."""
    if not txt:
        return txt
    dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def espelho(sb):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(ESQUEMA)
    for tabela, (cols, filtro, datas) in TABELAS.items():
        linhas = sb.ler(tabela, filtro, colunas=",".join(cols))
        for r in linhas:
            for c in datas:
                r[c] = z(r.get(c))
        db.executemany(f"INSERT OR REPLACE INTO {tabela}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                       [tuple(r.get(c) for c in cols) for r in linhas])
    db.commit()
    pc = {r["id"]: r["dados"] for r in sb.ler("studio_leitura", colunas="id,dados")}
    leitura.STUDIO_FIXO = pc.get("atual") or {}
    leitura.MAPA_CAPAS = pc.get("capas_programadas") or {}
    leitura.CAPAS_EXISTENTES = {r["caminho"] for r in sb.ler("capas", colunas="caminho")}
    return db


def documentos(db):
    docs = {"resumo": leitura.resumo(db)}
    docs["estado"] = docs["resumo"]["estado"]
    for c in CANAIS:
        cid = c["id"]
        for plat in ("yt", "tt"):
            docs[f"videos:{cid}:{plat}"] = leitura.videos(db, cid, plat)
            for per in leitura.PERIODOS:
                docs[f"serie:{cid}:{plat}:{per}"] = leitura.serie(db, cid, plat, per)
        docs[f"trafego:{cid}"] = leitura.trafego(db, cid)
        docs[f"metas:{cid}"] = leitura.metas(db, cid)
    hoje = date.today()
    docs["agenda"] = leitura.agenda(db, "todos", str(hoje - timedelta(days=150)),
                                    str(hoje + timedelta(days=90)))
    return docs


def publicar(armazem_nuvem):
    db = espelho(armazem_nuvem.sb)
    docs = documentos(db)
    armazem_nuvem.gravar_cache(docs)
    return len(docs)


if __name__ == "__main__":
    from armazem_supabase import ArmazemSupabase
    print("documentos publicados:", publicar(ArmazemSupabase()))
