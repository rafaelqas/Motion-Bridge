# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões seguem SemVer.
O contrato JSON tem versão própria (`schema_version` 1.1; comandos 1.0 continuam válidos).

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
