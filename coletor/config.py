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

# token = arquivo token_<nome>.json em %USERPROFILE%/.metricas-canais
CANAIS = [
    {"id": "gta6", "nome": "Vida Leonidense", "yt_token": "gta6",
     "yt_canal": "UC7PLljOUQzp0q1m1vtwbVNA", "tt": "vidaleonidense"},
    {"id": "arquiba90", "nome": "ARQUIBA90", "yt_token": "arquiba90",
     "yt_canal": "UC8qA4SwkvrBrPrDEia6GidQ", "tt": "arquiba.90"},
    {"id": "alemdalenda", "nome": "Além da Lenda", "yt_token": "arquiba90",
     "yt_canal": "UC5ZceQHywoAFX3KnSvtsRpg", "tt": "alemdalendatv"},
    {"id": "vellix", "nome": "Vellix Play", "yt_token": "vellix",
     "yt_canal": "UC1sUT8DXpVMwawUBaDZDKDQ", "tt": "vellix_play"},
]
