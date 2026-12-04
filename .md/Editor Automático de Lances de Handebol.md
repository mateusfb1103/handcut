# Projeto: Editor Automático de Lances de Handebol

## Visão geral

O projeto é um programa que recebe um jogo de handebol e devolve um único vídeo só com os lances de ataque ou de defesa do seu time. Hoje o processo manual (baixar, achar os lances, cortar e juntar) leva de horas a dias para um vídeo de 10 a 15 minutos.

A meta é trocar esse trabalho por alguns minutos de revisão. O caminho é construir em fases: primeiro um editor semiautomático que já economiza a maior parte do tempo, depois a identificação automática dos lances com visão computacional.

## Objetivos e não objetivos

O sucesso do projeto é medido por tempo economizado e por lances que não ficam de fora do vídeo final.

**Objetivos**

- Reduzir o tempo de produção de um vídeo de 10 a 15 minutos de dias para menos de 1 hora no MVP, e para menos de 15 minutos de revisão depois da automação.
- Gerar um vídeo final com apenas lances de ataque ou apenas de defesa, à escolha do usuário.
- Aceitar tanto link de vídeo quanto arquivo local.
- Priorizar não perder lances (recall) em vez de não errar nenhum (precisão), com margem de alguns segundos antes e depois de cada corte.

**Não objetivos (por enquanto)**

- Estatísticas automáticas do jogo (gols, assistências, mapa de calor).
- Classificar o tipo de jogada (6x0, 5x1, contra-ataque, 7m).
- Aplicativo de celular ou serviço online para outras equipes.
- Edição avançada (efeitos, narração, música).

## Fluxo do usuário

O usuário passa por sete etapas em linha reta, e só as duas últimas mudam entre o MVP e a versão automática.

1. **Entrada:** cola o link do vídeo ou envia/abre o arquivo local (pelo seletor nativo sem copiar no app empacotado).
2. **Escolha:** seleciona se quer lances de ataque ou de defesa e informa a cor da camisa do seu time (no seletor ou clicando diretamente nos jogadores na imagem).
3. **Alinhamento automático de quadra e períodos opcionais:** o programa infere automaticamente de qual lado está o gol ao longo da partida (incluindo inversão no intervalo entre tempos e quadras bicolores). Quando o vídeo tem mais de um jogo ou intervalos longos, o usuário pode opcionalmente delimitar os **Períodos de análise** usando `I` e `O`.
4. **Download:** o programa baixa o vídeo (ou usa o arquivo enviado) e guarda uma cópia local.
5. **Identificação e organização dos lances:** no MVP, o usuário marca início e fim de cada lance por atalhos de teclado. Na Fase 2, o programa sugere os lances e o usuário revisa: pode renomear lances clicando sobre o título (ex.: `7 metros - Fulano`), reordenar a lista pela alça de 4 linhas, descartar falsos positivos e ajustar início/fim de lances específicos em `03 / EDIÇÃO DE LANCE` sem inflar a margem de corte global. Lances (com nome e ordem personalizada) e períodos de análise são salvos automaticamente em `markings/` e restaurados ao reabrir o mesmo vídeo.
6. **Corte e junção (completa ou separada):** o programa recorta todos os lances ou apenas um subconjunto marcado em **Selecionar lances → Exportar separadamente**, respeitando a ordem definida na lista e permitindo continuar usando o app em paralelo (bloqueando apenas edição/exclusão dos lances em exportação).
7. **Saída:** entrega o arquivo MP4 em `exports/` (`<nome_do_video>-YYYYMMDD-HHMM-<id>.mp4`) e o exibe automaticamente em **DISPONÍVEIS PARA BAIXAR** (mantendo visíveis as exportações das últimas 72 horas, do mais antigo para o mais recente, com download e exclusão com confirmação).

## Premissas sobre os vídeos

Os vídeos vêm de uma câmera em ponto fixo, operada por uma pessoa que só gira de um lado ao outro da quadra, sem zoom. Isso é um cenário favorável, mas com uma complicação: a câmera nunca mostra a quadra inteira ao mesmo tempo.

- **A favor:** o enquadramento é sempre largo, então os jogadores têm tamanho parecido em todo o vídeo, o que ajuda os detectores a acharem as pessoas. Zoom é muito raro e os replays aparecem poucas vezes, então há poucas trocas de câmera para atrapalhar; um replay que passar pode ser descartado na revisão.
- **Contra:** como a câmera gira, a posição do jogador na imagem não diz onde ele está na quadra. O programa precisa inferir o lado do jogo pela direção da câmera e pela posição dos times na imagem.
- **Consequência para o projeto:** em vez de mapear cada jogador em coordenadas exatas da quadra, a Fase 2 usa sinais mais simples: para que lado a câmera aponta e qual time (por cor da camisa) está mais avançado em direção ao gol que aparece na imagem.

Essas premissas precisam ser validadas com 2 ou 3 vídeos reais antes de começar a Fase 2.

## Fases do projeto

O projeto avança em três fases, e cada uma só começa depois que o critério da anterior é cumprido.

&#91;embedded content: fases do projeto · 3 fases, 2 critérios de avanço\]

A Fase 1 já entrega valor sozinha. A Fase 2 só começa se os testes com vídeos reais mostrarem que a câmera que gira não impede a detecção.

## Arquitetura técnica

No MVP, o programa tem três módulos comandados por uma interface local, e tudo roda em Python no computador do usuário.

&#91;embedded content: arquitetura · interface, 3 módulos e vídeo final\]

O módulo de identificação é o único que muda entre as fases: na Fase 1 é a marcação manual e, na Fase 2, passa a sugerir os lances para o usuário revisar na interface.

### Armazenamento e caminho para implantação

**MVP local:** quando executado com `python app.py`, os arquivos baixados/enviados ficam em `media/`, as exportações em `exports/` e as marcações salvas em `markings/` dentro da pasta do projeto (no aplicativo empacotado para Windows, esses diretórios ficam em `Videos/Handcut`, ou na pasta configurada em `HANDCUT_DATA_DIR`). Os arquivos ficam sempre na máquina que executa o processo Python, sem servidor externo.

**Conteinerização:** colocar o app em um container facilita empacotar Python, FFmpeg e bibliotecas, mas não transfere o processamento para uma infraestrutura mais potente por si só. O container executa no hardware do host. Arquivos gravados somente na camada interna do container podem desaparecer quando ele for removido; em desenvolvimento, usar um volume ou bind mount para persistir `media/` e `exports/`.

**Serviço futuro:** para não depender do hardware do usuário, a aplicação pode ser hospedada em um servidor e o processamento pode rodar em workers separados da interface. Uma arquitetura possível é:

1. A interface web recebe um link ou inicia o envio do arquivo.
2. O vídeo é armazenado em armazenamento de objetos, fora do container da aplicação.
3. A aplicação cria um trabalho em uma fila e informa seu andamento ao usuário.
4. Um worker baixa o vídeo do YouTube ou lê o arquivo armazenado, executa FFmpeg e, na Fase 2, a análise de visão computacional.
5. O vídeo final é guardado no armazenamento de objetos e disponibilizado ao usuário para baixar.
6. Uma política de retenção apaga vídeos de origem, arquivos temporários e resultados após um prazo definido, salvo se o usuário optar por mantê-los.

Os workers podem começar em máquinas com CPU e, se a automação da Fase 2 exigir, usar máquinas com GPU sem exigir GPU no computador do usuário. Separar os workers permite dimensionar a interface e o processamento de vídeo de forma independente. Isso transfere os requisitos de hardware para a infraestrutura do projeto e traz custos de processamento, armazenamento e tráfego de rede; vídeos grandes também podem levar tempo para serem enviados ao servidor.

Esta evolução é uma direção futura, não uma decisão de trocar o MVP local agora. Antes de disponibilizar o serviço, definir autenticação, limites de tamanho e duração, concorrência de trabalhos, prazo de retenção, exclusão dos arquivos e orçamento de infraestrutura. Para upload de arquivos grandes, avaliar envio direto do navegador ao armazenamento de objetos, reduzindo a passagem do arquivo pelo servidor da interface.

## Como identificar ataque e defesa

O MVP não precisa de IA: o usuário marca os lances e o programa só corta e junta. A IA entra na Fase 2, para sugerir os lances automaticamente, e funciona melhor como sugestão a ser revisada do que como decisão final.

**Abordagem da Fase 2 (câmera em ponto fixo que gira)**

1. Amostrar cerca de 2 quadros por segundo (em 480p inicialmente) e detectar as pessoas com um modelo pronto em ONNX, sem treinar nada do zero.
2. Rastrear ou filtrar os jogadores e descartar árbitros, goleiros e banco/torcida.
3. Separar os times pela cor da camisa (não apenas brilho claro/escuro, pois há jogos amarelo × vermelho e preto × azul).
4. Estimar para que lado a câmera aponta sem depender de piso verde (já que há quadras inteiramente azuis ou de madeira, usando sinais como concentração dos jogadores, fluxo óptico ou área/gol).
5. Combinar os dois sinais para identificar ataque e defesa do time escolhido.
6. Suavizar o resultado por período, ignorar trechos menores que 4 segundos e manter a revisão humana obrigatória antes de exportar com o encerramento animado padrão.

**Informação que o usuário precisa dar:** a cor da camisa do seu time (via seletor ou amostras clicadas no vídeo) e se deseja sugestões de **ataque** ou **defesa**. Opcionalmente, pode marcar **Períodos de análise** com `I` e `O` para evitar processar jogos que não interessam; o lado do gol e a inversão no 2º tempo são detectados automaticamente.

**Limitações conhecidas:** a virada de posse em contra-ataques rápidos pode ser detectada com atraso, e a câmera às vezes demora para acompanhar a bola. Por isso a revisão humana continua no plano.

**Placar e tempo na tela:** como os vídeos mostram o cronômetro e o placar, uma melhoria futura é ler o relógio para achar sozinho o início do 2º tempo e o intervalo, e ler o placar para marcar os gols.

## Registro de decisões

Das doze decisões abaixo, três estão decididas, sete são provisórias e duas seguem em aberto.

| Decisão | Opções consideradas | Escolha atual | Motivo | Status |
| --- | --- | --- | --- | --- |
| Definição de lance | Posse completa; só finalizações | Posse completa | Dá contexto para ver padrões e erros, não só o fim da jogada | Decidida |
| Identificação do time | Cor da camisa; clicar em um jogador | Seletor de cor ou cliques na camisa no vídeo (em LAB) | Simples, lida com jogos de brilho parecido (amarelo×vermelho, preto×azul) e ignora árbitros/goleiros | Decidida |
| Lado de ataque em cada tempo | Informado pelo usuário; inferido pelo programa | Inferido automaticamente com estabilizador bicolor (`1A-v2`) | Detecta o gol por piso/jogadores/pan e lida com o intervalo sem exigir entrada manual de lado | Decidida |
| Plataforma | App local; web | App local | Vídeos grandes e nenhum custo de servidor | Decidida |
| Linguagem e bibliotecas | Python com yt-dlp, FFmpeg, OpenCV e YOLO; outras stacks | Python com essas bibliotecas | Gratuitas e maduras para vídeo e detecção de pessoas | Decidida |
| Interface do MVP | Streamlit ou Gradio; player HTML próprio; arquivo de tempos marcados | Flask local, player HTML próprio e janela pywebview | Atalhos de teclado no player exigiram HTML próprio | Decidida |
| Processamento no MVP | Computador do usuário; servidor/nuvem | Computador do usuário | Mantém o MVP simples e sem custo recorrente de infraestrutura; numa versão disponibilizada como serviço, os workers podem processar os vídeos em hardware controlado pelo projeto | Decidida |
| Margem em cada corte | De 2 a 5 segundos, definida pelo usuário (com ajuste fino por lance em `03 / EDIÇÃO DE LANCE`) | 3 s antes e 3 s depois, configurável | Evita cortar a jogada pela metade; lances pontuais podem ser estendidos ou encurtados individualmente na janela de ±30 s sem inflar o vídeo inteiro | Decidida |
| Revisão humana na Fase 2 | Obrigatória; opcional | Obrigatória | A detecção vai errar alguns lances, e perder lance é pior que sobrar um | Decidida |
| Uso dos vídeos baixados | Uso pessoal sem redistribuir; outros usos | Uso pessoal, sem redistribuir | Baixar de plataformas pode violar os termos de uso, e os vídeos costumam estar no YouTube | Em aberto |
| Formato do vídeo baixado | mp4; webm | mp4 H.264 sem áudio, até 480p para edição/análise e até 1080p na exportação | 480p acelera download e análise; exportação baixa novamente só os trechos até 1080p em H.264 | Decidida |
| Formato do vídeo final | mp4; webm; cópia sem reencodar | mp4 H.264, com os cortes reencodados e encerramento animado | Abre em celular, TV e WhatsApp; reencodar garante início exato e duração correta com o encerramento | Decidida |

## Riscos e mitigações

Os maiores riscos são a câmera que gira, que dificulta saber onde o jogo está, e o uso de vídeos baixados de plataformas.

| Risco | O que pode acontecer | Mitigação |
| --- | --- | --- |
| Câmera gira e não mostra a quadra inteira; quadras sem piso verde | O programa confunde ataque com defesa ou zera sugestões em quadras azuis/madeira | Validar sinais independentes de piso verde na Fase 1/2 e manter revisão humana |
| Camisas de cor ou brilho parecido (amarelo×vermelho, preto×azul) e árbitros/goleiros | Jogadores atribuídos ao time errado ou árbitros/goleiros puxando a mediana | Separar por cor (tom/saturação/brilho), descartar outliers e avaliar clique opcional; corrigir na revisão |
| Vídeo com baixa resolução ou pouca luz | Menos jogadores detectados | Começar em 480p e só testar 720p se 480p falhar nos testes da Fase 2 |
| Licença do modelo de visão computacional (`AGPL-3.0` no antigo YOLO11n) | Impediria comercialização fechada se distribuído sem licença comercial ou troca de modelo | **Mitigado (`3A/3B/3B.5` concluídas em 26/11/2026):** migrado para `models/yolox_s.onnx` (`Apache-2.0`, com `LICENSE-YOLOX.txt` e `NOTICE`) e `yolo11n.onnx` expurgado do código e do histórico Git (ver `Decisão Licença Modelo (3A).md`) |
| Download de plataformas | Baixar vídeos do YouTube e similares pode ir contra os termos de uso do serviço | Tratar arquivo local como caminho principal e usar o download só para uso pessoal, sem redistribuir |
| Ferramenta de download quebra | A plataforma muda e o yt-dlp deixa de funcionar até sair atualização | Manter a opção de arquivo local sempre disponível e atualizar a biblioteca |
| Processamento lento sem GPU | Um jogo inteiro demora demais para analisar | Analisar cerca de 2 quadros por segundo em 480p, mostrar progresso, permitir cancelar e delimitar períodos |
| Serviço hospedado e vídeos grandes | Upload, armazenamento e processamento aumentam custo e tempo de espera; dados podem ocupar o container ou permanecer mais tempo que o necessário | Separar armazenamento persistente e workers, impor limites, mostrar progresso e definir retenção e exclusão automática |
| Escopo crescer | Estatísticas e tipos de jogada atrasam o que importa | Respeitar a lista de não objetivos até a Fase 2 estar em uso |

A parte legal não é aconselhamento jurídico: vale confirmar com o clube ou a federação o que pode ser feito com as gravações dos jogos.

## Perguntas em aberto e próximos passos

O fechamento técnico da Etapa D foi concluído (instalador, CI/CD, aviso de atualização em `GET /api/version-check` e atribuições de licenças de terceiros em `THIRD_PARTY_NOTICES.txt` e `licenses/`). Os próximos passos pendentes fora de código Windows são a conferência jurídica dos termos de download/licenças, a decisão sobre assinatura digital (SmartScreen) e, em seguida, o empacotamento para macOS (ver [Roadmap de distribuição.md](./Roadmap%20de%20distribui%C3%A7%C3%A3o.md)).

**Perguntas em aberto**

- De onde vêm os vídeos: costumam estar em plataformas como o YouTube ou chegam como arquivos? Resposta: costumam estar no YouTube.
- Qual é o computador que vai rodar o programa, e ele tem placa de vídeo dedicada? Resposta: computadores pessoais, em geral sem placa dedicada.
- Qual é o seu nível de Python? Isso muda quanto do código posso entregar pronto e quanto você vai querer ajustar. Resposta: pouco Python, mas aprende rápido.
- Os vídeos mostram o placar na tela? Isso pode ajudar em refinamentos futuros. Resposta: sim, placar e tempo costumam aparecer na tela (mas nem todos têm, então não é requisito inicial).

**Próximos passos**

- [ X ] Reunir 2 ou 3 vídeos reais de jogos, de preferência de ginásios diferentes, para validar as premissas.
- [ X ] Montar o MVP: download, marcação de lances por atalhos e corte e junção com FFmpeg.
- [ X ] Usar o MVP em um jogo real e medir quanto tempo levou.
- [ X ] Fechar as decisões em aberto do registro, em especial a interface.
- [ X ] Testar a detecção de jogadores e da direção da câmera nos vídeos da matriz real (ver `Protocolo de Testes Fase 2.md`), concluído com 100% PASSA (`YOLOX-s` + `1A-v2`).
