"""Testes do push (sem rede): python -m unittest teste_notificar -v"""
import os
import unittest
from datetime import datetime, timedelta
from unittest import mock

import notificar as n
from config import BRASILIA


def resumo(yt_v=1000, tt_v=5000, insc=10, seg=50):
    return {"canais": [{"yt": {"views_total": yt_v, "seguidores": insc}, "tt": {"views_total": tt_v, "seguidores": seg}},
                       {"yt": None, "tt": {"views_total": None, "seguidores": None}}]}


DIA = datetime(2026, 12, 11, 14, 30, tzinfo=BRASILIA)


class SbFalso:
    """Imita o PostgREST: push_estado com PATCH condicionado e inscrições."""
    def __init__(self, estado=None, inscricoes=()):
        self.estado = estado
        self.inscricoes = list(inscricoes)
        self.apagados = []

    def ler(self, tabela, filtros=None, colunas="*"):
        if tabela == "push_estado":
            return [dict(self.estado)] if self.estado else []
        return [dict(s) for s in self.inscricoes]

    def apagar(self, tabela, filtros):
        self.apagados.append(filtros["endpoint"][3:])

    def _pedir(self, metodo, caminho, corpo=None, cabecalhos=None):
        if metodo == "POST":
            if self.estado:
                return None, []
            self.estado = {k: corpo[0][k] for k in ("dados", "enviado_em")}
            return None, [self.estado]
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(caminho).query)
        if not self.estado or q["enviado_em"][0] != "eq." + self.estado["enviado_em"]:
            return None, []
        self.estado = dict(corpo)
        return None, [self.estado]


@mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": "x", "VAPID_SUBJECT": "mailto:a@b.c"})
class Testes(unittest.TestCase):
    def test_silencio(self):
        for h, esperado in ((22, False), (23, True), (3, True), (6, True), (7, False)):
            self.assertEqual(n.silencio(DIA.replace(hour=h, minute=59 if h == 6 else 0)), esperado, h)
        sb = SbFalso({"dados": {"totais": n.totais(resumo())}, "enviado_em": "t0"})
        self.assertEqual(n.notificar(sb, resumo(yt_v=9999), False, DIA.replace(hour=2)), "silêncio noturno")
        self.assertEqual(sb.estado["enviado_em"], "t0")  # silêncio não mexe no estado: a manhã soma a noite

    def test_sem_mudanca_nao_envia(self):
        sb = SbFalso({"dados": {"totais": n.totais(resumo())}, "enviado_em": "t0"}, [{"endpoint": "e1"}])
        with mock.patch.object(n, "enviar") as env:
            self.assertEqual(n.notificar(sb, resumo(), False, DIA), "sem mudança")
            env.assert_not_called()

    def test_primeira_vez_so_grava_base(self):
        sb = SbFalso(None, [{"endpoint": "e1"}])
        with mock.patch.object(n, "enviar") as env:
            self.assertIn("base", n.notificar(sb, resumo(), False, DIA))
            env.assert_not_called()
        self.assertEqual(sb.estado["dados"]["totais"]["yt_views"], 1000)

    def test_texto_so_com_o_que_mudou(self):
        a = n.totais(resumo())
        b = n.totais(resumo(yt_v=1000 + 1240, tt_v=5000 + 3150, insc=12, seg=50))
        self.assertEqual(" · ".join(n.diferencas(a, b)), "YouTube +1.240 views · TikTok +3.150 views · +2 inscritos")
        c = n.totais(resumo(tt_v=5000 + 31_490, insc=9, seg=51))
        self.assertEqual(" · ".join(n.diferencas(a, c)), "TikTok +31,4 mil views · -1 inscrito · +1 seguidor no TikTok")
        self.assertEqual(n.numero(1_250_000), "1,2 mi")
        self.assertEqual(n.numero(20_000), "20 mil")

    def test_envia_e_apaga_vencida(self):
        sb = SbFalso({"dados": {"totais": n.totais(resumo())}, "enviado_em": "t0"},
                     [{"endpoint": "e1", "p256dh": "p", "auth": "a"}, {"endpoint": "e2", "p256dh": "p", "auth": "a"}])
        visto = []

        def enviar(ins, notif, ao_sumir):
            visto.append(notif)
            ao_sumir("e2")
            return 1, 1
        with mock.patch.object(n, "enviar", enviar):
            r = n.notificar(sb, resumo(tt_v=6000), False, DIA)
        self.assertTrue(r.startswith("enviado"))
        self.assertNotRegex(r, r"\d")  # log público sem números
        self.assertEqual(visto[0], {"title": "Canais atualizados", "body": "TikTok +1.000 views", "tag": "coleta", "url": "/"})
        self.assertEqual(sb.apagados, ["e2"])
        self.assertEqual(sb.estado["dados"]["totais"]["tt_views"], 6000)

    def test_pc_e_nuvem_juntos_enviam_uma_vez(self):
        sb = SbFalso({"dados": {"totais": n.totais(resumo())}, "enviado_em": "t0"}, [{"endpoint": "e1"}])
        lido = n.ler_estado(sb)  # os dois leem o mesmo estado antes de qualquer um gravar
        _, dados, _ = n.decidir(lido, resumo(yt_v=2000), False, DIA)
        self.assertTrue(n.reservar(sb, lido, dados, DIA))
        self.assertFalse(n.reservar(sb, lido, dados, DIA + timedelta(seconds=1)))
        with mock.patch.object(n, "enviar") as env:  # e o segundo, lendo de novo, vê "sem mudança"
            self.assertEqual(n.notificar(sb, resumo(yt_v=2000), False, DIA), "sem mudança")
            env.assert_not_called()

    def test_erro_no_maximo_a_cada_6h(self):
        sb = SbFalso({"dados": {"totais": n.totais(resumo())}, "enviado_em": "t0"}, [{"endpoint": "e1"}])
        enviados = []
        with mock.patch.object(n, "enviar", lambda i, notif, f: enviados.append(notif) or (1, 0)):
            n.notificar(sb, None, True, DIA)
            n.notificar(sb, None, True, DIA + timedelta(hours=1))      # já avisado: sem resumo, nada
            n.notificar(sb, resumo(yt_v=1500), True, DIA + timedelta(hours=2))  # parcial: segue a mudança
            n.notificar(sb, None, True, DIA + timedelta(hours=6, minutes=1))
        self.assertEqual([e["title"] for e in enviados], ["Coleta com erro", "Canais atualizados", "Coleta com erro"])
        self.assertEqual(enviados[0]["body"], "Abra o painel para ver os detalhes.")

    def test_404_passageiro_nao_apaga_e_410_apaga(self):
        from pywebpush import WebPushException
        resp = lambda c: mock.Mock(status_code=c)
        seq = {"e1": [WebPushException("x", response=resp(404)), None],  # 404 e depois ok
               "e2": [WebPushException("x", response=resp(410))],        # sumiu
               "e3": [WebPushException("x", response=resp(404)), WebPushException("x", response=resp(404))]}

        def wp(sub, *a, **k):
            r = seq[sub["endpoint"]].pop(0)
            if r:
                raise r
        apagados = []
        with mock.patch("pywebpush.webpush", wp), mock.patch.object(n, "_vapid", lambda: "v"), mock.patch.object(n.time, "sleep"):
            ok, sumiram = n.enviar([{"endpoint": e, "p256dh": "p", "auth": "a"} for e in ("e1", "e2", "e3")],
                                   {"title": "t"}, apagados.append)
        self.assertEqual((ok, sumiram, apagados), (1, 2, ["e2", "e3"]))

    def test_sem_chaves_nao_faz_nada(self):
        with mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": ""}):
            self.assertEqual(n.notificar(SbFalso(), resumo(), False, DIA), "push não configurado")


if __name__ == "__main__":
    unittest.main()
