# Implementação Fase 2

## Contexto

> **Estado atual (`master` / Fase 2):** o modelo `AGPL-3.0` (`yolo11n.onnx`) foi substituído pelo **`YOLOX-s` (`Apache-2.0`)** e totalmente removido do código e do histórico Git (`3A/3B/3B.5` concluídas em 26/11/2026). Com o **Plano B (`1A-v2`)**, todos os 4 jogos oficiais da matriz (`Londrina-X-Cascavel`, `Final4`, `Pato x Cascavel` e `Londrina x Pato` — incluindo quadra bicolor com rede na câmera) atingiram **100% PASSA**, além da edição pontual `03 / EDIÇÃO DE LANCE` implementada e testada. Permanecem no roadmap apenas o salvamento de marcações e o fechamento da Etapa C.

O Handcut possui uma sugestão automática de lances baseada em **`YOLOX-s`** (`models/yolox_s.onnx`, entrada `640×640`, `CONF_MIN = 0.25`, licença `Apache-2.0`, acompanhado de `models/LICENSE-YOLOX.txt` e `models/NOTICE`). O modelo roda localmente, apenas na CPU (usando `cpu_count - 1` threads no `onnxruntime`), para localizar pessoas nos quadros do vídeo em `2.0` quadros por segundo (`SAMPLE_FPS = 2.0`). A detecção separa os times no espaço de cor LAB (por cor nomeada, clara/escura ou clique opcional na camisa no vídeo, descartando arquibancada, árbitros e goleiros), estima o lado do gol sem depender de piso verde (`court_side_features` com área pintada, linhas de fundo e refinamento de meio de quadra/close-up) e identifica ataque ou defesa pela distância relativa ao gol.

## Regras oficiais de medição (Fase 0)

- **Recall (meta ≥ 90%):** soma-se a cobertura de todos os pedaços de sugestões do tipo pedido sobre um lance do gabarito; o lance conta como encontrado se a soma atingir ≥ 50%.
- **Lances partidos:** registrados à parte (lance encontrado coberto por ≥ 2 sugestões com ≥ 1 s cada).
- **Sugestão correta vs errada (meta: até 1 errada para cada 2 corretas):** sugestão parcial conta como correta; sugestão em tipo oposto ou fora de qualquer lance conta como errada; lances `opcional` são neutros; trechos `ignorar` e `±5 s` ao redor de cada `emenda` são removidos antes da contagem.
- **Revisão (< 15 min/jogo) e análise (≤ 1× duração em CPU):** detalhes e protocolo em [Protocolo de Testes Fase 2.md](./Protocolo%20de%20Testes%20Fase%202.md).

## Comportamento antes das alterações

Antes desta implementação, ao clicar em **Sugerir lances**, o programa fazia a seguinte análise:

1. Lia o vídeo inteiro em aproximadamente dois quadros por segundo, em 480p.
2. Executava o YOLO em cada quadro amostrado.
3. Agrupava os quadros classificados como ataque ou defesa em sugestões de lances.
4. Adicionava as sugestões escolhidas à lista de lances para revisão e exportação.

O comportamento era o mesmo independentemente de haver um, dois ou mais jogos na mesma transmissão. Assim, uma transmissão longa com vários jogos fazia o computador analisar também todos os trechos que não interessavam. Como a inferência roda na CPU, isso podia tornar a espera muito longa.

As teclas e botões `I` e `O` já serviam exclusivamente para marcar, respectivamente, o início e o fim de um lance manual que seria exportado.

## Alterações realizadas

### Interface

- Foi adicionado o bloco **Períodos para analisar** dentro de **Sugestão automática**.
- O botão **Marcar períodos de análise** alterna o destino das marcações `I` e `O`:
  - no modo normal, elas continuam criando lances manuais para exportação;
  - no modo de análise, elas criam um período de início e fim que será enviado ao YOLO.
- É possível registrar vários períodos de análise no mesmo vídeo.
- Cada período aparece em uma lista com horário de início, fim, duração, botão para reproduzir a partir dele e opção de remoção.
- A lista de períodos e a lista de lances manuais são independentes. Marcar um período não cria automaticamente um lance para exportação.
- Quando não há período delimitado, a interface e a API preservam o comportamento anterior: o vídeo inteiro é analisado.
- O resultado da análise em cache considera, além do vídeo e da cor da camisa, os períodos selecionados. Portanto, mudar um período exige uma nova análise, evitando reutilizar sugestões de outra seleção.

### Edição de lance específico (`03 / EDIÇÃO DE LANCE`)

- **Motivação:** permitir ajustar pontualmente lances sugeridos ou manuais que começaram ou terminaram alguns segundos fora do ponto ideal, sem precisar aumentar a margem de corte global para todos os lances do vídeo exportado.
- **Cards da lista de lances (`templates/index.html`, `static/style.css`, `static/app.js`):** o botão `Remover` foi substituído pelo ícone **`X`** em quadrado contornado de vermelho (ficando vermelho sólido com `X` branco no hover), acompanhado ao lado pelo ícone de **lápis** em quadrado contornado de verde (ficando verde sólido com lápis branco no hover). A lista de períodos de análise mantém o comportamento anterior.
- **Recolhimento da `02 / MARCAÇÃO` e abertura da `03 / EDIÇÃO DE LANCE`:** a seção `02 / MARCAÇÃO` (`#editor-main`) recebeu botão de recolher/expandir no mesmo padrão da `01 / VÍDEO` (`#marking-toggle`). Ao clicar no lápis, ela é minimizada automaticamente para dar espaço à nova seção `03 / EDIÇÃO DE LANCE` (`#clip-editor-panel`), e volta ao normal após confirmar ou cancelar.
- **Player exclusivo e proteção contra conflito de vizinhos (`computeClipEditWindow`):** reproduz a mídia já carregada (`/api/media/<media_id>`) sem reencode no servidor, restringindo a navegação e a reprodução aos `30 s` anteriores e posteriores ao lance (`CLIP_EDIT_PAD_SECONDS = 30`). Quando outro lance na lista invade essa faixa de `±30 s`, a janela é reduzida automaticamente para `other.end + 1 s` (vizinho anterior) e/ou `other.start - 1 s` (vizinho posterior).
- **Barra de ajuste e confirmação:** barra branca representando a janela delimitada, com o trecho ocupado pelo lance destacado em verde e duas bolas verdes arrastáveis nas extremidades (duração mínima `0,5 s` e pré-visualização em tempo real do quadro), além dos botões `CANCELAR` (vermelho) e `CONFIRMAR` (verde) no mesmo estilo visual dos ícones do card e atalhos (`Espaço`, `←`/`→`, `Esc` e ajuste fino por teclado nas extremidades).

### Gestão avançada de lances e grid de vídeos exportados (`DISPONÍVEIS PARA BAIXAR`)

- **Renomeação inline de lances:** clicar sobre `.clip-label` (`Lance XX`) abre um `<input class="clip-label-input">` com o nome selecionado (estilo explorador de arquivos). `Enter` ou `blur` salva o nome personalizado sem reordenar a lista (`Esc` cancela e ignora atalhos globais do player).
- **Reordenação manual de lances:** cada card possui no início (lado esquerdo) o ícone de 4 linhas (`.clip-drag-handle`) baseado em Pointer Events (compatível com navegador e `pywebview`). Enquanto arrastado, o card fica menos opaco (`.reordering`) e, ao soltar, ativa `hasCustomClipOrder = true`, impedindo que marcações futuras sobrescrevam a ordem escolhida. O `POST /api/export` e `export_worker` concatenam os trechos exatamente na ordem enviada.
- **Seleção para exportação separada e uso em paralelo:** o botão **Selecionar lances** (`#select-clips-button`, acima de **Exportar vídeo**) ativa checkboxes no início de cada card e alterna os rótulos para **Cancelar seleção** e **Exportar separadamente**. Ao iniciar a exportação, as checkboxes fecham imediatamente e apenas os `id`s em `exportingClipIds` têm os botões de lápis e `X` desabilitados, liberando marcação, reprodução e edição dos demais lances em paralelo.
- **Hotfix — Painel `DISPONÍVEIS PARA BAIXAR` (72h):** corrige o desaparecimento do link de download quando novos lances eram marcados durante/após uma exportação. O backend ganhou `GET /api/exports` e `DELETE /api/exports/<filename>` (`EXPORT_RETENTION_SECONDS = 72h`, ordenação crescente por `st_mtime` — mais antigos primeiro, nomenclatura `<nome_do_video>-YYYYMMDD-HHMM-<id>.mp4` e proteção `409` contra exclusão de arquivos em processamento), exibindo número, nome, tamanho, download e exclusão com confirmação abaixo de **INTERVALOS SELECIONADOS** (sem comprimir a paginação de 10 lances de `#clips-list`, e com confirmação compacta em 1 linha por 3 s).

### API e processamento

- O endpoint `POST /api/suggest` passou a aceitar `periods`, uma lista de intervalos `{ start, end }`.
- Os períodos são validados no servidor: precisam ter início e fim numéricos válidos, estar dentro da duração do vídeo e ter fim posterior ao início.
- Períodos sobrepostos são ordenados e unidos para evitar executar o mesmo trecho mais de uma vez.
- Uma lista vazia, ou a ausência de `periods`, é convertida em um único intervalo que cobre todo o vídeo, mantendo compatibilidade com chamadas antigas.
- A leitura de quadros em `detector.py` agora aceita `start` e `end`. O FFmpeg busca e decodifica somente a faixa solicitada, em vez de percorrer a transmissão completa.
- O modelo YOLO é carregado uma vez por pedido de sugestão e reutilizado em todos os períodos daquele pedido.
- A barra de progresso considera a soma das durações selecionadas e informa qual período está sendo processado.

### Separação entre períodos

- A separação entre camisa clara e escura ainda usa os quadros de todos os períodos selecionados, produzindo um único limiar de luminosidade para a análise (com fallback silencioso fixo em `100.0` quando há menos de 50 observações de pessoas).
- Tanto a suavização do lado do gol (`goal_sides`, janela de mediana `±2,5 s`, chamada dentro de `label_samples`) quanto a suavização dos rótulos (`±1,0 s`) e a conversão de quadros em lances (`labels_to_segments`) acontecem separadamente em cada período.
- Essa separação impede que o fim de um período contamine o cálculo do lado do gol do próximo e impede que dois períodos próximos sejam fundidos em uma única sugestão através de um intervalo que o usuário não escolheu analisar.
- Toda sugestão fica limitada ao fim do período de análise correspondente.
- **Folga recomendada nas bordas:** como a suavização exige vizinhos e lances menores que `4,0 s` são descartados, recomenda-se deixar cerca de **5 segundos de folga** antes e depois de cada período relevante.

### Documentação e testes

- O README foi atualizado com as instruções para marcar períodos de análise e com a observação de que o tempo estimado é proporcional à duração selecionada.
- Foram incluídos testes automatizados para:
  - manter a análise do vídeo inteiro quando não há períodos;
  - ordenar, unir e limitar períodos ao tamanho do vídeo;
  - rejeitar períodos inválidos;
  - garantir que períodos próximos não sejam unidos através de uma lacuna não selecionada.
- Foram incluídos testes automatizados para a edição de lance específico (`test_index_renders_clip_editor_and_marking_toggle_controls` em `tests/test_analysis_periods.py` e verificação dos casos de conflito em `computeClipEditWindow`), bem como para os endpoints de exportações de 72h, preservação de ordem customizada na exportação e novos controles da interface (`tests/test_exports_and_clips_ui.py`).
- Também foram executadas verificações de sintaxe de Python e JavaScript e verificação de espaços/erros no diff.

## Problemas encontrados e corrigidos

### Análise desnecessária de transmissões longas

**Problema:** a detecção percorria toda a transmissão, incluindo jogos que não seriam utilizados.

**Correção:** os intervalos escolhidos agora são enviados à API e usados para limitar a leitura de frames e a inferência do YOLO.

### Sugestões poderiam atravessar uma lacuna não analisada

**Problema:** se os quadros de vários períodos fossem tratados como uma sequência única, a regra que junta segmentos próximos poderia transformar dois períodos selecionados em um lance contínuo, incluindo uma lacuna que não foi analisada.

**Correção:** cada período é rotulado e transformado em segmentos de forma independente. O limiar de cor é compartilhado, mas nenhum segmento é unido entre períodos.

### Reutilização indevida do resultado automático

**Problema:** o cache da interface considerava somente o vídeo e a cor da camisa. Após mudar os períodos, seria possível reaproveitar sugestões calculadas para outra área do vídeo.

**Correção:** o cache agora também inclui uma assinatura dos períodos selecionados. Alterações na lista invalidam o resultado anterior.

## Possíveis problemas e limitações restantes

- A busca do FFmpeg para o começo de cada período depende da estrutura de quadros-chave do arquivo. Em alguns vídeos, o primeiro quadro efetivamente processado pode ficar muito próximo, mas não exatamente, do instante marcado. As sugestões ainda são limitadas ao período solicitado.
- Períodos muito curtos podem não conter quadros suficientes para que as regras de suavização e a duração mínima de um lance (`4,0 s`) produzam uma sugestão, ou cair abaixo de 50 observações de pessoas (ativando o fallback fixo `100.0` em `light_threshold`). Sem folga de ~5 s nas bordas, lances iniciados/encerrados junto ao corte do período podem ser descartados.
- Quadras bicolores com área central contrastante (ex.: marcação cinza de vôlei sobre quadra azul + rede na câmera em `Londrina x Pato.mp4`) passaram a ser estabilizadas pelo **Plano B (`1A-v2`)**: trava cromática no histórico do piso (`_update_floor_history`), giro horizontal da câmera (`_estimate_camera_pan`) e centro horizontal coletivo dos jogadores ativados automaticamente quando `corr(cov_diff, end_score) < -0.25`. Ainda assim, transmissões com cortes abruptos de múltiplas câmeras ou câmera manual sem tripé fixo podem exigir revisão mais atenta.
- O limiar entre camisa clara e escura é calculado somente a partir dos períodos selecionados. Se um período tiver iluminação muito diferente dos demais, a separação dos times pode ficar menos confiável.
- A detecção continua dependente de câmera aberta, jogadores visíveis, camisas distinguíveis e identificação visual consistente da área do gol. Close-ups, replays, arquibancada e mudanças fortes de iluminação ainda podem gerar classificações indefinidas ou incorretas.
- O processamento é local e usa CPU. Delimitar períodos reduz proporcionalmente o trabalho, mas períodos longos ou muitos períodos ainda podem levar tempo, conforme o hardware.
- ~~Não foi adicionada, nesta alteração, persistência dos períodos ao recarregar a página ou trocar de vídeo.~~ **Resolvido:** a persistência local em `markings/` (`GET` e `PUT /api/markings/<video_key>`) agora salva e restaura automaticamente tanto os **períodos de análise** quanto os **lances** (incluindo nome e ordem personalizada), identificada por metadados do arquivo local (compatível entre seletor nativo e upload) ou pelo `id` do YouTube, sem ser apagada pela limpeza de temporários.

Nenhuma dessas limitações foi alterada neste momento; estão registradas para avaliação futura.
