# Guia rápido para agentes

O agente **não** manipula `pose.bones[...].rotation_*`. Ele envia comandos JSON v1 e lê respostas estruturadas.

## Fluxo recomendado (cenário C7)

1. `get_capabilities` — versões, gestos, limites.
2. `list_characters` → escolha `character_id`; `inspect_rig` se precisar do esqueleto.
3. `propose_rig_profile` — se `needs_review` for `true`, leia `low_confidence` e as `reasons`.
4. `calibrate_rig` — com `mapping_overrides`/`joint_overrides` quando necessário. Baixa confiança exige correção ou
   `confirm_low_confidence: true` (decisão consciente).
5. `plan_animation` com `dry_run: true` — confira `conflicts` e `frame_range`.
6. `preview_animation` (`time_seconds` para inspecionar uma pose) → `validate_animation` com o `plan_id`.
7. Corrija só o que falhou (parâmetros, tempos). Limite as tentativas e compare métricas entre elas.
8. `cancel_preview` → `commit_animation`.
9. `validate_animation` com `committed: true`; `inspect_animation` devolve os `operation_id` editáveis.
10. Salve o arquivo (pela ferramenta que controla o Blender ou `mb_cli.py --save`).

Conflitos nunca devem ser resolvidos sobrescrevendo. As saídas são escolher outro tempo ou outro `operation_id`, ou
pedir explicitamente uma política (todas afetam só clips do próprio MotionBridge):

- `on_conflict: "schedule_after"`: o clip novo começa quando os sobrepostos terminam. A resposta diz para quando ele
  foi movido.
- `on_conflict: "blend"` com `blend_weight`: o clip novo vira uma camada por cima, por exemplo uma leve abertura
  durante um punho.
- `on_conflict: "replace_owned"`: substitui os clips sobrepostos.

## Controles e gestos do contrato 1.1

- Mão inteira com um comando só: `set_semantic_pose` com `fingers: {"index": {"curl": 0.2, "spread": 1}}`,
  `thumb_opposition` e `relax`.
- Gestos de pose: `relaxed`, `spread`, `pinch`, `ok`, `peace`, `grip`, além dos quatro do 1.0. `pinch` e `ok` usam o
  ajuste de contato calibrado para o rig, então as pontas se tocam.
- Sequências: `count` (`sequence: [1, 2, 3]`) e `wave_fingers` (`cycles`, `amplitude`). São uma operação só, com
  várias batidas.
- Se o perfil for 1.0 (`list_characters` mostra `hand_controls: false`), rode `calibrate_rig` com
  `"mode": "extend_saved"` antes de usar spread ou oposição. O mapeamento e as correções são mantidos, e o arquivo
  antigo vira backup.

```json
{"schema_version": "1.1", "command_id": "p1", "operation": "animate_gesture", "character_id": "RigA",
 "operation_id": "pinch_r", "payload": {"gesture": "pinch", "side": "right", "start_seconds": 2.0,
 "duration_seconds": 0.5, "output": "commit", "on_conflict": "schedule_after"}}
```

Exemplos prontos: [`examples/m2_gestures_plan.json`](../examples/m2_gestures_plan.json) (todos os gestos novos num
plano) e [`examples/m2_blend_layer.json`](../examples/m2_blend_layer.json) (camada com `blend`).

## Pegar um objeto (`grasp_object`, contrato 1.2)

Para segurar algo da cena (um chapéu pela aba, um prato pela borda), não tente compor braço e dedos à mão:

```json
{"schema_version": "1.2", "command_id": "g1", "operation": "grasp_object", "character_id": "Mimic",
 "operation_id": "tira_chapeu", "payload": {"object": "Chapeu_Tyrolean", "side": "right", "grasp_seconds": 1.0,
 "output": "plan"}}
```

O solver escolhe uma borda fina do objeto, de preferência a mais externa, e testa centenas de posições da mão. Ele
fica com uma em que a palma e os dedos não entram no objeto nem no corpo, o polegar e o indicador encostam em lados
opostos e o braço alcança. A resposta traz `grasp.report.contacts` (distância de cada dedo à malha, medida na malha
deformada), `opposite_sides` e `all_touching`. Confira com `capture_frame` (`plan_id` + `seconds`) e grave com
`commit_animation`. O objeto passa a seguir a mão a partir do contato. `remove_animation` desfaz tudo, inclusive
a ligação do objeto.

**Cena já animada (0.5.0).** Se o braço já tem animação própria (o corpo de um show), a resposta traz
`grasp.arm_mode: "layer"` e `layered_over`. O braço segue a animação original e é desviado só durante a pegada,
por uma camada que nunca edita as chaves. Se o objeto tem animação ou constraints próprios, ele vem com
`grasp.attach.mode: "overlay"` e é segurado até `attach.release_seconds`, quando a animação dele o retoma. Se os
dedos daquela mão já têm clipes do MotionBridge no intervalo, como uma "pegada" antiga só de dedos, planeje e grave
com `on_conflict: "replace_owned"`. A validação do plano já considera a substituição.

Erros úteis: `UNREACHABLE_TARGET` (fora do alcance do braço, com a distância), `SOLVER_FAILED` com `reason`
(`no_thin_part`, `no_graspable_edge`, `no_valid_grasp` e a contagem de rejeições por motivo) e `CHANNEL_CONFLICT`
(outra pegada do mesmo braço no mesmo intervalo, ou clipes de dedos já gravados no caminho).

## Olhar para algo (`look_at`, contrato 1.3)

Para o personagem olhar para um objeto, para outro personagem, para a própria mão ou para a câmera:

```json
{"schema_version": "1.3", "command_id": "o1", "operation": "look_at", "character_id": "Mimic",
 "operation_id": "olha_chapeu", "payload": {"target": {"object": "Chapeu_Tyrolean"}, "start_seconds": 0.3,
 "duration_seconds": 2.4, "output": "plan"}}
```

- **Sem calibração:** não precisa calibrar a mão. A cadeia (pescoço, cabeça, olhos) vem dos nomes. Confira
  `look.report.head`, `neck`, `eyes` e `forward_source`. Se algo estiver errado, passe `bones` e/ou `forward`.
- **Formas de alvo:** `{"object": "Nome"}`, `{"object": "Outro", "bone": "head"}`, `{"point": [x, y, z]}` ou
  `{"camera": true}`.
- **Leia `look.report`:**
  - `max_aim_error_deg`: até cerca de 1° significa que o olhar acerta.
  - `clamped_keys`: chaves em que um limite foi atingido (aviso `LOOK_LIMITED`).
  - `target_follows_head_ranges`: trechos em que o alvo está preso à cabeça e não pode ser olhado (aviso
    `LOOK_TARGET_ON_HEAD`).
- **Ajustes:** `limits_deg`, `head_share` (quanto a cabeça faz e quanto o pescoço faz) e `use_eyes`.
- **Ordem com a pegada:** grave a pegada antes. O olhar é resolvido sobre a cena como ela está, inclusive o
  objeto na mão.

## Apontar e tocar (`point_at` e `touch`, contrato 1.4)

```json
{"schema_version": "1.4", "command_id": "a1", "operation": "point_at", "character_id": "Mimic", "operation_id": "aponta",
 "payload": {"side": "left", "target": {"object": "Estrela_0"}, "start_seconds": 8.6, "duration_seconds": 1.2}}
{"schema_version": "1.4", "command_id": "t1", "operation": "touch", "character_id": "Mimic", "operation_id": "mao_peito",
 "payload": {"side": "left", "target": {"object": "Mimic", "bone": "spine_04"}, "touch_seconds": 5.9}}
```

- **Calibração:** precisam da mão calibrada, porque o dedo que aponta vem do perfil. O braço vira uma camada
  sobre a animação, e os dedos fazem o gesto de apontar e voltam ao que eram (`hand_pose: "keep"` deixa os dedos
  como estão).
- **`point_at`:** confira `point.report.max_aim_error_deg` (até ~2°).
- **`touch`:** confira `touch.report.touching`, `contact_distance` e `penetration`. Para tocar o próprio corpo,
  use `{object: <armature>, bone: <osso>}`: o ponto é a frente daquela parte, e o braço que toca é ignorado na
  superfície.
- **Fora de alcance:** `TARGET_OUT_OF_REACH`. O braço para esticado; aproxime o personagem ou mude o tempo.
- **Conflitos:** clipes de dedo já gravados na janela dão `CHANNEL_CONFLICT`. Escolha uma janela livre ou use
  `on_conflict: "replace_owned"`.

## Mover o quadril com os pés plantados (`move_hips`, contrato 1.5)

```json
{"schema_version": "1.5", "command_id": "h1", "operation": "move_hips", "character_id": "Armature", "operation_id": "agacha",
 "payload": {"offset": {"down": 0.15, "side": 0.05}, "start_seconds": 1.0, "duration_seconds": 2.0}}
```

- **Deslocamento:** `offset` em frações do comprimento da perna. `down` agacha, `forward` vai para a frente e
  `side` vai para a esquerda do personagem.
- **Sem calibração:** não precisa calibrar a mão. O quadril e as pernas vêm dos nomes; confira
  `hips.report.pelvis`, `legs` e `legs_mode` (`solved` para uma perna FK resolvida, `rig_ik` quando o rig já
  planta o pé).
- **Leia `hips.report`:** `max_foot_drift` (quanto o pé saiu do lugar) e `max_pelvis_error`. O aviso
  `LEG_OUT_OF_REACH` indica uma perna esticada além do alcance.
- **Pés livres:** `plant_feet: false` deixa as pernas acompanharem o quadril.

## Tronco e gestos de corpo (`move_torso`, `body_gesture`, contrato 1.6)

```json
{"schema_version": "1.6", "command_id": "b1", "operation": "move_torso", "character_id": "Mimic", "operation_id": "inclina",
 "payload": {"bend_deg": 30, "twist_deg": 25, "start_seconds": 5.3, "duration_seconds": 1.4}}
{"schema_version": "1.6", "command_id": "b2", "operation": "body_gesture", "character_id": "Mimic", "operation_id": "acena",
 "payload": {"gesture": "wave", "side": "left", "start_seconds": 8.6, "duration_seconds": 1.6}}
```

- **Tronco:** `bend_deg` (+ para a frente), `side_deg` (+ para a esquerda do personagem) e `twist_deg` (+ girando
  para a esquerda). O giro é repartido pela coluna, com `limit_per_bone_deg` (25) por osso; acima disso, o aviso
  é `MOTION_LIMITED`.
- **Gestos:** `nod`, `shake`, `tilt` (`side` = para onde inclina), `shrug` e `wave` (`side` = qual braço).
  Ajustes: `amplitude_deg` e `cycles`.
- **Calibração:** só o `wave` precisa da mão calibrada; a mão abre e volta ao que era (`hand_pose: "keep"` deixa os
  dedos como estão).
- **Conflitos:** um gesto de cabeça e um `look_at` na mesma janela são `CHANNEL_CONFLICT`. Escolha uma janela livre
  para cada um.

## Andar (`walk`, contrato 1.7)

```json
{"schema_version": "1.7", "command_id": "w1", "operation": "walk", "character_id": "Armature", "operation_id": "vai",
 "payload": {"target": {"point": [1.2, -1.2, 0]}, "stop_distance": 0.3, "start_seconds": 1.0}}
{"schema_version": "1.7", "command_id": "w2", "operation": "walk", "character_id": "Armature", "operation_id": "lado",
 "payload": {"distance": 0.6, "direction_deg": 90, "face": "keep", "start_seconds": 4.0}}
```

- **Para onde:**
  - `distance` (unidades do mundo) + `direction_deg`: 0 frente, 90 esquerda, 180 trás, −90 direita;
  - ou `target` + `stop_distance`;
  - ou só `turn_deg`, para virar no lugar.
- **`face`:** `travel` vira para onde anda; `keep` mantém a frente (passo lateral, andar de costas).
- **Ritmo:** `steps_per_second` (1,8) ou `duration_seconds`; `step_length` em comprimentos de perna (0,8).
- **O que conferir na resposta:**
  - `walk.plan`: os passos, as pegadas com os tempos e a posição de cada pé, e `end_seconds`;
  - `walk.report.max_foot_error`: o erro do pé;
  - `walk.arms`: se cada braço balançou. Um braço ocupado por outra operação não balança.
- **Recusas:** um passo impossível nunca é gravado. Um joelho que dobraria ao contrário ou uma perna que não alcança
  o pé dá `SOLVER_FAILED` (`reason` diz qual).
- **Depois do andar o personagem fica no destino.** Uma operação no quadril depois do andar é `CHANNEL_CONFLICT`;
  antes dele, é aceita. Gestos, olhar e tronco podem ser feitos durante o andar.

## Pegadas controladas (`walk.footfalls`, contrato 1.8)

Em vez de dizer para onde ir, diga onde cada pé pousa. O plugin não escolhe nada, só garante que o corpo consegue.

```json
{"schema_version": "1.8", "command_id": "w3", "operation": "walk", "character_id": "Armature", "operation_id": "pausa",
 "payload": {"start_seconds": 1.0, "footfalls": [
   {"foot": "left",  "at": {"forward": 0.30, "left": 0.05}},
   {"foot": "right", "at": {"forward": 0.60, "left": -0.05}},
   {"foot": "left",  "at": {"forward": 0.85, "left": 0.05}, "land_seconds": 3.2, "swing_seconds": 0.5},
   {"foot": "right", "at": {"forward": 0.85, "left": -0.05}}]}}
```

- **`at`:** onde o tornozelo pousa, em unidades do mundo, a partir de onde o personagem estava em `start_seconds` e
  da frente que tinha então. Parado, cada pé fica perto de `{forward: 0, left: ±meia largura do quadril}`. Também
  aceita `point` (mundo).
- **Cruzar os pés (contrato 1.11):** um pé pode pousar do outro lado, na frente do outro (passada de passarela). O
  balanço contorna o pé de apoio pela frente. São recusados só o quadril que fecharia demais (`hip_too_closed`, mais
  de 30°) e as pernas que se atravessariam (`legs_collide`).
- **`turn_deg`:** para onde o pé aponta, em relação à frente inicial. Para virar, gire os pés aos poucos, no máximo 90°
  entre um pé e o outro.
- **Tempo:** `land_seconds` e `swing_seconds` são opcionais. Sem eles, um passo a cada `1/steps_per_second`. Um pé só
  sai do chão depois que o outro pousou.
- **Recusas** (`INVALID_PARAMETER`, com `details.footfall`, `details.field` e `details.reason`):
  - `step_too_long`, `feet_too_close`, `hip_too_closed`, `swing_hits_foot`, `feet_twisted`, `legs_collide`;
  - `both_feet_in_air`, `lift_before_landing`, `not_in_order`, `swing_too_fast`, `lift_before_start`.

  Corrija aquela pegada e reenvie.
- **Planejar, editar, reenviar:** a resposta de qualquer `walk`, inclusive por `distance` ou `target`, traz
  `walk.plan.footfalls` neste mesmo formato (`at`, `contact`, `turn_deg`, `lift_seconds`, `land_seconds`).

## Chão irregular e ponto do pé (`walk.ground`, `contact`, contrato 1.9)

Por padrão o chão é plano, na altura em que o personagem está em `start_seconds`. Há outras duas formas:

- **`ground: "surface"` e `ground_objects`:** os pés pisam no topo das malhas listadas, como degraus, rampas ou
  terreno. Inclua também o chão. Este modo funciona com `footfalls` e também por intenção (`distance`, `target`).
- **`ground: "given"`:** cada pegada diz a altura do chão onde pousa, sem nenhuma malha. A altura vem de `at.up`
  (relativa ao chão onde aquele pé estava no início) ou da altura de `point`. Exige `footfalls`.

`contact` diz qual ponto do pé fica exatamente sobre `at`/`point`: `ankle` (padrão), `heel` (o fundo do calcanhar),
`ball` (onde o calcanhar gira) ou `toe` (a ponta). Esses pontos são medidos na malha do próprio pé. Para subir uma
escada, ponha `heel` um pouco depois da borda de cada degrau:

```json
{"schema_version": "1.9", "command_id": "w4", "operation": "walk", "character_id": "Armature", "operation_id": "escada",
 "payload": {"start_seconds": 1.0, "steps_per_second": 1.2, "ground": "surface", "ground_objects": ["Floor", "Stairs"],
   "footfalls": [
   {"foot": "left",  "at": {"forward": 0.27, "left": 0.06}, "contact": "heel"},
   {"foot": "right", "at": {"forward": 0.59, "left": -0.06}, "contact": "heel"},
   {"foot": "left",  "at": {"forward": 0.91, "left": 0.06}, "contact": "heel"},
   {"foot": "right", "at": {"forward": 0.93, "left": -0.06}, "contact": "heel"}]}}
```

O que o plugin garante:
- O pé sobe ou desce com o chão.
- Numa rampa, o pé inclina junto, sem que o ponto de contato saia do lugar pedido.
- Sobre uma borda, o pé fica apoiado reto no ponto mais alto.
- O corpo sobe junto com os pés.
- Ao subir um degrau, o pé primeiro sobe e depois avança; ao descer, primeiro avança e depois desce.
- Se a sola fosse raspar no chão no caminho, o balanço sobe só o necessário. A altura usada aparece em
  `footfalls[i].swing_lift`.
- Enquanto o calcanhar gira, os dedos ficam planos no chão.

Cada pegada da resposta traz `ground: {height, slope_deg, edge}`.

**Recusas** (`INVALID_PARAMETER`, com `footfall` e `reason`):
- `no_ground_under_foot`: o pé pousaria onde não há nenhum dos `ground_objects`;
- `foot_off_edge`: menos de dois entre calcanhar, meio e planta ficariam apoiados;
- `slope_too_steep`: inclinação acima de 30°;
- `step_too_high`: mais de meia perna de altura entre os pés;
- `swing_hits_ground`: para passar por cima do obstáculo, o pé teria de subir mais que 0,6 perna.

O motor também recusa combinações sem sentido: `given` sem `footfalls`, `surface` sem `ground_objects`, e `at.up` fora
de `given`.

## Correr (`run`, contrato 1.11; `ramp_steps` 1.12)

Tem as mesmas opções e garantias do `walk` (destino ou `footfalls`, chão, `contact`, cruzar os pés), mais o voo
entre as pegadas.

```json
{"schema_version": "1.11", "command_id": "r1", "operation": "run", "character_id": "Armature", "operation_id": "corre",
 "payload": {"start_seconds": 1.0, "distance": 3.0, "contact_fraction": 0.4, "lean_deg": 8}}
```

- **Controles:**
  - `contact_fraction` (0,4): quanto de cada passo o pé fica no chão. O resto é voo;
  - `steps_per_second` (2,8) e `step_length` (1,4 perna);
  - `compress` (0,06 perna): quanto o quadril afunda no pouso;
  - `lean_deg` (8) e `elbow_bend_deg` (80).
- **Voo:** o corpo voa num arco balístico, com a gravidade escalada pela perna. A resposta traz
  `run.report.max_flight_seconds` e `max_flight_height`.
- **Recusas próprias:**
  - `flight_too_long`: o corpo voaria acima de um quarto de perna. Ponha mais passos por segundo ou mais contato;
  - `stance_too_short`: o pé ficaria menos de 0,06 s no chão.
- **Aceleração (1.12):** `ramp_steps` (2) encurta as primeiras e as últimas passadas e os voos delas. A corrida
  parte parada, acelera, freia e para, e o corpo inclina conforme a velocidade. Com `0`, ela já sai com a passada cheia.
  Não vale com `footfalls`, porque nelas o agente já diz cada passo.

## Pular (`jump`, contrato 1.12)

Os dois pés saem e pousam juntos, a partir de parado.

```json
{"schema_version": "1.12", "command_id": "j1", "operation": "jump", "character_id": "Armature", "operation_id": "pulo",
 "payload": {"start_seconds": 1.0, "distance": 1.0, "direction_deg": 0, "turn_deg": 0, "height": 0.25}}
```

- **Controles:**
  - `distance` (unidades do mundo; 0 é pulo no lugar) e `direction_deg`;
  - `turn_deg`: o giro no ar. Os pés giram junto com o corpo;
  - `height` (0,2 perna): quanto o corpo sobe no topo do voo. O tempo de voo sai da altura;
  - `crouch_depth` (0,15 perna): quanto o quadril afunda para pular e para pousar;
  - `load_seconds` (0,4), `settle_seconds` (0,45), `tuck` (0,1 perna) e `arm_swing_deg` (40).
- **Movimento:** o quadril afunda e empurra, e os braços vão para trás e depois para a frente. O corpo voa num arco
  balístico, com velocidade constante no ar, e os pés sobem com ele. No pouso, o quadril afunda e o corpo volta a
  ficar de pé.
- **Garantias:** as do `walk` (pés plantados, joelho, pernas que não se atravessam).
- **Recusas próprias:**
  - `jump_too_high`: mais de 0,6 perna;
  - `jump_too_long`: mais de 3 pernas;
  - `takeoff_too_flat`: longe demais para a altura pedida (decolagem abaixo de 20°). Aumente `height`; a resposta
    traz `min_height_legs`.

### Pulo com corrida e pulo em superfícies (1.13)

```json
{"schema_version": "1.13", "command_id": "j2", "operation": "jump", "character_id": "Armature", "operation_id": "salto",
 "payload": {"start_seconds": 1.0, "distance": 1.2, "height": 0.25, "run_up_steps": 4}}
```

- **`run_up_steps`:** quantas passadas de corrida vêm antes do pulo. Com corrida, a `distance` conta do pé do
  impulso até o pouso. A corrida acelera até a velocidade necessária. Também valem `steps_per_second` (2,8),
  `contact_fraction` e `ramp_steps`.
- **`ground: "surface"` com `ground_objects`:** pousa em cima de um degrau ou caixa, ou desce para um piso mais
  baixo. `height` conta acima da ponta mais alta.
- **Corrida em curva (1.14):** `run_up_direction_deg` diz para onde a corrida começa indo. Ela faz a curva até
  `direction_deg` antes do impulso, com o corpo virando no máximo `max_turn_per_step_deg` (30) por passada.
- **Pouso num pé (1.14):** `land_on` `left` ou `right`. O outro pé desce ao lado logo depois.
- **Pés do impulso (1.15), `take_off`:**
  - parado, `left` ou `right`: só esse pé empurra, e o outro sai do chão antes;
  - com corrida, `left` ou `right`: esse é o pé da última passada;
  - com corrida, `both`: o pé de trás desce ao lado do último, o corpo freia à metade da velocidade e os dois pés
    empurram juntos;
  - `auto`: os dois pés parado; com corrida, o pé da última passada.
- **Passo de junta (1.16):** com `take_off: "both"` depois de uma corrida, há três controles:
  - `gather_seconds`: quanto tempo depois da última passada o pé de trás desce;
  - `gather_stance_seconds`: quanto tempo os dois pés ficam no chão;
  - `gather_keep`: quanto da velocidade o corpo mantém.

  Recusas: `gather_too_fast`, com `min_gather_seconds`, e `stance_too_short`.
- **Leia:** `jump.report.jump`, com `run_up_speed`, `jump_distance`, `landing_up`, `apex` e `hips_drop_at_top`. Este
  último deve ficar perto de 0, porque no topo o quadril está na altura pedida.
- **Recusas:**
  - `run_up_too_short`: não há passadas suficientes para virar o corpo até a direção do pulo;
  - `jump_too_long`: a corrida teria de passar de 7,2 pernas/s. Peça uma distância menor, um pulo mais alto (voa
    mais tempo) ou mais passadas;
  - `jump_too_high`: o topo passaria de 0,6 perna acima da decolagem, contando o degrau;
  - `drop_too_deep`: mais de uma perna para baixo;
  - `no_ground_under_foot`.

## Pernas que se encostam (1.12)

Quando duas partes das pernas chegam perto, o plugin mede a própria malha. Ele mede quanto uma afunda na outra, de
coxa a pé, e compara com o que já se encosta na pose inicial do personagem. Encostar e roçar passa. Afundar mais que
metade da grossura da parte mais fina é `legs_collide`, com `depth` e `max_depth`. Sem malha nas pernas, valem as
cápsulas dos ossos (`measured_on: "bones"`). O desvio do balanço tem o pico onde o pé passa pelo obstáculo, não
sempre no meio do passo. Desde a 1.13, há uma lombada para cada lugar em que o pé passa perto
(`report.swing_bulge_peaks`). O rolamento do calcanhar para antes de a pele do pé entrar no chão, medido nos pesos
da malha (`report.foot_roll_limit_deg`).

## Quando o plugin recusa: correções prontas (contrato 1.18)

Em `move_arm`, `grasp_object` e `pose_joints` (1.19), uma recusa traz:
- **`details.problems`:** todos os problemas, cada um com `reason`, onde ocorre (chave, segundos, osso) e `fixes`.
  Cada `fix` é uma mudança no payload (`{"set": {"keys[2].palm": "down"}, "why": "..."}`), da mais útil para a
  menos útil;
- **`details.suggested_changes`:** as mudanças que o plugin aplicou e com as quais resolveu de novo. Com
  `verified: true`, elas passam. Aplique e mande de novo;
- **o resto como antes:** os campos do primeiro problema no topo (`reason`, `seconds`...).

Para não ter de reenviar, mande `on_impossible: "adjust"`. O plugin aplica essas mudanças e diz o que mudou
(`report.adjusted` e o aviso `ADJUSTED`). Use quando o tempo ou a pose exata não forem sagrados. Quando forem (um
golpe na batida da música), deixe recusar e escolha entre as correções.

Tipos de correção:
- palma que cabe na torção do antebraço;
- mais tempo de entrada (`in_seconds`) ou entre chaves;
- outra direção do cotovelo quando um quadro vira;
- uma chave intermediária quando duas poses apontam para lados opostos (de reto para baixo a reto para cima);
- pulso dentro do alcance;
- no `grasp_object`, pegar no momento em que a animação do objeto o entrega à mão (`object_handed_off_early`).

Desde a 1.19, um joelho que giraria mais de 30° num quadro numa caminhada (45° na corrida e no pulo) também é
recusado (`knee_too_fast`, com `at` e `max_knee_step_deg`): dê passos mais curtos ou mais lentos.

## Encadear caminhadas (contrato 1.17)

Depois de um `walk`, `run` ou `jump`, o personagem fica onde parou. Um `walk`, `run`, `jump` ou `move_hips` que
começa depois que essa caminhada terminou continua de onde ela o deixou.

- Exemplo: virar no alto da escada, abrir os pés, descer a escada e bater o pé lá embaixo.
- A operação registra `continues_from`.
- Para remover a caminhada anterior, remova antes as que dependem dela, da última para a primeira. Senão, vem
  `has_dependents`.
- Uma operação que começa no meio da caminhada continua sendo `CHANNEL_CONFLICT`.

## Posar o braço (`move_arm`, contrato 1.10)

Diga, em cada chave, onde o pulso vai, para onde o cotovelo aponta e para onde vira a palma. O plugin calcula as
rotações exatas e recusa o que um braço não faz. É preciso ter a mão calibrada (`calibrate_rig`).

```json
{"schema_version": "1.10", "command_id": "a1", "operation": "move_arm", "character_id": "Mimic", "operation_id": "show",
 "payload": {"side": "right", "in_seconds": 0.5, "after": "hold", "keys": [
   {"seconds": 2.0, "hand": {"forward": 0.15, "out": 0.9, "up": 0.25}, "elbow": "down", "palm": "up"}]}}
```

- **`hand`:** onde o pulso vai, a partir do ombro, em comprimentos de braço (o vetor tem no máximo 1), no referencial
  do peito:
  - `forward` é a frente;
  - `out` é para longe do corpo daquele lado (negativo cruza na frente);
  - `up` é para cima.

  Exemplos:
  - braço caído: `{out: 0.2, up: -0.9}`;
  - aberto para o lado: `{out: 1}`;
  - reto para cima: `{up: 1}`;
  - mão na frente do peito: `{forward: 0.45, out: -0.1, up: -0.25}`.

  Também aceita `point` (mundo).
- **`elbow`:** `down`, `out`, `back`, `up`, `forward`, `in` ou `{forward, out, up}`. Vale a parte perpendicular ao
  braço. Com o braço erguido, use `out` ou `back`.
- **`palm`:** `neutral` (polegar para cima), `down`, `up`, `forward`, `back`, `in` ou `out`. Também há
  `wrist_bend_deg` e `wrist_side_deg`. A palma depende do cotovelo: com o braço aberto para o lado, a palma para cima
  pede o cotovelo para baixo, e a palma para baixo pede o cotovelo para trás.
- **Tempo:** cada chave chega em `seconds` e para, a não ser que tenha `pass_through`. Antes da primeira chave o braço
  sai da animação em `in_seconds`; depois da última volta em `out_seconds`, ou fica na última pose com
  `after: "hold"`. O pulso anda em arco.
- **Recusas** (`INVALID_PARAMETER`, com `reason`, `key` ou `between_keys`, e `seconds`):
  - `hand_out_of_reach`, `elbow_overfolded`, `elbow_along_arm`, `shoulder_beyond_range`;
  - `forearm_twisted` (troque `palm` ou `elbow`), `palm_along_forearm`;
  - `arm_into_body` (o braço atravessaria uma parte do corpo);
  - `too_fast` (mais de 30° num quadro: dê mais tempo ao movimento).

## O corpo como sliders (`pose_joints` e `read_joints`, contrato 1.19)

Para o que as operações prontas não cobrem: uma pose do corpo inteiro, braços abaixados sobre uma caminhada, um
andar cauteloso, de lado ou encostado na parede. Cada junta tem alguns sliders em graus, medidos a partir de um
corpo neutro: em pé, reto, braços e pernas pendurados, pés para a frente. O neutro vem do próprio rig, então os
mesmos valores dão a mesma pose em qualquer modelo. Um braço em T lê `upper_arm out 90`.

```json
{"schema_version": "1.19", "command_id": "p1", "operation": "pose_joints", "character_id": "Mimic", "operation_id": "bracos",
 "payload": {"in_seconds": 0.0, "after": "hold", "output": "commit", "keys": [
   {"seconds": 0.0, "joints": {"upper_arm_left": {"out": 8}, "upper_arm_right": {"out": 8},
                               "forearm_left": {"bend": 20}, "forearm_right": {"bend": 20}}}]}}
```

- **Juntas e sliders:**

  | Junta | Sliders |
  |---|---|
  | `pelvis` | `forward`, `side`, `twist`, `shift_forward`, `shift_left`, `shift_up` (deslocamentos em comprimentos de perna, a partir da pose de repouso; os deslocamentos também fazem o corpo andar) |
  | `spine`, `neck`, `head` | `forward`, `side` (+ esquerda), `twist` (+ esquerda), divididos pela cadeia |
  | `clavicle_<lado>` | `up`, `forward` |
  | `upper_arm_<lado>`, `thigh_<lado>`, `hand_<lado>` | `forward`, `out` (+ para longe do corpo), `twist` (+ para fora) |
  | `forearm_<lado>` | `bend` (0 reto, dobra para a frente), `twist` |
  | `shin_<lado>` | `bend` (dobra para trás) |
  | `foot_<lado>` | `up` (+ pontas para cima), `out` (+ pontas para fora) |

  `forward` e `out` juntos inclinam na diagonal. Cada junta gira no referencial que o pai carrega: o `bend` do
  antebraço acompanha o braço.
- **Leia antes de escrever:** `read_joints` (`times` ou `from_seconds`/`to_seconds`/`step_frames`) devolve os valores
  atuais no mesmo formato das chaves, e os ossos, eixos e limites de cada junta.
- **Chaves:** um eixo que a chave não traz segue as outras chaves que o trazem; sem nenhuma, segue a animação de baixo.
  Entre chaves, `interpolation` `smooth` (padrão: passa por todas, sem passar do valor), `ease` (para em cada uma)
  ou `linear`. Antes da primeira, entra em `in_seconds`; depois da última, fica (`after: "hold"`) ou volta em
  `out_seconds` (`"return"`).
- **`mode: "add"`:** soma à animação de baixo, para corrigir algo por cima, por exemplo inclinar o tronco de uma
  caminhada.
- **Contatos:** `contacts: [{foot, from_seconds, to_seconds}]` prende o pé onde ele está quando o contato começa; o
  plugin resolve a perna para mantê-lo lá. Uma perna que nenhuma chave cita e sem contato fica com o pé onde a
  animação de baixo o tem, mesmo que o quadril se mova. Pernas com IK (como as do Mimic) têm o alvo e o polo
  movidos para o IK cair na mesma pose.
- **Garantias, conferidas em cada amostra** (recusa com correções; `on_impossible: "adjust"` aplica):
  - `joint_limit`: um valor além do limite da junta (os limites humanos; o rig pode dar os seus em `limits`);
  - `too_fast`: mais de 30° num quadro;
  - `leg_out_of_reach`: a perna não alcança o pé preso;
  - `foot_below_ground`: um pé abaixo de onde fica em repouso;
  - `knee_reversed`: o joelho dobrando para trás;
  - `body_off_support`: o quadril a mais de 0,3 perna dos pés apoiados (cairia);
  - `limb_into_body`: braço no tronco ou uma perna na outra (cápsulas da pele, confirmado na malha).

### Operações prontas e sliders juntos

- **Braços abaixados numa caminhada:** poste os braços com `pose_joints` (`after: "hold"`) e comece o `walk` dali.
  O balanço sai da pose dos braços (`walk.arms.<lado>.from: "held_pose"`). Se os braços começarem erguidos (um rig
  em T), o `walk` avisa com `ARMS_RAISED` e diz como abaixá-los.
- **Corrigir uma caminhada:** por cima, `pose_joints` com `mode: "add"` no tronco, na cabeça e nos braços. Para mexer
  nas pernas, leia a caminhada com `read_joints` (`from_seconds`, `to_seconds`), remova o `walk` e mande as chaves
  editadas com `contacts` iguais a `walk.contacts`.
- **Um andar que não existe pronto** (cauteloso, de lado, de bebê): chaves de `pelvis` (deslocamentos e alturas) e
  das pernas que se movem, com `contacts` nos pés apoiados. O plugin mantém os pés presos e recusa o que cairia.

## Consertar uma animação qualquer (`repair_animation`, contrato 1.20)

Para a animação que já existe, inclusive chaves que a IA gravou por script: uma chamada conserta o que dá e diz o que
sobrou. Não há recusa nem ida e volta.

```json
{"schema_version": "1.20", "command_id": "r1", "operation": "repair_animation", "character_id": "Mimic",
 "operation_id": "fix", "payload": {"from_seconds": 0, "to_seconds": 4, "output": "commit"}}
```

- **Pés que deslizam** enquanto estão no chão: o plugin acha quando cada pé está apoiado (perto do chão e quase
  parado), prende o pé onde o contato começa, tira-o de dentro do chão e resolve a perna. `contacts` dá os contatos
  à mão.
- **Estalos:** um osso que gira mais de 30° num quadro é suavizado nos quadros vizinhos, o mínimo necessário, sem
  mudar o ritmo. Ossos que o IK do rig move ficam com o rig (`left_to_rig_ik`).
- **É uma camada:** nada é sobrescrito, e `remove_animation` com `<id>:feet` ou `<id>:pops` desfaz.
- **Leia:** `repair.feet_drift_before_leg`, `feet.slip_after_leg`, `pops` e `remaining`.

## Dedos que tocam, como controle (`palm_on`, `close_fingers`, `hold_object`, contrato 1.21)

O `grasp_object` decide tudo sozinho e só sabe pinçar uma borda fina. Para qualquer outro objeto (copo, garrafa,
corrimão, uma forma que ninguém previu), a IA conduz e o plugin cuida do que ela não enxerga:

1. **A palma no objeto:** uma chave do `move_arm` com `palm_on` no lugar de `hand`. A palma encosta no lado para onde
   ela está virada (`palm`, `wrist_bend_deg`), mirando o meio do objeto mais `offset` (em comprimentos de braço).
   Se a mão aberta entraria no objeto (a base do polegar num copo), o plugin recua a mão até nenhuma parte ficar
   dentro, e diz quanto em `report.palm_on`.
2. **Os dedos fecham até tocar:** `close_fingers` no mesmo instante. Cada dedo fecha a partir de aberto até encostar
   na malha, no próprio corpo ou no `max_curl` que a IA permitir. A resposta diz, por dedo, a dobra, a folga, o que o
   parou e para onde a superfície tocada está virada (`surface_faces`). `holds` diz se os contatos seguram.
3. **O objeto vai junto:** `hold_object` de `seconds` até `release_seconds`, quando ele fica onde a mão o deixou.
   Só é aceito se dois contatos empurram de lados opostos (polegar contra dedos, dedos contra a palma). Se a mão o
   soltaria dentro de outro objeto, é recusado.

```json
{"operation": "move_arm", "payload": {"side": "right", "after": "hold", "output": "commit", "keys": [
  {"seconds": 1.2, "palm_on": {"object": "Cup"}, "palm": "down"},
  {"seconds": 2.5, "hand": {"forward": 0.55, "out": -0.05, "up": 0.15}, "palm": "down"},
  {"seconds": 4.2, "palm_on": {"object": "Cup"}, "palm": "down"}]}}
{"operation": "close_fingers", "payload": {"side": "right", "object": "Cup", "seconds": 1.5, "output": "commit"}}
{"operation": "hold_object", "payload": {"side": "right", "object": "Cup", "seconds": 1.6, "release_seconds": 4.3,
  "output": "commit"}}
```

- **Quando não segura**, a resposta explica: por exemplo, polegar na tampa (`surface_faces` para cima) e dedos na
  lateral não seguram. Mude a altura (`offset.up`) ou o lado da palma (`palm`).
- **Ordem:** solte (`release_seconds`) e abra os dedos antes de o braço ir embora. O `move_arm` recusa a mão
  atravessando um objeto da cena no caminho (`hand_into_object`), com os dedos como estão na hora.

### O copo em pé (`held_upright`, contrato 1.24)

O objeto preso gira com a mão. Ao levar um copo à boca, a mão sobe, gira e inclina o copo. Duas leituras e um
controle cuidam disso:

- **`hold_object.report.tilt`** diz quanto o objeto inclina enquanto o braço o leva, como está animado
  (`max_deg`, `at`). Acima de 10°, vem o aviso `HELD_TILTS`.
- **`move_arm.report.held`** diz a inclinação em cada chave (`tilt_deg`) e a maior ao longo do caminho.
- **`held_upright: true` numa chave** gira a mão em volta do punho para o objeto ficar como estava quando foi pego.
  Entre duas chaves assim, o copo continua em pé. Vale para o objeto do `hold_object` e também para o objeto de uma
  chave `palm_on` anterior no mesmo `move_arm`. Assim dá para planejar o braço inteiro antes do `hold_object`.
- **Se o punho não alcança** (giro do antebraço acima de 100°, punho fora da faixa), a chave é recusada com
  `held_not_upright`. As correções já foram testadas: outra posição da mão (mais baixa, mais à frente), outra palma ou
  outro cotovelo. Com `on_impossible: "adjust"`, a primeira correção é aplicada.
- **Já fez o `hold_object` e o copo inclinou?** Remova o `move_arm` (`remove_animation`) e mande de novo com
  `held_upright`. O `hold_object` continua valendo.

```json
{"seconds": 2.9, "hand": {"forward": 0.55, "out": -0.2, "up": 0.1}, "palm": "in", "elbow": "out", "held_upright": true}
```

No Mimic, levando o copo à boca, a inclinação cai de 26° para 0,3°.

**Os dedos também param nos outros objetos.** Perto da base do copo, a ponta de um dedo encontra a mesa antes do
copo. O `close_fingers` para o dedo ali (`stopped_by: "Table"`) em vez de deixá-lo entrar no tampo.
`report.other_objects_checked` lista os objetos conferidos.

**O polegar oposto aos dedos (contrato 1.25).** Quem segura um copo põe o polegar do lado oposto aos dedos. O
`close_fingers` procura a oposição do polegar que chega lá. `report.thumb_opposes_fingers` diz se chegou, e
`thumb_vs_fingers_dot`, o quanto as superfícies se opõem (−1: frente a frente). Se o polegar toca, mas noutro lugar
(em cima da borda), vem o aviso `THUMB_NOT_OPPOSED`. Daquela posição da mão, nenhuma oposição alcança o lado oposto:
mude a mão de lugar e feche de novo. Acontece quando a mão é grande para o objeto.

## Mão com mão: bater palmas (`move_arm` com `palm_on` `{hand}`, contrato 1.23)

Uma chave do `move_arm` com `palm_on: {hand: "right"}` põe a palma contra a palma da outra mão, como ela está animada
naquela hora. Primeiro pose a outra mão, depois a que bate:

```json
{"operation": "move_arm", "payload": {"side": "right", "in_seconds": 1.0, "output": "commit", "keys": [
  {"seconds": 1.2, "hand": {"forward": 0.6, "out": -0.2, "up": -0.05}, "palm": "in", "elbow": "down"},
  {"seconds": 3.4, "hand": {"forward": 0.6, "out": -0.2, "up": -0.05}, "palm": "in", "elbow": "down"}]}}
{"operation": "move_arm", "payload": {"side": "left", "in_seconds": 1.0, "output": "commit", "keys": [
  {"seconds": 1.5, "hand": {"forward": 0.55, "out": 0.15, "up": -0.05}, "palm": "in", "elbow": "down"},
  {"seconds": 1.85, "palm_on": {"hand": "right"}, "palm": "in", "elbow": "down"},
  {"seconds": 2.2, "hand": {"forward": 0.55, "out": 0.15, "up": -0.05}, "palm": "in", "elbow": "down"},
  {"seconds": 2.55, "palm_on": {"hand": "right"}, "palm": "in", "elbow": "down"}]}}
```

- **O encontro é exato:** a palma vai até a pele da outra mão. Se uma parte entraria (palmas inclinadas: uma quina
  entra primeiro), a mão recua o mínimo para nada ficar dentro. `report.palm_on` traz `palm_gap`, `backed_off` e
  `palms_angle_deg`, o ângulo entre as palmas (0: chapadas uma na outra). Para fechar o ângulo, use `wrist_side_deg`
  ou `wrist_bend_deg`.
- **Uma mão nunca atravessa a outra** no caminho (`hand_into_hand`), em qualquer `move_arm`. A recusa diz entre quais
  chaves e o que fazer.
- **Ver sem render:** `read_joints` com `contacts` traz a folga entre as mãos (`{part: "hand_left", body_part:
  "hand_right", gap}`) quando estão a menos de 0,15 perna.
- No Mimic, as 3 palmas acima saem com as mãos encostando (folga de 0,0003 perna) e nada dentro.

## Sentar num objeto da cena (`pose_joints` com `contacts` `{seat}`, contrato 1.22)

A IA dá a pose: quanto o quadril vai para trás, a inclinação do tronco, as coxas, os braços. O plugin acha a altura
exata do quadril na pele, para ela encostar no assento sem folga e sem afundar. A IA não precisa saber a altura do
assento nem a espessura do quadril:

```json
{"operation": "pose_joints", "payload": {"after": "hold", "output": "commit", "in_seconds": 0.8, "keys": [
  {"seconds": 0.8, "joints": {"pelvis": {"shift_forward": 0, "shift_up": 0}}},
  {"seconds": 1.8, "joints": {"pelvis": {"shift_forward": -0.27, "shift_up": -0.18, "forward": 25},
                              "spine": {"forward": 20}, "thigh_left": {"forward": 50}, "thigh_right": {"forward": 50}}},
  {"seconds": 2.5, "joints": {"pelvis": {"shift_forward": -0.45, "shift_up": -0.3, "forward": 0}, "spine": {"forward": 0},
                              "thigh_left": {"forward": 85}, "thigh_right": {"forward": 85}}}],
  "contacts": [{"foot": "left", "from_seconds": 0, "to_seconds": 4.2}, {"foot": "right", "from_seconds": 0, "to_seconds": 4.2},
               {"seat": "Chair", "from_seconds": 2.5, "to_seconds": 4.2, "settle_seconds": 0.4}]}}
```

- **O assento é sólido o tempo todo:** antes de sentar (o quadril para nele se a chave descer demais) e depois, com a
  pose segurada. Durante `settle_seconds` antes de `from_seconds`, o quadril desce até ele aos poucos.
- **Enquanto está sentado,** o assento carrega o corpo: a checagem de apoio nos pés não vale ali, nem nos
  `settle_seconds` em que ele pousa.
- **Recusas:** `not_over_seat` (o quadril não está em cima do assento; a correção diz quanto mover), e
  `body_into_object` para qualquer parte da pele que entre num objeto da cena (as mãos no assento, as costas no
  encosto). Objetos presos ao personagem (um chapéu no osso da cabeça) e objetos na mão dele não contam.
- **O relatório** (`report.seats.<objeto>`) dá `worst_gap_leg`, a folga da pele que encosta, e `resting_on`, que
  parte é essa (a mais frequente primeiro). `resting_on: ["thigh_left"]` sem `pelvis` quer dizer que a coxa apoia e
  o quadril fica no ar: confira com `read_joints` `contacts`.
- **Para levantar,** termine o contato (`to_seconds`) e dê as chaves de levantar depois.

### Conferir a pose sem render (`read_joints` com `points`, `contacts`, `objects`)

Dados brutos, sem interpretação, no referencial do personagem (frente, esquerda, cima, a partir da origem da
armature) e em comprimentos de perna:

- **`points`:** a posição de cada junta, mais `head_end`, `hand_<lado>_end` e `toes_<lado>`. Ligando os pontos sai um
  boneco palito da pose.
- **`contacts`:** cada parte do corpo a menos de 0,15 perna de um objeto, com a folga do ponto de pele mais próximo
  (negativa: dentro) e onde fica esse ponto.
- **`objects`:** a caixa (`min`, `max`) de cada objeto da cena a até uma perna do corpo.
- **Entre as mãos (1.23):** em `contacts`, `{part: "hand_left", body_part: "hand_right", gap, at}` quando estão a
  menos de 0,15 perna.

Exemplo real (Mimic sentado numa cadeira alta para as pernas dele): a coxa encosta (`gap` 0,0025) em frente −0,175,
que é a borda da frente da caixa da cadeira; o quadril está 0,146 acima do assento; o joelho (0,586) fica abaixo do
assento (0,605). Ou seja: a coxa apoia na borda e o quadril fica no ar. A saída é uma escolha de pose: sentar na ponta,
adiantar os pés, aceitar os pés soltos.

## Via MCP, no Blender aberto (recomendado)

1. No Blender: barra lateral → MotionBridge → **Agent Bridge** → **Start Agent Bridge**.
2. **Ferramentas enxutas (padrão desde a 1.20):** seis ferramentas, `scene`, `guide`, `do`, `batch`, `read_joints`
   e `capture_frame`. O formato de cada operação vem do `guide`, só quando a IA vai usá-la. Para uma ferramenta por
   operação (como antes), defina `MOTIONBRIDGE_TOOLS=full` no ambiente do servidor.
3. Registre o servidor uma vez: `claude mcp add motionbridge -- python "E:/Motion Bridge/mcp_server/motionbridge_mcp.py"`.
3. O agente usa as ferramentas `motionbridge_*`, com o mesmo fluxo acima. Para conferir uma pose de um plano, use
   `motionbridge_capture_frame` com `plan_id` e `seconds`: devolve a imagem da mão naquele instante e restaura a
   pose, sem precisar de `preview_animation` nem de `cancel_preview`. Depois do commit, use `seconds` sem `plan_id`.
4. As respostas de plano e de commit vêm resumidas; `verbose: true` traz tudo. Antes de animar, leia
   `profile_review` em `list_characters` para saber quais controles têm confiança baixa naquele rig.

## Dentro do Blender

```python
import importlib, bpy
name = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
mb = importlib.import_module(name + ".api")

resp = mb.execute({
    "schema_version": "1.1", "command_id": "g1", "operation": "animate_gesture",
    "character_id": "RigA", "operation_id": "fist_right_1",
    "payload": {"gesture": "fist", "side": "right", "start_seconds": 1.2, "duration_seconds": 0.65,
                "strength": 0.85, "output": "commit"}
})
assert resp["status"] == "ok", resp["error"]
```

`mb.execute_batch([...])` roda vários comandos em ordem e substitui a string literal `"${plan_id}"` pelo último
`plan_id` devolvido.

## Headless (sem UI)

```bash
blender --background cena.blend --python scripts/mb_cli.py -- \
  --commands examples/agent_session.jsonl --out respostas.json --save-as cena_animada.blend
```

`examples/agent_session.jsonl` percorre o fluxo inteiro (11 comandos); a saída real está em
`examples/expected_responses/agent_session_rig_a.responses.json`. Código de saída 0 quando tudo deu certo, 3 se
algum comando falhou.

## Segurança

Comandos são dados validados por schema; nada é avaliado como código. Arquivos de comando são limitados a 1 MiB.
A ponte para agentes vem desligada. Quando ligada pela pessoa (painel *Agent Bridge*), escuta só em `127.0.0.1`, com
token por sessão. Veja [mcp_server/README.md](../mcp_server/README.md).
