# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões seguem SemVer.
O contrato JSON tem versão própria (`schema_version` 1.1; comandos 1.0 continuam válidos).

## [0.28.0] — 2026-12-06 (ciclo 28: o polegar oposto aos dedos)

### Corrigido
- **O `close_fingers` procura a oposição do polegar em passos de 0,05** (antes: 0, 0,1, 0,25, 0,5, 0,75 e 1). O
  polegar gira em volta do objeto conforme a oposição sobe, e o passo grande pulava de "por cima da borda" para
  "dentro do copo" sem passar pelo lado oposto. Entre as oposições, vence a que põe o polegar do lado oposto aos dedos;
  antes vencia a que segurava, e a palma com os dedos já contava como segurar.

### Adicionado
- **`close_fingers` `report.thumb_opposes_fingers` e `thumb_vs_fingers_dot`** (contrato 1.25), dado bruto: se o
  polegar termina do lado oposto aos dedos, e o quanto as superfícies que eles tocam se opõem (−1: frente a frente).
- **Aviso `THUMB_NOT_OPPOSED`** quando o polegar toca o objeto, mas não do lado oposto aos dedos (no copo do Mimic, em
  cima da borda). Diz para que lado a superfície tocada aponta e o que fazer.

### Verificado
- No copo dos casos difíceis, com a mão onde o Claude a pôs, nenhuma oposição leva o polegar ao lado oposto: a mão do
  Mimic é grande para um copo de 8 cm e o polegar passa por cima. Agora o relatório diz isso (`THUMB_NOT_OPPOSED`), em
  vez de dar a pegada como boa. Com a mão por cima do copo, o polegar alcança o lado oposto (as superfícies se opõem
  em −0,79), mas a ponta dos dedos bate na mesa antes.
- Testes de integração de mãos no Blender passam (dedos, copo em pé, pegada, mãos, mão com mão, braço).

## [0.27.0] — 2026-12-06 (ciclo 27: o copo em pé e os dedos na mesa)

### Adicionado
- **`move_arm` `held_upright`** (contrato 1.24), numa chave: a mão gira em volta do punho para o objeto que ela
  carrega ficar como estava quando foi pego. Um copo fica em pé.
  - Vale também **entre duas chaves assim**, amostra por amostra. Se o punho não alcança no meio do caminho, o
    objeto fica o mais em pé que o punho deixa.
  - O objeto carregado é o do `hold_object` ou o de uma chave `palm_on {object}` anterior no mesmo `move_arm`. Assim a
    IA pode planejar o braço inteiro antes do `hold_object`, como as IAs fizeram nos casos difíceis.
  - **Recusa `held_not_upright`** quando o giro do antebraço ou o punho não dão conta. As correções já foram testadas:
    a mão mais baixa ou mais à frente, outra palma ou outro cotovelo.
- **`move_arm` `report.held`**, dado bruto: a inclinação do objeto carregado em cada chave (`tilt_deg`, e com
  `held_upright` também o punho usado) e a maior ao longo do caminho.
- **`hold_object` `report.tilt`**: quanto o objeto inclina enquanto o braço o leva, como está animado. Acima de 10°,
  vem o aviso `HELD_TILTS`, que diz o que fazer.
- **`close_fingers` para cada dedo também nos outros objetos perto da mão** (a mesa embaixo do copo). O `stopped_by`
  dá o nome do objeto, e o `report.other_objects_checked` lista os que foram conferidos. Se um dedo já começa dentro
  de um deles, a recusa `finger_inside_object` diz qual.

### Corrigido
- **O `move_arm` lê os objetos presos como estão sozinhos** (como o `grasp_object` já fazia). Antes, refazer o braço
  depois do `hold_object` lia o copo onde a mão sem a camada do braço o deixava, e a chave `palm_on` errava.
- **As correções do `move_arm` não esbarram mais no `hold_object`.** O hold não move osso, mas contava como outra
  operação do mesmo braço, e toda correção (`adjust`) era recusada por "cair em cima" dele.

### Verificado
- **Mimic com o copo**, refazendo os passos do Claude com plugin nos casos difíceis, agora com `held_upright` nas
  chaves que levam o copo à boca. Pelo medidor dos casos difíceis, a inclinação máxima caiu de 25,7° para 0,3°, sem
  estalos, sem o copo soltar ou escorregar, e ele termina no lugar. O dedo mínimo, que antes podia entrar no tampo,
  agora para na mesa. Os dois caminhos foram testados: o braço inteiro antes do `hold_object`, e remover o
  `move_arm` depois do `hold_object` e mandar de novo.
- **Testes:** 140 de unidade, 138 de contrato (2 novos), 103 de integração no Blender (2 novos), MCP ponta a ponta
  30/30.

## [0.26.0] — 2026-11-27 (ciclo 26: mão com mão)

### Adicionado
- **`move_arm` com `palm_on` `{hand}`** (contrato 1.23): a palma contra a palma da outra mão, como ela está animada
  naquela hora. Primeiro se pose uma mão; a outra bate nela.
  - **O encontro é exato:** a palma vai até a pele da outra mão. Se uma parte entraria (palmas inclinadas: uma quina
    entra primeiro), a mão recua o mínimo para nada ficar dentro.
  - **`report.palm_on`** traz `palm_gap`, `backed_off` e `palms_angle_deg`, o ângulo entre as palmas, para a IA
    acertar com `wrist_side_deg` ou `wrist_bend_deg`.
- **`move_arm` recusa uma mão atravessando a outra** (`hand_into_hand`) no caminho, em qualquer movimento de braço.
  Medido na pele das duas mãos, com o voto de três raios.
- **`read_joints` `contacts` traz a folga entre as duas mãos** (`{part: "hand_left", body_part: "hand_right", gap,
  at}`), quando estão a menos de 0,15 perna.

### Mudado
- **O recuo do `palm_on` agora é o mínimo.** Antes, os passos de recuo passavam do ponto quando a palma estava
  inclinada; agora uma bisseção acha o menor recuo sem nada dentro. Vale também para objetos (o copo).
- **As recusas de corpo, objeto e outra mão saem juntas,** numa resposta só. Antes, a do corpo escondia as outras.

### Corrigido
- **O `move_arm` ficou cerca de 8 vezes mais rápido em personagens de malha grande.** A checagem do braço contra o
  corpo percorria a malha inteira em Python, duas vezes por amostra. No Mimic (65 mil vértices), um braço levava
  141 s e agora leva 17 s, com o mesmo resultado (as mesmas 79 amostras checadas). Era o *timeout* do `move_arm` com
  os dois braços que apareceu nos casos difíceis.
- **O medidor dos casos difíceis contava mãos atravessando onde elas só encostavam.** Ele usava a normal da face mais
  próxima, que erra perto de quinas, e a mão do Mimic é cheia de quinas. Com o voto de três raios, as palmas das IAs
  passam de 0,078 / 0,068 / 0,07 perna para 0,003 / 0 / 0,016. O relatório `docs/reports/hard-cases.md` foi
  corrigido e explica a conta.

### Verificado
- **Mimic batendo 3 palmas** na cena dos casos difíceis, só com `move_arm`: a mão direita parada na frente do peito,
  a esquerda com `palm_on` `{hand: "right"}`. Pelo medidor corrigido: 3 palmas contadas, interpenetração 0,002 perna
  (cerca de 2 mm), folga mínima 0,001, sem estalos, nenhum braço no corpo. A `read_joints` mostra folga de 0,0003 perna
  nas palmas e 0,14 com as mãos afastadas. Nos renders, as mãos se tocam na base da palma e os dedos abrem em V
  (palmas a 12°), o que a IA pode fechar com o punho.
- **Testes:** 140 de unidade, 136 de contrato (4 novos), 101 de integração no Blender (2 novos), MCP ponta a ponta
  30/30. A suíte de integração inteira, que usa muito o `move_arm`, passou com a checagem nova de corpo.

## [0.25.0] — 2026-11-27 (ciclo 25: sentar, com o assento como contato)

### Adicionado
- **`pose_joints` com `contacts` `{seat}`** (contrato 1.22): o quadril apoiado num objeto da cena (cadeira, banco,
  caixa, degrau).
  - **A IA dá a pose, o plugin dá a altura:** quanto o quadril vai para trás, o tronco e as coxas vêm das chaves. O
    plugin mede a pele do quadril e das coxas contra o assento e acerta a altura: sem folga e sem afundar.
  - **O assento é sólido o tempo todo:** antes de sentar, o quadril para nele se a chave descer demais. Depois, com
    a pose segurada, ele continua sentado. Durante `settle_seconds` antes de pousar, o quadril desce até ele aos poucos.
  - **O assento carrega o corpo:** enquanto sentado (e no pouso), a checagem de apoio nos pés não vale.
  - **O relatório diz qual parte encostou** (`report.seats.<objeto>.resting_on`, a mais frequente primeiro), ao lado
    da folga dela. Assim, `worst_gap_leg` perto de zero com `resting_on: ["thigh_left"]` mostra que a coxa apoia e o
    quadril fica no ar. Veio do teste com agentes: o Claude leu essa folga como sendo do quadril.
  - **Recusa** `not_over_seat` (com quanto mover o quadril) e `seat_not_reached`.
- **`read_joints` com `points`, `contacts` e `objects`:** dados brutos para conferir uma pose sem render, no
  referencial do personagem e em pernas:
  - **`points`:** a posição das juntas (um boneco palito).
  - **`contacts`:** as partes perto de objetos, com a folga (negativa: dentro) e onde ficam.
  - **`objects`:** as caixas dos objetos por perto.
  - **Testado no Mimic sentado:** a leitura mostrou o que só se via no render. A coxa apoia na borda da cadeira, o
    quadril fica 0,146 perna acima do assento e o joelho fica abaixo da altura dele. Custa cerca de 1.200 caracteres
    e 1 s.
- **`pose_joints` recusa a pele entrando em objetos da cena** (`body_into_object`): as mãos no assento, as costas no
  encosto. Só conta o que esta pose acrescenta à animação de baixo. Objetos presos ao personagem (um chapéu no osso da
  cabeça) e objetos na mão dele não contam.

### Mudado
- **A checagem de apoio (`body_off_support`) usa o centro de massa do corpo**, não mais a posição do quadril. Para
  sentar, as pessoas inclinam o tronco para frente: o quadril vai para trás dos pés, mas o centro de massa fica em
  cima deles. A checagem antiga recusava esse movimento. O centro vem de pesos aproximados por segmento (tronco,
  coxas, braços...).

### Corrigido
- **A ferramenta `read_joints` do MCP enxuto descartava `points`, `contacts` e `objects`** ao encurtar a resposta: a
  leitura funcionava no plugin, mas não chegava ao agente. Achado no teste com agentes; agora há uma checagem no MCP
  ponta a ponta.
- **Uma pose segurada cujo contato de pé termina antes do fim** gerava correções `out_seconds` sem sentido (crescendo
  sem parar). Agora a mensagem diz que o contato solta a perna de uma pose segurada.

### Verificado
- **Mimic sentando na cadeira dos casos difíceis, só com `pose_joints` e o contato de assento:** chutei a altura do
  quadril, e o plugin a corrigiu em 0,027 perna. Pela medição independente do teste de casos difíceis:
  - **assento:** folga de 0,002 perna no fim (cerca de 2 mm), nada dentro do assento nem do encosto;
  - **pés:** sem deslizar e sem afundar; nenhum joelho invertido e nenhum estalo;
  - **apoio:** o centro do corpo sai dos pés no máximo 0,079 perna, em 3 quadros antes de pousar.
  - Sem o plugin, nos casos difíceis, as IAs deixaram o quadril pairando de 2 a 3 cm. Folha em `docs/reports/seat/`.
- **Agentes de verdade, a tarefa "sentar" dos casos difíceis, com o plugin 0.25:**

  | | sem a leitura (MCP com o defeito) | com a leitura |
  |---|---|---|
  | **Claude** | 67 s, US$ 0,38; quadril 0,077 perna acima do assento | 156 s, US$ 0,59; quadril 0,079 acima; achou e corrigiu uma mão dentro da cadeira |
  | **Codex** | 408 s, 1,47 mi tokens; quadril mais de 0,15 acima | 150 s, 0,76 mi tokens; sentou na ponta, quadril 0,007 acima |

  - **Nenhum dos dois pediu render** quando tinha a leitura (antes, um cada).
  - **Os quatro resultados estão limpos:** pés, estalos, nada dentro da cadeira, corpo em cima dos pés.
  - **O Codex resolveu a cadeira alta sozinho,** só com os números: viu a coxa na borda e o quadril alto, e sentou
    na ponta.
  - **O Claude se concentrou nas mãos e não viu o quadril no ar.** O relatório do assento (`worst_gap_leg`) fala da
    pele que encostou, que era a coxa, e ele leu como o quadril.
  - Folhas em `docs/reports/seat/`.
- **Testes:** 140 de unidade, 132 de contrato (6 novos), 99 de integração no Blender (4 novos, 1 pulado como antes),
  MCP ponta a ponta 30/30.

## [0.24.0] — 2026-11-26 (ciclo 24: os dedos como controle, não só dentro do `grasp_object`)

### Adicionado
- **`move_arm` com `palm_on`** (contrato 1.21): uma chave põe a palma contra um objeto, do lado para onde ela está
  virada, mirando o meio do objeto (mais `offset`). O plugin acha o pulso pela pele.
  - **Nunca dentro:** se a mão aberta entraria no objeto (a base do polegar num copo), a mão recua até nenhuma parte
    ficar dentro. `report.palm_on` diz quanto recuou.
- **`close_fingers`**: cada dedo fecha a partir de aberto até tocar a malha do objeto, o próprio corpo ou o
  `max_curl` que a IA permitir.
  - **Medido na pele:** por dedo, a dobra, a folga, o que o parou e para onde a superfície tocada está virada
    (`surface_faces`). Também a folga da palma e se os contatos seguram (`holds`, `why_not`).
  - **Recusa** `nothing_to_touch` (com a folga da palma), `palm_inside_object` e `finger_inside_object`.
- **`hold_object`**: o objeto vai junto com a mão de `seconds` até `release_seconds`, quando fica onde a mão o deixou.
  - **Só se segura de verdade:** precisa de dois contatos empurrando de lados opostos (polegar contra dedos, dedos
    contra a palma). Sem isso, recusa `not_held` com cada parte.
  - **Recusa** soltar dentro de outro objeto (`released_inside`), e avisa quando o objeto fica no ar.
- **`move_arm` recusa a mão atravessando um objeto da cena** no caminho (`hand_into_object`). Um raspão de encostar,
  até 1% do braço, não conta. Objetos na mão deste personagem, enquanto estão na mão, não contam.

### Corrigido
- **Teste de "ponto dentro da malha"** com um raio só dava falso positivo quando o raio passava numa aresta. Agora
  são três raios, e vale a maioria.

### Verificado
- **Copo de tamanho real (8 cm × 11 cm) com o Mimic, só pelos controles novos:** palma por cima, dedos fechando até
  tocar, polegar e mindinho de lados opostos. O copo sobe até o peito sem escorregar (desvio 0,0), volta exatamente ao
  ponto de partida e é solto. Raspões de no máximo 0,107 unidade (cerca de 3,6 mm) ao encostar e ao sair. Folhas em
  `docs/reports/finger-contact/`.
- **Testes:** 139 de unidade, 126 de contrato (9 novos), 95 de integração no Blender (4 novos, 1 pulado: os dedos de
  caixa do fixture A tocam mas não seguram o corrimão, e a recusa é conferida), MCP ponta a ponta 29/29.

## [0.23.0] — 2026-11-26 (ciclo 23: menos tokens e o reparo numa chamada)

### Adicionado
- **`repair_animation`** (contrato 1.20): conserta a animação como ela está, numa chamada, venha de onde vier (chaves
  gravadas pela IA por script também).
  - **Pés que deslizam:** o plugin acha os contatos, prende cada pé onde o contato começa, tira-o de dentro do chão e
    resolve a perna.
  - **Estalos acima de 30° por quadro:** suavizados nos quadros vizinhos, sem mudar o ritmo.
  - **O que não conserta** sai em `remaining`.
  - **É uma camada:** `remove_animation` desfaz.
- **Ferramentas MCP enxutas, o novo padrão:** seis ferramentas (`scene`, `guide`, `do`, `batch`, `read_joints`,
  `capture_frame`) em vez de uma por operação. As definições caem de cerca de 22 mil para cerca de 1,2 mil tokens por
  passo.
  - O `guide` dá o formato de uma operação só quando é usada (curto; `detail` para tudo).
  - O `batch` roda várias operações numa chamada.
  - O `scene` já traz a pose inicial em sliders e o tamanho da perna.
  - `MOTIONBRIDGE_TOOLS=full` volta ao jeito antigo.

### Medido
- **Claude com plugin:** caminhada US$ 0,57 → 0,43; de lado 0,57 → 0,52. Na caminhada, desta vez o agente baixou os
  braços do T sozinho.
- **Codex com plugin:** de 396–574 mil tokens de entrada para 314–453 mil. A variação entre execuções iguais é maior
  que o efeito, e o que sobra é a base do próprio Codex (uns 24 mil tokens por passo) vezes o número de passos (11 a
  13).

  Veja `docs/reports/cycle-023.md`.

- Versões: plugin 0.23.0, motor 0.18.0 e contrato 1.20.

## [0.22.0] — 2026-11-23 (ciclo 22: o corpo como sliders, junto com as operações prontas)

### Adicionado
- **`pose_joints`** (contrato 1.19): o corpo inteiro como sliders. Chaves com ângulos por junta, medidos a partir de um
  corpo neutro (braços e pernas pendurados), os mesmos valores em qualquer rig. As juntas são quadril, coluna,
  pescoço, cabeça, clavículas, braços, antebraços, mãos, coxas, canelas e pés.
  - Valores absolutos ou somados à animação de baixo (`mode: "add"`).
  - Interpolação que não passa do valor das chaves.
  - Entrada e saída suaves; `after` `hold` ou `return`.
- **Contatos declarados:** `contacts` prende um pé onde ele está quando o contato começa. Uma perna não citada fica
  com o pé onde a animação de baixo o tem. Pernas com IK (o Mimic) têm o alvo e o polo movidos.
- **Garantias em cada amostra, recusadas com correções verificadas:**
  - limite da junta e mais de 30° num quadro;
  - perna que não alcança o pé preso, pé abaixo do chão e joelho dobrando para trás;
  - quadril a mais de 0,3 perna dos pés apoiados;
  - braço no tronco ou uma perna na outra (cápsulas, confirmado na malha).
- **`read_joints`:** os valores atuais dos sliders, no formato das chaves, e os ossos, eixos e limites de cada junta.
- **O `walk` devolve `contacts`**, para revisar a caminhada com sliders.

  Veja o [ADR-025](docs/ADR/ADR-025-corpo-como-sliders.md).

### Alterado
- **O balanço dos braços do `walk` sai da pose segurada** por uma operação anterior (`walk.arms.<lado>.from`). Antes
  partia da pose de repouso, e no Mimic os braços ficavam abertos em T. Quando os braços começam erguidos mais de 60°,
  o `walk` avisa (`ARMS_RAISED`, em `report.arms_raised`) e diz como abaixá-los com `pose_joints`.
- **O joelho não estala mais no `walk`:**
  - **o defeito:** nas pernas com IK do Mimic, o joelho ia de 34° dobrado a reto num quadro, a cada pouso;
  - **as causas:** o alcance de uma perna de IK era medido até a cabeça do pé, 1,2 unidade abaixo da ponta da canela
    que o IK leva ao alvo; e a perna podia ficar tão reta quanto de pé parado;
  - **a correção:** o alcance agora é o comprimento dos ossos; no meio da caminhada a perna estica no máximo 97,5% (o
    joelho fica dobrado uns 20° no pouso); no começo e no fim, parado, a perna fica como o rig tem;
  - **a garantia:** o `walk` mede o giro do joelho em cada quadro (`report.max_knee_step_deg`) e recusa acima de 30°
    (`knee_too_fast`). Na corrida e no pulo o limite é 45°, porque ali a perna dobra rápido sem estalar.
- **O andar padrão:** o passo cai de 0,8 para 0,65 perna; o corpo inclina 4° à frente em torno das articulações do
  quadril (`lean_deg`, novo no `walk`); e o corpo segue os pés um pouco à frente no tempo.
- Versões: plugin 0.22.0, motor 0.17.0 e contrato 1.19. Comandos 1.0 a 1.18 continuam válidos. O passo padrão do
  `walk` mudou, então quem não passar `step_length` anda com passos menores.

## [0.21.0] — 2026-11-22 (ciclo 21: recusas que ensinam e a checagem do corpo que estava cega)

### Adicionado
- **Recusa com tudo de uma vez** (contrato 1.18): quando `move_arm` ou `grasp_object` recusa, a recusa traz todos
  os problemas em `details.problems`, e não só o primeiro.
- **Correções em cada problema** (`fixes`):
  - a palma que cabe na torção;
  - o tempo mínimo de entrada ou entre chaves;
  - a direção do cotovelo que não vira;
  - uma chave no meio quando duas poses apontam para lados opostos;
  - o pulso dentro do alcance.
- **Correções verificadas:** o plugin aplica as correções e resolve de novo, até 8 rodadas. `suggested_changes`
  traz as que passaram, com `verified: true`.
- **`on_impossible: "adjust"`:** aplica essas correções em vez de recusar e diz o que mudou (`report.adjusted` e o
  aviso `ADJUSTED`). O padrão continua sendo recusar.
- **`grasp_object` recusa a troca antecipada** (`object_handed_off_early`): quando a animação do próprio objeto o
  entrega à mão antes de os dedos chegarem, o objeto seguia a mão com o deslocamento antigo e teleportava. Era o
  chapéu do show. A correção sugerida é pegar no momento da troca.
- **O braço do `grasp_object` não atravessa o corpo no caminho:** o caminho do braço até o objeto é conferido contra
  o corpo. Quando o caminho reto cruza o corpo, o plugin procura uma pose no meio do caminho que contorna o corpo
  (`waypoint`, na ida e na volta). Se nenhuma servir, recusa com `arm_through_body`.
- **Velocidade do `grasp_object`:** um giro de mais de 30° num quadro, na ida ou na volta, é recusado, com a correção
  em `reach_seconds` ou `return_seconds`.
- **O lado da mão em `report.hand_side`** (frente, trás ou lado do objeto). A frente é preferida quando passa nas
  checagens.

  Veja o [ADR-024](docs/ADR/ADR-024-recusas-que-ensinam.md).

### Corrigido
- **A checagem do braço contra o corpo estava cega no `move_arm`.** O plugin trata como peça mecânica (pistão)
  todo osso com constraint, e a camada do próprio MotionBridge (`MB_reach`) é uma constraint. Assim, depois da
  primeira operação de braço, o braço inteiro deixava de ser checado. O benchmark tinha a mesma regra e não pegava
  o erro. Agora as constraints `MB_*` não contam.
- **A peça do ombro conta como corpo longe da junta.** O que pende da clavícula (a barra de ombro do robô) era
  ignorado. Agora conta como corpo a mais de 30% do alcance da junta do ombro.
- **Correções de tempo respeitam as outras operações:** uma correção que empurraria a janela para cima de outra
  operação do mesmo braço não é aplicada.

### Alterado
- **`move_arm` só confere a malha onde o braço chega perto do corpo.** Os ossos viram cápsulas com a grossura medida
  na malha, e a malha só é medida nesses quadros. As checagens leves (velocidade, viradas) vêm antes, sem malha. Com
  a checagem do corpo funcionando de verdade, os quatro casos do benchmark levam 4,1/50,0/11,3/41,2 s (antes
  45,6/82,7/58,7/507,7 s) e passam com zero quadros do braço dentro do corpo, numa medida independente.

  A primeira medida deste ciclo (3,9/46,9/10,7/39,3 s) saiu com a checagem cega, veja "Corrigido".
- Versões: plugin 0.21.0, motor 0.16.0 e contrato 1.18. Comandos 1.0 a 1.17 continuam válidos, e a recusa mantém
  os campos de antes no topo de `details`.

## [0.20.0] — 2026-11-22 (ciclo 20: o show do Mimic refeito com o plugin)

### Adicionado
- `scripts/demo_mimic_show.py`: refaz o show *Mimic Broadway* numa cópia, uma operação do MotionBridge por batida
  da música. Também retoma a partir de um ponto salvo (`--checkpoint`, `--from-step`).
- `scripts/render_show_video.py`: renderiza a animação quadro a quadro, com retomada, e junta os quadros com o som
  da cena num MP4.

### Corrigido
- **Caminhadas em sequência** (contrato 1.17): uma caminhada segurava o personagem no lugar para sempre, e qualquer
  `walk`, `run`, `jump` ou `move_hips` depois dela era recusado com `CHANNEL_CONFLICT`. Agora uma operação que
  começa depois que a caminhada terminou continua de onde ela deixou o personagem.
  - A operação é calculada sobre a camada da caminhada e registra `continues_from`.
  - Remover a caminhada antes dela é recusado (`has_dependents`).
- **Erro do pé:** a verificação dos pés contava duas vezes a camada que ficou segura e acusava um erro que não
  existia, de até 48 unidades no show.
- **Mensagem de conflito:** dizia "grasp" para qualquer operação.

### Alterado
- Versões: plugin 0.20.0, motor 0.15.0 e contrato 1.17. Comandos 1.0 a 1.16 continuam válidos. A diferença é que
  sequências antes recusadas agora passam.

## [0.19.0] — 2026-11-22 (ciclo 19: o passo de junta controlado)

### Adicionado
- Controles do passo de junta (contrato 1.16), usados com `take_off: "both"` depois de uma corrida:
  - `gather_seconds`: quanto tempo depois da última passada o pé de trás desce;
  - `gather_stance_seconds`: quanto tempo os dois pés ficam no chão antes de empurrar;
  - `gather_keep` (0,2 a 1; 0,5 por padrão): quanto da velocidade da corrida o corpo mantém. Quanto menos ele
    mantém, mais rápido precisa correr.
- Recusas novas:
  - `gather_too_fast`: o pé de trás não teria tempo de balançar. A resposta traz `min_gather_seconds`;
  - `stance_too_short`: os dois pés ficariam menos de 0,06 s no chão.

### Alterado
- Versões: plugin 0.19.0, motor 0.14.0 e contrato 1.16. Comandos 1.0 a 1.15 continuam válidos.

## [0.18.0] — 2026-11-22 (ciclo 18: com quais pés o pulo sai)

### Adicionado
- `jump.take_off` (contrato 1.15): com quais pés o pulo sai.
  - **Parado, `left` ou `right`:** só esse pé empurra. O outro sai do chão no começo do agachamento, e o corpo o
    carrega.
  - **Com corrida, `left` ou `right`:** esse pé é o da última passada, o que dá o impulso.
  - **Com corrida, `both`:** o pé de trás desce ao lado do último. O corpo freia à metade da velocidade, o quadril
    afunda, os braços vão para trás, e os dois pés empurram juntos.
  - **`auto` (o padrão):** os dois pés parado; com corrida, o pé da última passada.

  Veja o [ADR-023](docs/ADR/ADR-023-pes-do-impulso.md).

### Alterado
- Versões: plugin 0.18.0, motor 0.13.0 e contrato 1.15. Comandos 1.0 a 1.14 continuam válidos.

## [0.17.0] — 2026-11-22 (ciclo 17: corrida em curva, pouso num pé, altura exata)

### Adicionado
- `jump.run_up_direction_deg` (contrato 1.14): a corrida de impulso começa indo para um lado e faz a curva até a
  direção do pulo.
  - O corpo vira no máximo `max_turn_per_step_deg` (30) por passada.
  - O caminho segue para onde o corpo está virado, então ninguém corre de lado.
  - Recusa nova: `run_up_too_short`, quando não dá tempo de virar.
- `jump.land_on` (`both`/`left`/`right`): pousa num pé só, e o outro desce ao lado logo depois.

  Veja o [ADR-022](docs/ADR/ADR-022-curva-pouso-e-altura.md).

### Corrigido
- O quadril agora chega à altura pedida no pulo: de 96,7% a 100% nos dez pulos do benchmark, contra 76% a 95%
  antes.
  - O agachamento constante do andar (0,02 perna, para o joelho não travar) também valia no ar, e era exatamente a
    diferença que faltava. No voo, as pernas dobram, e esse agachamento e a suavização da decolagem saem.
  - No ar, a perna dobra em direção ao quadril (medido no tornozelo), e a decolagem esticada não segura o quadril
    embaixo.
- O critério de altura do benchmark subiu de 75% para 95%.

### Alterado
- Versões: plugin 0.17.0, motor 0.12.0 e contrato 1.14. Comandos 1.0 a 1.13 continuam válidos.

## [0.16.0] — 2026-11-22 (ciclo 16: pulo com corrida, pulo em superfícies, desvio com vários picos)

### Adicionado
- `jump.run_up_steps` (contrato 1.13): pulo com corrida.
  - A corrida acelera até a velocidade que leva o corpo à `distance`, contada do pé do impulso, no voo que a altura
    dá.
  - O último pé empurra, e os dois pousam juntos.
  - O corpo tem um só perfil de velocidade: acelera, fica constante no ar e freia no pouso. As pegadas seguem o
    corpo.
  - Recusa `jump_too_long`: a corrida precisaria passar de 7,2 pernas/s.
- `jump.ground` `surface`: pular para cima de um degrau ou caixa, ou para baixo.
  - A altura conta acima da ponta mais alta.
  - Recusas: `jump_too_high` (o topo passaria de 0,6 perna acima da decolagem, contando o degrau) e
    `drop_too_deep` (mais de uma perna para baixo).

  Veja o [ADR-021](docs/ADR/ADR-021-pulo-com-corrida-e-superficies.md).

### Alterado
- O desvio do balanço tem uma lombada para cada lugar em que o pé passa perto do outro, unidas suavemente, em vez
  de uma curva só.
- O rolamento do calcanhar para antes de a pele do pé entrar no chão. O plugin mede isso nos pesos da malha
  (`report.foot_roll_limit_deg`). Na Miku, a ponta do pé é metade pé e metade dedos, e o rolamento fica em 18,9°.
- Versões: plugin 0.16.0, motor 0.11.0 e contrato 1.13. Comandos 1.0 a 1.12 continuam válidos.

## [0.15.0] — 2026-11-22 (ciclo 15: as limitações das pernas)

### Adicionado
- `jump` (contrato 1.12): pular a partir de parado, com os dois pés saindo e pousando juntos.
  - Controles: `distance` e `direction_deg` (0 é no lugar), `turn_deg` (o giro no ar), `height`, `crouch_depth`,
    `load_seconds`, `settle_seconds`, `tuck` e `arm_swing_deg`.
  - O quadril afunda e empurra, o corpo voa num arco balístico e os pés giram e sobem com ele. No pouso, o
    quadril afunda de novo.
  - Recusas: `jump_too_high`, `jump_too_long` e `takeoff_too_flat`.

  Veja o [ADR-020](docs/ADR/ADR-020-limites-das-pernas.md).
- `run.ramp_steps` (2): as primeiras e as últimas passadas são mais curtas e voam menos. A corrida acelera, freia e
  para, e a inclinação acompanha a velocidade.
- Ferramenta MCP `motionbridge_jump`. O benchmark ganhou `bench_walk.py --op jump` e a verificação
  `jumped_as_high_as_asked`.

### Alterado
- `legs_collide` é medido na malha: quanto uma parte da perna afunda na outra, inclusive os pés, além do que já se
  encosta na pose inicial. As cápsulas agora só indicam onde medir; sem malha, continuam valendo.
- O desvio do balanço tem o pico onde o pé passa pelo obstáculo, e não mais sempre no meio do passo.
- Versões: plugin 0.15.0, motor 0.10.0 e contrato 1.12. Comandos 1.0 a 1.11 continuam válidos. Uma corrida
  planejada agora acelera por padrão; com `ramp_steps: 0`, fica como na 1.11.

## [0.14.0] — 2026-11-22 (ciclo 14: pernas cruzadas e corrida)

### Adicionado
- `run` (contrato 1.11): correr com os mesmos controles e garantias do `walk`, mais a fase aérea.
  - `contact_fraction` diz quanto de cada passo o pé fica no chão.
  - No ar, o corpo segue um arco balístico, com a gravidade escalada pela perna.
  - O quadril afunda no pouso (`compress`), o corpo inclina (`lean_deg`) e os braços balançam com os cotovelos
    dobrados (`elbow_bend_deg`).
  - Recusas novas: `flight_too_long` e `stance_too_short`.

  Veja o [ADR-019](docs/ADR/ADR-019-cruzar-e-correr.md).
- `walk` e `run` deixam um pé cruzar na frente do outro (passarela).
  - O balanço contorna o pé e a perna de apoio pela frente ou pelo lado, com o mínimo de desvio.
  - Recusas novas:
    - `hip_too_closed`: o quadril fecharia mais de 30°;
    - `legs_collide`: as pernas se atravessariam (cápsulas com o raio medido na malha).
- Benchmark:
  - `bench_walk.py --op run`;
  - verificação `both_feet_in_the_air_sometimes`;
  - vista de frente das pernas.

  São 20 casos ([relatório](docs/reports/cycle-014.md)).
- Ferramenta MCP `motionbridge_run`.

### Removido
- A recusa `feet_crossed`: cruzar os pés agora é permitido dentro dos limites do corpo.

### Alterado
- Versões: plugin 0.14.0, motor 0.9.0 e contrato 1.11. Comandos 1.0 a 1.10 continuam válidos. A diferença é que
  pegadas cruzadas, antes recusadas, agora podem passar.

## [0.13.0] — 2026-11-21 (ciclo 13: controle do braço)

### Adicionado
- `move_arm` (contrato 1.10): o agente posa um braço por chaves no tempo. Cada chave diz:
  - onde o pulso vai (`hand: {forward, out, up}` a partir do ombro, em comprimentos de braço, no referencial do peito,
    ou `point`);
  - para onde o cotovelo aponta (`elbow`);
  - para onde vira a palma (`palm`);
  - quanto o punho dobra (`wrist_bend_deg`, `wrist_side_deg`);
  - se o braço para na chave ou passa por ela (`pass_through`).

  Também há `in_seconds`/`out_seconds` para sair da animação e voltar a ela, e `after: "hold"` para manter a última
  pose. Veja o [ADR-018](docs/ADR/ADR-018-controle-do-braco.md).
- Movimento:
  - o pulso anda em arco em volta do ombro;
  - a entrada e a saída são chaves lidas da própria animação, com as mesmas checagens, e as bordas da janela são
    exatamente a animação;
  - o cotovelo é uma dobradiça de verdade (`HingeArm`), sem viradas.
- Recusas: `hand_out_of_reach`, `elbow_overfolded`, `elbow_along_arm`, `shoulder_beyond_range`, `forearm_twisted`,
  `palm_along_forearm`, `arm_into_body` (interseção de superfícies, relativa à animação original; pistões não contam
  como corpo) e `too_fast` (mais de 30° num quadro).
- `scripts/bench_arm.py`: pulso onde pedido, sem estalos, cotovelo sem saltos, braço fora do corpo, nada muda antes;
  poses do show do Mimic ([relatório](docs/reports/cycle-013.md)).
- Ferramenta MCP `motionbridge_move_arm`.

### Alterado
- Versões: plugin 0.13.0, motor 0.8.0 e contrato 1.10. Comandos 1.0 a 1.9 continuam válidos.

## [0.12.0] — 2026-11-21 (ciclo 12: chão irregular e ponto do pé)

### Adicionado
- `walk.ground` (contrato 1.9). Veja o [ADR-017](docs/ADR/ADR-017-chao-e-ponto-do-pe.md).
  - `surface` + `ground_objects`: os pés pisam no topo das malhas da cena (degraus, rampas, terreno), com
    `footfalls` ou por intenção.
  - `given`: cada pegada diz a altura do chão (`at.up` ou a altura de `point`).
  - O pé sobe e desce com o chão, inclina numa rampa e fica reto sobre uma borda; o corpo sobe junto.
  - Ao subir, o pé sobe antes de avançar; ao descer, avança antes de descer. Sobre uma superfície, o balanço sobe
    só o necessário para a sola não raspar (`swing_lift`).
- `footfalls[].contact` (`ankle`, `heel`, `ball`, `toe`): qual ponto do pé fica exatamente sobre o lugar pedido,
  medido na malha do próprio pé.
- Novas recusas: `no_ground_under_foot`, `foot_off_edge`, `slope_too_steep`, `step_too_high`, `swing_hits_ground`.
- Benchmark:
  - `--build-ground` monta chão, degraus e rampas em pernas;
  - novas verificações `feet_rest_on_the_ground` e `no_foot_in_the_ground`, medidas nos vértices do pé;
  - câmera de perfil que acompanha o corpo, com setas do joelho e da ponta do pé.

  São 15 casos aprovados ([relatório](docs/reports/cycle-012.md)).

### Corrigido
- O rolamento do calcanhar empurrava os dedos para dentro do chão (até 2,4% da perna na Miku). Isso já acontecia
  desde a 0.10.0 e nunca tinha sido medido. Agora o osso dos dedos fica plano enquanto o pé gira na articulação. Sem
  osso de dedo, o pé gira na ponta da sola (medida na malha; sem malha, na ponta do osso do pé).

### Alterado
- Versões: plugin 0.12.0, motor 0.7.0 e contrato 1.9. Comandos 1.0 a 1.8 continuam válidos. No chão plano, pegadas,
  queda do quadril e escorregamento continuam os mesmos; a única diferença é que agora os dedos ficam planos.

## [0.11.0] — 2026-11-21 (ciclo 11: pegadas controladas pelo agente)

### Adicionado
- `walk.footfalls` (contrato 1.8): o agente diz onde cada pé pousa (`at: {forward, left}` a partir de onde o
  personagem estava, ou `point`), para onde aponta (`turn_deg`) e quando (`land_seconds`, `swing_seconds`).
  O plugin mantém os pés plantados, move o corpo entre eles, resolve as pernas e garante o joelho.
  Veja o [ADR-016](docs/ADR/ADR-016-pegadas.md).
- Pegadas impossíveis são recusadas antes de resolver, com o índice da pegada e o motivo:
  - de tempo: `both_feet_in_air`, `lift_before_landing`, `not_in_order`, `swing_too_fast`, `lift_before_start`;
  - de geometria: `step_too_long`, `feet_too_close`, `feet_crossed`, `swing_hits_foot`, `feet_twisted`.
- Qualquer `walk` devolve `walk.plan.footfalls` no formato de entrada: dá para planejar por intenção, editar e
  reenviar.
- O benchmark mede onde o tornozelo pousou (`footfalls_where_asked`). São 11 casos aprovados
  ([relatório](docs/reports/cycle-011.md)).

### Alterado
- Uma perna que não alcança o pé agora é recusada (`SOLVER_FAILED`, `leg_out_of_reach`), não só avisada.
- O rolamento do pé é calculado por passo, conforme quanto aquele passo avança.
- Versões: plugin 0.11.0, motor 0.6.0 e contrato 1.8. Comandos 1.0 a 1.7 continuam válidos.

## [0.10.0] — 2026-11-21 (ciclo 10: andar)

### Adicionado
- `walk` (contrato 1.7): andar com os pés plantados, sobre a animação existente, sem editá-la.
  - Destino: uma distância numa direção, até um alvo (parando a `stop_distance`) ou só virar no lugar (`turn_deg`).
  - `face: "keep"` para passos laterais (sem cruzar as pernas) ou para andar de costas.
  - O plano dos passos (`gait.py`) é Python puro: pegadas, tempo, corpo que começa e para devagar, balanço sobre o pé
    de apoio e braços em oposição.
  - O quadril desce só o que as pernas precisam, e o calcanhar sobe sobre a ponta do pé antes de sair do chão.
  - Pernas FK são resolvidas; pernas IK do rig têm o controle do pé e o pole movidos.
  - O deslocamento vai para o osso `root`, e o personagem fica onde andou.
  - Veja o [ADR-015](docs/ADR/ADR-015-andar.md).
- Ferramenta MCP `motionbridge_walk`.
- Benchmark `scripts/bench_walk.py`: 7 casos na Miku (FK) e no Mimic (IK, também sobre o show). O pé plantado
  escorrega no máximo 0,03% da perna ([relatório](docs/reports/cycle-010.md)).

### Alterado
- Conflitos entre camadas consideram também os ossos em comum. Uma camada que se mantém depois de acabar, como o
  deslocamento do andar, conflita com operações posteriores nos mesmos ossos.
- O solver de dois ossos aceita uma dica de direção do joelho/cotovelo (`pole_hint`).
- Versões: plugin 0.10.0, motor 0.5.0 e contrato 1.7. Comandos 1.0 a 1.6 continuam válidos.

## [0.9.0] — 2026-11-21 (ciclo 9: tronco e gestos de corpo)

### Adicionado
- `move_torso` (contrato 1.6): inclinar para a frente ou para o lado e girar o tronco, repartido entre os ossos
  da coluna e com limite por osso.
- `body_gesture` (contrato 1.6):
  - `nod` (sim), `shake` (não) e `tilt`, na cadeia do pescoço;
  - `shrug`, nas clavículas;
  - `wave`: braço ao lado da cabeça e mão aberta balançando, com os dedos voltando ao que eram.
  Tudo sobre a animação existente, sem editá-la. Veja o [ADR-014](docs/ADR/ADR-014-tronco-e-gestos.md).
- Ferramentas MCP `motionbridge_move_torso` e `motionbridge_body_gesture`.
- Benchmark `scripts/bench_body.py`: 7 casos no Mimic (show) e na Miku, todos com erro de 0,0° na pose avaliada
  ([relatório](docs/reports/cycle-009.md)).

### Corrigido
- Quatérnios de animação não unitários eram usados crus pelo solver de dois ossos e pelo cálculo do delta da
  camada. Isso deixava até 2,9° de erro na mão sobre um braço animado. Afetava a pegada, o `point_at`, o `touch`
  e o `wave`, e agora é normalizado.

### Alterado
- Versões: plugin 0.9.0 e contrato 1.6. Comandos 1.0 a 1.5 continuam válidos.

## [0.8.0] — 2026-11-21 (ciclo 8: mover o quadril com os pés plantados)

### Adicionado
- `move_hips` (contrato 1.5): o quadril desce, vai para a frente ou para o lado (em frações do comprimento da
  perna) durante uma janela e volta, com os pés onde a animação os deixava.
  - Pernas FK são resolvidas a cada chave.
  - Pernas que o rig já planta com IK, como as do Mimic, ficam com o rig e são conferidas (`legs_mode`).
  - Não precisa calibrar a mão.
  Veja o [ADR-013](docs/ADR/ADR-013-move-hips.md).
- A camada sobre a animação ganhou deslocamento de posição: `locations` por chave, curvas de `location` e prévia
  composta.
- Ferramenta MCP `motionbridge_move_hips`.
- Benchmark `scripts/bench_hips.py`: Miku (FK, pés escorregando no máximo 0,000001) e Mimic no show (IK, 0,0)
  ([relatório](docs/reports/cycle-008.md)).

### Alterado
- Versões: plugin 0.8.0 e contrato 1.5. Comandos 1.0 a 1.4 continuam válidos.

## [0.7.0] — 2026-11-21 (ciclo 7: apontar e tocar)

### Adicionado
- `point_at` (contrato 1.4): um dedo aponta para um objeto, um osso, um ponto ou a câmera durante uma janela e
  volta. O braço mira até a linha do dedo passar pelo alvo, seguindo-o se ele se mover.
- `touch` (contrato 1.4): a ponta do dedo pousa na superfície de um objeto, de um ponto ou de uma parte do
  corpo, inclusive do próprio personagem (`{object, bone}`), fica lá e volta. O contato é calibrado e medido na
  malha (folga e penetração).
- Nas duas operações:
  - o resultado é uma camada sobre a animação do braço, sem editá-la;
  - os dedos fazem o gesto de apontar e, no fim, voltam ao estado que tinham;
  - um alvo fora de alcance é relatado (`TARGET_OUT_OF_REACH`).
  Veja o [ADR-012](docs/ADR/ADR-012-point-touch.md).
- Ferramentas MCP `motionbridge_point_at` e `motionbridge_touch`.
- Benchmark `scripts/bench_aim.py`: no show, a garra esquerda do Mimic aponta uma estrela (até 0,9°) e toca o
  próprio peito (pele encostando, 0,02 de afundamento) ([relatório](docs/reports/cycle-007.md)).

### Alterado
- Versões: plugin 0.7.0 e contrato 1.4. Comandos 1.0 a 1.3 continuam válidos.

## [0.6.0] — 2026-11-20 (ciclo 6: olhar para um alvo)

### Adicionado
- `look_at` (contrato 1.3): olhos, cabeça e pescoço viram para um alvo durante uma janela de tempo e voltam.
  Veja o [ADR-011](docs/ADR/ADR-011-look-at.md).
  - **Alvo:** um objeto, um osso (a cabeça de outro personagem, a própria mão), um ponto ou a câmera.
  - **Detecção:** a cadeia e a direção do rosto vêm dos nomes e dos olhos, sem calibrar a mão.
  - **Divisão:** a virada é repartida entre pescoço, cabeça e olhos, cada um com limite.
  - **Alvo em movimento:** é seguido frame a frame.
  - **Camada:** o olhar é aplicado sobre a animação da cabeça, sem editá-la.
  - **Verificação:** cada chave é verificada na cena reavaliada. Um alvo preso à própria cabeça é relatado
    (`LOOK_TARGET_ON_HEAD`) e não torce o pescoço. Um alvo além dos limites também é relatado (`LOOK_LIMITED`).
- Ferramenta MCP `motionbridge_look_at`.
- Benchmark `scripts/bench_look.py`: no show, o Mimic olha para o chapéu enquanto o tira. Todas as verificações
  foram aprovadas ([relatório](docs/reports/cycle-006.md)).

### Alterado
- Commit, prévia, validação e remoção aceitam animação só de corpo, sem perfil da mão (perfil `body_only`).
- `validate_animation` com `committed: true` funciona quando só há camadas (sem clipes de dedos), e o relatório
  de um plano traz `looks`.
- Versões: plugin 0.6.0 e contrato 1.3. Comandos 1.0 a 1.2 continuam válidos.

## [0.5.0] — 2026-11-20 (ciclo 5: pegada sobre um corpo já animado)

### Adicionado
- `grasp_object` funciona sobre animação de terceiros, sem alterar nenhuma chave ou constraint do animador. Veja o
  [ADR-010](docs/ADR/ADR-010-pegada-sobre-animacao.md).
  - **Braço animado:** a pegada vira uma camada de deltas (`arm_mode: "layer"`). Cada osso recebe um constraint
    Action `MB_reach`, e o delta é identidade fora da janela da pegada.
  - **Objeto com animação ou constraints próprios:** o objeto é segurado por um hold sobreposto
    (`attach.mode: "overlay"`), com um empty preso à mão e um Copy Transforms ligado por driver. Ele é lido um
    frame antes quando a animação dele muda no frame da pegada, e é solto (`attach.release_seconds`) quando essa
    animação muda de novo.
- Benchmark no `mimic_show.blend`: a mão pega o chapéu pela aba no frame 32, onde o show original fazia o chapéu
  saltar 4,6 unidades. Todas as verificações foram aprovadas, inclusive as chaves originais intactas e o chapéu de
  volta à própria animação depois do frame 400 ([relatório](docs/reports/cycle-005.md)).
- `scripts/bench_grasp.py`: `--on-conflict` e as verificações `original_animation_untouched`,
  `arm_unchanged_outside_reach` e `object_back_to_its_animation`.

### Alterado
- A validação de um plano assume o `on_conflict` dado no planejamento: com `replace_owned`, os clipes que o commit
  vai substituir saem da validação (`scope.assumes_replaced`).
- `capture_frame` com `plan_id` leva a cena para o instante pedido antes da imagem, então o corpo, os objetos e um
  braço em camada aparecem como estão naquele instante.
- Uma prévia silencia a camada de braço já gravada nos ossos que mostra, para não aplicar o delta duas vezes.
- Versões: plugin 0.5.0 e motor 0.4.0 (commits antigos são regravados na próxima gravação). O contrato continua 1.2,
  porque as respostas só ganharam campos.

### Corrigido
- Planejamento de chaves: limites de clipes a menos de 0,01 frame (por exemplo, um clipe gravado com 4 casas que
  termina 0,001 frame antes do próximo) viravam duas chaves. O Blender guarda só uma, com a interpolação errada,
  e a fidelidade chegava a 3,7°. Agora viram uma chave só.

## [0.4.0] — 2026-11-20 (ciclo 4: pegar objetos)

### Adicionado
- `grasp_object` (contrato 1.2): o braço leva a mão até uma borda fina do objeto. Cada dedo fecha até tocar a malha,
  com o polegar do lado oposto e sem atravessar o corpo, e o objeto passa a seguir a mão sem salto, de forma
  reversível. O relatório traz o contato de cada dedo medido na malha deformada. Ferramenta MCP
  `motionbridge_grasp_object`. Veja o [ADR-009](docs/ADR/ADR-009-pegada-de-objetos.md).
- Benchmark `scripts/bench_grasp.py` (o Mimic tira o chapéu pela aba, com todas as verificações aprovadas) e testes
  de pegada no contrato (9) e no Blender (5).
- `validate_animation` confere as chaves do braço; `inspect_animation` e `list_characters` mostram as pegadas.

### Corrigido
- Captura de imagem: câmeras ligadas a marcadores da timeline e o compositor da cena deixavam todas as vistas iguais.
  Agora são desligados durante a captura, que também corta o que fica à frente da mão.

### Alterado
- Versões: plugin 0.4.0, motor 0.3.0 (commits antigos são regravados na próxima gravação), contrato 1.2, estado 1.2.

### Corrigido (interface e MCP, antes da pegada)
- Calibração pela interface: depois do *Analyze Rig*, o painel *Character* continuava mostrando "Needs Calibration"
  com o mesmo botão, e o *Confirm Mapping* ficava no painel *Rig Mapping*, que começa fechado. Quem testava ficava
  repetindo a análise sem nunca salvar (visto no teste manual com a Miku). Agora o painel mostra "Step 2 of 2" com o
  botão **Save Calibration**, e o painel *Hands* avisa que os sliders não fazem nada antes da calibração.
- `propose_rig_profile` devolve `next_step`, deixando explícito para o agente que a proposta é um rascunho e que o
  próximo passo é `calibrate_rig`.

### Alterado (atritos do teste real de agente, MB-005)
- MCP: `plan_animation`, `commit_animation`, `animate_gesture` e `set_semantic_pose` devolvem um resumo por clip
  (3,3 vezes menor no plano do teste de ponta a ponta). `verbose: true` devolve a resposta completa. O contrato JSON do motor
  não mudou.
- MCP: `capture_frame` aceita `plan_id` + `seconds` e mostra um plano não gravado numa chamada só, restaurando a pose.
  A resposta traz `source` (`plan`, `preview` ou `scene`). Com uma prévia ativa, o `frame` deixa de ser informado
  como o frame da cena, e pedir um `frame`/`seconds` é recusado, porque a imagem misturaria a prévia com a timeline.
- `list_characters` traz `profile_review`, com os controles de confiança baixa do perfil salvo.

## [0.3.0] — 2026-11-19 (ciclo 3: M4, ponte para agentes)

O plano numera o M4 como 0.4.0. Ele veio antes do M3 (rosto) por decisão do roteiro, e a versão segue SemVer.

### Adicionado
- Agent Bridge no Blender (painel *Agent Bridge*): só em 127.0.0.1, token por sessão, fila na thread principal,
  timeout, limites e log de auditoria; desligada por padrão. Permissão `network` declarada no manifesto.
- Servidor MCP `mcp_server/motionbridge_mcp.py` (stdio, só biblioteca padrão), com 16 ferramentas geradas dos schemas
  1.1, inclusive `motionbridge_capture_frame`, que devolve a imagem da mão.
- `scripts/bridge_host.py` (ponte em Blender sem janela) e `scripts/e2e_mcp.py` (C7 ponta a ponta, 21 verificações).
- Prévias: escala de câmera automática e `--gestures`/`--side`.

### Corrigido
- Nomes anatômicos VRM/Unity (`index_proximal`, `little_distal`, `thumbMetacarpal`) contam como numeração e deixam
  de baixar a confiança (achado no teste com um personagem GLB real).

## [0.2.0] — 2026-11-19 (ciclo 2: M2)

### Adicionado
- Controles 1.1: `spread` por dedo, `thumb_opposition` e `relax` por mão, em `set_semantic_pose` e nos sliders.
- Calibração 1.1: eixo/sinal de spread por geometria, oposição do polegar escolhida por cinemática direta
  (`kinematics.py`) e ajuste de contato polegar–indicador por rig (`contacts.thumb_index`).
- Gestos `relaxed`, `spread`, `pinch`, `ok`, `peace`, `grip` e as sequências `count` e `wave_fingers` (várias
  batidas numa operação só).
- Políticas `on_conflict: "blend"` (camada com `blend_weight`) e `"schedule_after"`; timeline em camadas.
- Rigs de controle: cadeias pelo ancestral do mesmo grupo, preferência por custom shapes, constraints/drivers que
  reescrevem rotação marcados; fixture Rigify (`assets/rig_fixture_c.blend`).
- Migração de perfis 1.0 → 1.1 (`calibrate_rig` `mode: "extend_saved"`, botão *Add Spread & Opposition*) com backup.
- UI: sliders de spread/oposição/relax, dez presets, parâmetros de count/wave, *On Overlap*, assistente de mapeamento
  (próximo dedo a revisar, conta-gotas por junta, Test Spread), Timeline agrupada por operação.
- Testes: 77 unitários, 37 de contrato, 35 de integração no Blender (inclui Rigify e migração), 22 passos de UI.

### Alterado
- Gestos de pose definem a mão inteira (spread, oposição e relax em 0), então o hash de `open_hand`/`fist`/`point`/
  `thumbs_up` mudou: reenviar um comando 0.1.0 com o mesmo `operation_id` pede `replace_owned`.
- O fingerprint usa constante própria; perfis 0.1.0 continuam reconhecidos.
- `inspect_rig` expõe `custom_shape`, `driven` e `visible` por osso.

### Limitações conhecidas
- Contato medido nos ossos, não na malha; oposição com confiança `medium`. Auto-Rig Pro não testado.
- Sobreposições com `blend` e janelas de relax/stagger diferentes geram mais chaves (refino por frame).

## [0.1.0] — 2026-11-19 (ciclo 1: M0 e M1)

### Adicionado
- Core Python puro `motionbridge_core` (sem `bpy`): validador JSON Schema sem dependências, matemática de
  quaternions/Euler (port das rotinas do Blender), easing, detecção de dedos com confiança, calibração geométrica
  de eixo/sinal por quiralidade da mão, fingerprint de rig, gestos `open_hand`/`fist`/`point`/`thumbs_up`,
  timeline semântica com detecção de conflitos, planejamento de chaves esparsas com refinamento adaptativo e modo
  bake, validação (limites, continuidade, tempo, fidelidade), motor de operações v1.
- Contratos `schemas/command_v1`, `response_v1`, `rig_profile_v1` e rascunho `viseme_cues_v1` (M3).
- Extensão Blender (`blender_manifest.toml`, mínimo declarado 5.3.0) com adaptadores para Actions com slots/layers,
  NLA, prévia estática/ao vivo com handlers que impedem salvar poses temporárias, persistência de perfis
  (Text datablock + pasta de dados do usuário), UI na barra lateral (Character, Rig Mapping, Hands, Timing,
  Timeline, Diagnostics, About), `api.execute()` e execução de arquivos JSON/JSONL.
- Fixtures geradas por script (`rig_fixture_a` T-pose, `rig_fixture_b` estilo Mixamo/A-pose/Euler).
- Scripts: build/validação do ZIP com SHA-256, testes no Blender em perfil isolado, CLI headless, prévias
  renderizadas, passada de UI automatizada (`ui_walkthrough.py`, roteiro MB-003 numa janela real),
  orquestrador `run_all_tests.py`.
- Testes: 51 unitários, 26 de contrato, 27 de integração no Blender 5.3.0, 16 passos de UI.

### Limitações conhecidas
- Suportado e testado apenas no Blender 5.3.0 / Windows 10 (4.5 LTS fora do escopo por decisão do mantenedor);
  Linux/macOS não testados.
- Polegar: direção de flexão estimada por heurística (confiança `medium`); oposição só no M2.
- Chaves esparsas em quaternion aproximam a progressão angular exata (nlerp): erro máximo medido 1,07–1,17°.
- `on_conflict: "blend"` reservado para o M2.
