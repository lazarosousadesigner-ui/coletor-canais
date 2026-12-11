# coletor-canais

Coleta pública, a cada 30 min, de métricas de 4 canais (YouTube pela API oficial, TikTok pela página
pública com Chrome sem tela) e grava num banco Supabase privado. O painel que lê esses dados é privado.

- `coletor/coletar.py --destino nuvem` é o que o GitHub Actions roda (`.github/workflows/coleta.yml`).
- `keepalive.yml` reativa o agendamento toda semana (o GitHub desliga após 60 dias sem atividade).
- Nenhum dado, token ou chave fica neste repositório. Tudo vem dos segredos do Actions:
  `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `YT_CLIENT_SECRET_JSON`, `YT_TOKEN_GTA6`,
  `YT_TOKEN_ARQUIBA90`, `YT_TOKEN_VELLIX`.
- Variável opcional `COLETAR_TIKTOK=0` desliga o TikTok aqui (o TikTok pode bloquear IP de
  datacenter; há uma coleta reserva fora daqui).
- O log é público e por isso só mostra ok/erro por canal; o detalhe fica no banco.
