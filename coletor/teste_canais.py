"""Testes da lista de canais (sem rede): python -m unittest teste_canais -v"""
import os
import unittest
from unittest import mock

import config as c


class ListaDeCanais(unittest.TestCase):
    def test_tabela_ativos_na_ordem(self):
        linhas = [{"id": "b", "nome": "B", "tt_arroba": "@bb", "yt_canal": "UCb", "plataformas": ["yt", "tt"], "ordem": 1},
                  {"id": "a", "nome": "A", "tt_arroba": None, "yt_canal": "UCa", "plataformas": ["yt"], "ordem": 2}]
        resp = mock.MagicMock(); resp.__enter__.return_value.read.return_value = __import__("json").dumps(linhas).encode()
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "k"}), \
             mock.patch("urllib.request.urlopen", return_value=resp) as u:
            canais, origem = c.carregar_canais()
        self.assertIn("ativo=eq.true", u.call_args[0][0].full_url)  # só ativos, filtrado no servidor
        self.assertEqual([x["id"] for x in canais], ["b", "a"])
        self.assertEqual(canais[0]["tt"], "bb")                    # @ sai
        self.assertIsNone(canais[1]["tt"])                         # sem TikTok
        self.assertEqual(origem, "tabela (2)")

    def test_falha_usa_reserva(self):
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "k"}), \
             mock.patch("urllib.request.urlopen", side_effect=OSError("rede")):
            canais, origem = c.carregar_canais()
        self.assertEqual([x["id"] for x in canais], [x["id"] for x in c.CANAIS_PADRAO])
        self.assertTrue(origem.startswith("config (tabela indisponível"))

    def test_tabela_vazia_usa_reserva(self):
        resp = mock.MagicMock(); resp.__enter__.return_value.read.return_value = b"[]"
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "k"}), \
             mock.patch("urllib.request.urlopen", return_value=resp):
            canais, origem = c.carregar_canais()
        self.assertEqual(len(canais), len(c.CANAIS_PADRAO)); self.assertEqual(origem, "config (tabela vazia)")

    def test_token_proprio_publico_e_nenhum(self):
        with mock.patch.object(c, "_tem_token", side_effect=lambda n: n == "gta6"):
            self.assertEqual(c._completar({"id": "gta6"}), {"id": "gta6", "yt_token": "gta6", "yt_publico": False})
            novo = c._completar({"id": "novo"})
            self.assertEqual((novo["yt_token"], novo["yt_publico"]), ("gta6", True))  # só dados públicos
        with mock.patch.object(c, "_tem_token", return_value=False):
            self.assertIsNone(c._completar({"id": "novo"})["yt_token"])               # sem leitura


if __name__ == "__main__":
    unittest.main()
