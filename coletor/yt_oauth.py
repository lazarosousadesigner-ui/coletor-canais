"""Acesso à API do YouTube (cópia do necessário de canais-dark/ferramentas/youtube.py).

De onde vêm os segredos, nesta ordem:
  1. Variáveis de ambiente (GitHub Actions):
       YT_CLIENT_SECRET_JSON  = conteúdo inteiro do client_secret.json
       YT_TOKEN_<NOME>        = conteúdo inteiro do token_<nome>.json
                                (ex.: YT_TOKEN_ARQUIBA90, YT_TOKEN_GTA6, YT_TOKEN_VELLIX)
  2. Arquivos no PC: %USERPROFILE%/.metricas-canais/client_secret.json e token_<nome>.json

O access token é renovado pelo refresh token a cada coleta, só em memória:
nada é gravado em disco nem no repositório.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PASTA = Path.home() / ".metricas-canais"
API = "https://www.googleapis.com/youtube/v3/"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"


class ErroYouTube(RuntimeError):
    pass


def _ler_json(variavel, arquivo):
    bruto = os.environ.get(variavel)
    if bruto:
        try:
            return json.loads(bruto)
        except json.JSONDecodeError:
            raise ErroYouTube(f"{variavel} não é um JSON válido (cole o conteúdo inteiro do arquivo)") from None
    if arquivo.exists():
        return json.loads(arquivo.read_text(encoding="utf-8"))
    raise ErroYouTube(f"falta {variavel} (ou o arquivo {arquivo})")


def cliente():
    dados = _ler_json("YT_CLIENT_SECRET_JSON", PASTA / "client_secret.json")
    return dados.get("installed") or dados.get("web") or dados


def token(nome):
    return _ler_json(f"YT_TOKEN_{nome.upper()}", PASTA / f"token_{nome}.json")


def chamar(url, dados=None, cabecalhos=None):
    pedido = urllib.request.Request(url, data=dados, headers=cabecalhos or {})
    try:
        with urllib.request.urlopen(pedido, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        corpo = e.read().decode("utf-8", "replace")
        if "invalid_grant" in corpo:
            raise ErroYouTube("token do YouTube vencido ou revogado (invalid_grant): "
                              "autorizar de novo com ferramentas/youtube.py auth") from None
        raise ErroYouTube(f"erro {e.code} do Google: {corpo[:400]}") from None


def acesso(nome):
    """Cabeçalho Authorization com um access token novo para o canal `nome`."""
    app, tk = cliente(), token(nome)
    if "refresh_token" not in tk:
        raise ErroYouTube(f"token de {nome} sem refresh_token")
    r = chamar("https://oauth2.googleapis.com/token", urllib.parse.urlencode({
        "client_id": app["client_id"], "client_secret": app["client_secret"],
        "refresh_token": tk["refresh_token"], "grant_type": "refresh_token",
    }).encode())
    return {"Authorization": "Bearer " + r["access_token"]}


def consultar(url, parametros, cabecalhos):
    return chamar(url + "?" + urllib.parse.urlencode(parametros), cabecalhos=cabecalhos)
