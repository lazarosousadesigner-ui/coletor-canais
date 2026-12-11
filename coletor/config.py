"""Configuração do coletor: canais, pastas e fuso."""
import os
from datetime import timedelta, timezone
from pathlib import Path

AQUI = Path(__file__).resolve().parent
PROJETO = AQUI.parent.parent  # canais-dark/

# Dados fora do OneDrive (SQLite + capas). Pode trocar com PAINEL_DADOS.
DADOS = Path(os.environ.get("PAINEL_DADOS", Path.home() / "painel-canais" / "dados"))
BANCO = DADOS / "painel.db"
CAPAS = DADOS / "capas"
LOGS = DADOS / "logs"

BRASILIA = timezone(timedelta(hours=-3))

# Chaves do Supabase no PC: arquivo fora do OneDrive e do repositório
# (C:\Users\<você>\painel-canais\supabase.env, linhas NOME=valor). No GitHub Actions
# vêm dos segredos. Variável já definida no ambiente tem prioridade.
# O mesmo vale para as chaves do push (push.env: VAPID_PRIVATE_KEY, VAPID_SUBJECT).
for _ENV in (DADOS.parent / "supabase.env", DADOS.parent / "push.env"):
    if _ENV.exists():
        for _l in _ENV.read_text(encoding="utf-8").splitlines():
            if "=" in _l and not _l.lstrip().startswith("#"):
                _k, _v = _l.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip())

# Tokens do YouTube por canal: nome do arquivo token_<nome>.json em %USERPROFILE%/.metricas-canais
# ou do segredo YT_TOKEN_<NOME> no GitHub. Fica aqui (e nos segredos), nunca na tabela.
YT_TOKENS = {"gta6": "gta6", "arquiba90": "arquiba90", "alemdalenda": "arquiba90", "vellix": "vellix"}

# Reserva: usada quando a tabela `canais` do Supabase não responde.
CANAIS_PADRAO = [
    {"id": "gta6", "nome": "Vida Leonidense", "yt_canal": "UC7PLljOUQzp0q1m1vtwbVNA", "tt": "vidaleonidense"},
    {"id": "arquiba90", "nome": "ARQUIBA90", "yt_canal": "UC8qA4SwkvrBrPrDEia6GidQ", "tt": "arquiba.90"},
    {"id": "alemdalenda", "nome": "Além da Lenda", "yt_canal": "UC5ZceQHywoAFX3KnSvtsRpg", "tt": "alemdalendatv"},
    {"id": "vellix", "nome": "Vellix Play", "yt_canal": "UC1sUT8DXpVMwawUBaDZDKDQ", "tt": "vellix_play"},
]


def _tem_token(nome):
    return bool(os.environ.get(f"YT_TOKEN_{nome.upper()}")) or (Path.home() / ".metricas-canais" / f"token_{nome}.json").exists()


def _completar(c):
    """Acrescenta o token do YouTube. Canal sem token próprio lê só os dados públicos
    (com o token de outro canal, sem Analytics); sem token nenhum, fica sem leitura do YouTube."""
    proprio = YT_TOKENS.get(c["id"])
    if proprio and _tem_token(proprio):
        return {**c, "yt_token": proprio, "yt_publico": False}
    outro = next((t for t in dict.fromkeys(YT_TOKENS.values()) if _tem_token(t)), None)
    return {**c, "yt_token": outro, "yt_publico": True}


def _da_tabela():
    import json
    import urllib.request
    url, chave = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not chave or os.environ.get("CANAIS_SO_CONFIG") == "1":
        return None
    pedido = urllib.request.Request(
        url.rstrip("/") + "/rest/v1/canais?select=id,nome,tt_arroba,yt_canal,plataformas,ordem"
        "&ativo=eq.true&order=ordem.asc", headers={"apikey": chave, "Authorization": f"Bearer {chave}"})
    with urllib.request.urlopen(pedido, timeout=15) as r:
        linhas = json.loads(r.read())
    canais = []
    for l in linhas:
        pl = l.get("plataformas") or ["yt", "tt"]
        canais.append({"id": l["id"], "nome": l["nome"],
                       "yt_canal": l.get("yt_canal") if "yt" in pl else None,
                       "tt": ((l.get("tt_arroba") or "").lstrip("@") or None) if "tt" in pl else None})
    return canais


def carregar_canais():
    """Lista de canais: tabela `canais` (só ativos, na ordem dela); se falhar ou vier vazia, config.
    Devolve (canais, origem) — a origem vai para o log sem nomes nem números."""
    try:
        t = _da_tabela()
        if t:
            return [_completar(c) for c in t], f"tabela ({len(t)})"
        origem = "config (sem tabela configurada)" if t is None else "config (tabela vazia)"
    except Exception as e:  # rede, tabela ausente, permissão: a coleta segue com a reserva
        origem = f"config (tabela indisponível: {type(e).__name__})"
    return [_completar(c) for c in CANAIS_PADRAO], origem


CANAIS, ORIGEM_CANAIS = carregar_canais()
