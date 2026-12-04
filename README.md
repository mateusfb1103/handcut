# Handcut — Editor de Lances de Handebol

Aplicativo local para carregar um vídeo `.mp4` ou `.webm` (ou baixar um vídeo do YouTube), marcar ou sugerir automaticamente os intervalos de ataque e defesa (Fase 2 com `YOLOX-s`), persistir marcações localmente por vídeo (`markings/`) e exportá-los juntos em um único MP4. No aplicativo empacotado para Windows, vídeos, exportações e marcações ficam na pasta `Videos\Handcut` do usuário.

## Requisitos

- Python 3.11 ou superior
- FFmpeg e FFprobe disponíveis no `PATH`
- Deno 2.3+ disponível no `PATH` para os desafios JavaScript atuais do YouTube
- `yt-dlp` com os componentes EJS (instalado pelo `requirements.txt`)

## Iniciar no Windows

1. Abra o PowerShell nesta pasta.
2. Crie e ative um ambiente virtual:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Instale as dependências:

   ```powershell
   python -m pip install -r requirements.txt
   ```

4. Instale o Deno pelo [guia oficial](https://docs.deno.com/runtime/getting_started/installation/) e abra um novo terminal para que ele entre no `PATH`.

5. Confirme que `ffmpeg`, `ffprobe` e `deno` funcionam no terminal e inicie:

   ```powershell
   python app.py
   ```

6. Abra http://127.0.0.1:5000 no navegador.

## Marcação

- `Espaço`: reproduzir ou pausar
- `←` / `→`: voltar ou avançar 5 segundos
- `I`: marcar início do lance
- `O`: marcar fim e adicionar o intervalo à lista

Os intervalos seguem por padrão a ordem cronológica do jogo, mas podem ser **reordenados manualmente** pela alça de 4 linhas no início de cada card (a exportação respeita a ordem definida pelo usuário). A margem padrão adiciona 3 segundos antes e depois de cada intervalo, limitada ao começo e ao fim do vídeo. A exportação reencoda em H.264 para permitir cortes precisos. Arquivos carregados ficam em `media/`; resultados ficam em `exports/` (`<nome_do_video>-YYYYMMDD-HHMM-<id>.mp4`).

### Organização da lista de lances e exportações

- **Editar nome do lance:** clique sobre o nome do lance (ex.: `Lance 07`) para abrir a caixa de edição com o texto selecionado; digite o novo nome (ex.: `7 metros - Fulano`) e pressione `Enter` (ou clique fora) para salvar sem alterar a posição do lance na lista (`Esc` cancela). Deixar em branco restaura o nome padrão.
- **Reordenar lances:** clique e segure no ícone de **4 linhas** no lado esquerdo do card para arrastá-lo até a posição desejada (o card arrastado fica menos opaco durante o movimento e volta ao normal ao soltar). O vídeo exportado mantém exatamente essa ordem.
- **Exportar lances separadamente:** clique em **Selecionar lances** (acima de **Exportar vídeo**) para exibir caixas de seleção no começo de cada card; marque os lances desejados e clique em **Exportar separadamente** (ou **Cancelar seleção** para desistir e restaurar o estado original). Ao iniciar a exportação, as checkboxes fecham e apenas os lances em exportação ficam com os ícones de lápis e `X` desabilitados — permitindo continuar usando o restante do programa normalmente em paralelo.
- **Disponíveis para baixar (últimas 72 horas):** ao concluir uma exportação (ou abrir o editor havendo arquivos recentes em `exports/`), o painel **DISPONÍVEIS PARA BAIXAR** aparece automaticamente abaixo de **INTERVALOS SELECIONADOS**, listando os vídeos das últimas 72 horas do mais antigo para o mais recente (que expiram primeiro), com tamanho do arquivo, ícone de download e ícone de exclusão permanente (com aviso de confirmação).
- **Salvamento automático de marcações:** os lances marcados (incluindo nomes editados, selo `sugerido` e ordem personalizada) e os **períodos de análise** são salvos automaticamente em `markings/` (um arquivo JSON por vídeo, identificado pelos metadados do arquivo local ou pelo ID do vídeo no YouTube). Ao reabrir o mesmo vídeo — pelo seletor nativo, upload no navegador ou link do YouTube — as marcações são restauradas automaticamente e permanecem preservadas mesmo ao usar **Limpar arquivos temporários**.

### Edição de lance específico (`03 / EDIÇÃO DE LANCE`)

- Na lista **Lances**, cada item exibe o botão **▶** (reproduzir a partir do início), o ícone de **lápis** (verde, para editar o lance) e o ícone de **`X`** (vermelho, para remover o lance).
- Ao clicar no ícone de **lápis**, a seção **02 / MARCAÇÃO** é recolhida automaticamente e abre a seção **03 / EDIÇÃO DE LANCE** com um player exclusivo limitado aos **30 segundos anteriores e posteriores** ao lance (reduzido automaticamente para `fim_anterior + 1 s` ou `início_posterior - 1 s` quando houver outro lance dentro dessa janela).
- Na barra exclusiva do player (branca com o intervalo do lance destacado em verde), arraste as **extremidades verdes** para estender ou encurtar início e fim com pré-visualização imediata do quadro, e clique em **CONFIRMAR** (salva o novo intervalo) ou **CANCELAR** (descarta). Em ambos os casos, o editor de lance fecha e a seção **02 / MARCAÇÃO** volta ao normal — evitando precisar aumentar a margem de corte global para todos os lances.
- Atalhos durante a edição de lance: `Espaço` (reproduzir ou pausar dentro da janela), `←` / `→` (voltar ou avançar 5 s na janela, ou ±1 s / ±0,5 s com `Shift` quando uma extremidade verde estiver focada) e `Esc` (cancelar).

## Sugestão automática de lances (Fase 2)

> **Estado atual:** modelo `YOLOX-s` (`Apache-2.0`) congelado, histórico Git higienizado (`3A/3B/3B.5`) e **Plano B (`1A-v2`)** concluído — todos os 4 jogos oficiais da matriz (`Londrina-X-Cascavel`, `Final4`, `Pato x Cascavel` e `Londrina x Pato`, incluindo quadra bicolor com rede na câmera) atingiram **100% PASSA** na validação.

Com um vídeo aberto, o bloco "Sugestão automática" analisa o jogo e adiciona à lista os trechos de ataque ou de defesa do seu time (marcados como "sugerido"). Você revisa, ajusta início e fim de lances pontuais no ícone de lápis ou remove o que estiver errado no `X`, e exporta como de costume.

- Escolha a cor da camisa do seu time (clara, escura, cor específica ou clicando diretamente na camisa no vídeo) e se quer **ataques** ou **defesas**.
- Para vídeos com mais de um jogo, clique em **Marcar períodos de análise**. Os botões/atalhos `I` e `O` passam a delimitar um período; repita para adicionar quantos períodos precisar. **Recomendação:** deixe cerca de **5 segundos de folga** antes e depois de cada trecho relevante para que a suavização nas bordas não descarte lances próximos ao início ou ao fim do período. Só esses trechos seguem para o YOLO. Clique novamente no botão para voltar a marcar lances manualmente. Sem períodos delimitados, a análise continua cobrindo o vídeo inteiro.
- Um modelo YOLOX-s (`models/yolox_s.onnx`, licença `Apache-2.0`, ver `models/LICENSE-YOLOX.txt` e `models/NOTICE`) acha os jogadores, a cor da camisa separa os times e o time mais perto do gol é o que defende. O código está em `detector.py`.
- Roda só na CPU (usando todos os núcleos disponíveis menos um, para não travar a interface). Em testes na máquina de referência (i5-8250U), analisar levou cerca de `0,43x` da duração selecionada em 480p; o desempenho varia conforme o computador.
- Para medir o quanto acerta em outro jogo, anote os lances reais e rode `python tools/avaliar_deteccao.py VIDEO.mp4 GABARITO.txt --camisa clara` (o formato do gabarito está no começo do script e em `.md/Protocolo de Testes Fase 2.md`).

## Observações

- O servidor escuta apenas em `127.0.0.1`, portanto a interface é acessível somente neste computador.
- O download do YouTube depende do `yt-dlp`, dos componentes EJS e do Deno; pode exigir atualização quando a plataforma mudar.
- O download informa as mensagens recentes do `yt-dlp`, limita as tentativas de rede e é encerrado após 2 horas.
- Para integridade do build, `requirements.txt` e `requirements-dev.txt` fixam versões exatas das dependências Python e `tools/download_vendor.py` valida os checksums `SHA-256` dos binários externos (`FFmpeg`, `Deno` e `yt-dlp`).
- Ao abrir a interface, o app consulta de forma assíncrona e cacheada a última release oficial (`GET /api/version-check`, com timeout curto e falha silenciosa sem internet) e exibe um banner discreto quando há versão mais nova disponível.
- As atribuições e licenças completas dos componentes de terceiros empacotados (`FFmpeg` GPLv3, `Deno` MIT, `yt-dlp` Unlicense e `YOLOX-s` Apache-2.0) ficam em `THIRD_PARTY_NOTICES.txt`, `licenses/` e `models/`, sendo incluídas automaticamente no pacote PyInstaller e no instalador Windows.
- Use apenas vídeos cujo download e uso você esteja autorizado a fazer.
