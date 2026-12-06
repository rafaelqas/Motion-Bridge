# API JSON v1 (contrato 1.1)

Fonte de verdade: [`schemas/command_v1.schema.json`](../schemas/command_v1.schema.json) e
[`schemas/response_v1.schema.json`](../schemas/response_v1.schema.json). Tempo em **segundos**, ângulos em
**radianos**, intensidades em **[0,1]**, `left/right` sempre do ponto de vista do personagem.

O contrato atual é o **1.1** (MotionBridge 0.2.0). Todo comando 1.0 continua válido e com o mesmo significado. O 1.1
acrescenta abertura dos dedos (spread), oposição do polegar, relax, gestos novos e as políticas `blend` e
`schedule_after`.

## Envelope

```json
{
  "schema_version": "1.1",
  "command_id": "c-0001",
  "operation": "animate_gesture",
  "character_id": "RigA",
  "operation_id": "hand_001",
  "dry_run": false,
  "payload": {}
}
```

- `schema_version`: major diferente de 1 → `UNSUPPORTED_VERSION`; minor maior que 1 → aviso `SCHEMA_MINOR_NEWER`.
- `command_id` identifica a requisição; `operation_id` identifica o resultado editável e idempotente.
- Campos desconhecidos são rejeitados. O comando tem limite de 256 KiB e profundidade 24, e não aceita NaN, Infinity
  nem chaves duplicadas.

## Resposta

```json
{
  "schema_version": "1.1", "command_id": "c-0001", "operation": "animate_gesture", "operation_id": "hand_001",
  "status": "ok", "engine_version": "0.2.0", "dry_run": false,
  "data": {}, "warnings": [{"code": "PREVIEW_NOT_SAVED", "message": "..."}], "artifacts": [{"type": "action", "name": "MB_RigA", "owned": true}]
}
```

Em erro, `data` dá lugar a `error: {code, message, details, retryable}`. `details.issues` traz `path`/`message`/
`keyword` para problemas de schema; `details.action` sugere o próximo passo.

## Controles semânticos da mão

| Controle | Onde | Faixa | Significado |
|---|---|---|---|
| `curl` | por dedo (`fingers.<dedo>.curl`) | 0..1 | 0 = estendido calibrado, 1 = flexão máxima segura do perfil |
| `spread` | por dedo (`fingers.<dedo>.spread`) | -1..1 | lateral, na base do dedo: + afasta do dedo médio (o próprio médio vai para o lado do indicador; o polegar se afasta do indicador) |
| `thumb_opposition` | por mão | 0..1 | gira o polegar para a frente da palma, em direção aos outros dedos |
| `relax` | por mão | 0..1 | aproxima a mão da pose relaxada do perfil (cascata de curls, leve abertura, polegar recolhido) |

`spread` e `thumb_opposition` diferentes de 0 exigem um perfil 1.1. Um perfil 1.0 responde `RIG_NOT_CALIBRATED` com
`details.control` e a ação `calibrate_rig` `mode: "extend_saved"`. Valores 0 funcionam com qualquer perfil.

## Operações

| Operação | Payload (principais campos) | `data` |
|---|---|---|
| `get_capabilities` | — | versões, operações, `controls`, gestos (com `kind` e `since_schema`), políticas, limites, unidades |
| `list_characters` | `selected_only` | armatures com `profile_status` (`none`/`draft`/`calibrated`/`stale`), `hand_controls` e `owned_clips` (operações) |
| `inspect_rig` | `include_bones`, `include_matrices`, `include_proposal` | ossos (hierarquia, matrizes de repouso, `custom_shape`, `driven`, `visible`), fingerprint, detecção de dedos, estado do perfil |
| `propose_rig_profile` | `sides` | perfil proposto (não salvo), diagnóstico, itens de baixa confiança |
| `calibrate_rig` | `mode` (`full`/`extend_saved`), `mapping_overrides`, `hand_bone_overrides`, `joint_overrides` (flex e também `spread_axis_local`, `spread_sign`, `spread_limits_rad`, `opposition_rotation_local`), `confirm_low_confidence`, `use_current_pose_as_neutral`, `embed_in_blend`, `save_to_user_dir` | perfil confirmado e salvo (`dry_run` só gera rascunho de sessão) |
| `set_semantic_pose` | `side`, ao menos um de `fingers: {index: {curl, spread}}`, `thumb_opposition`, `relax`; `output` (`preview`/`plan`/`commit`), timing, `blend_weight` | prévia estática ou clip de pose |
| `animate_gesture` | `gesture`, `side`, `start_seconds`, `duration_seconds`, `strength`, `easing`, `bezier`, `finger` (point), `stagger_seconds`, parâmetros de sequência (abaixo), `output`, `on_conflict`, `blend_weight`, `on_modified`, `keying`, `placement` | plano e, conforme `output`, prévia ou commit |
| `plan_animation` | `clips: [{type: gesture|pose, operation_id, ...}]` (até 64 especificações, até 256 clips depois de expandir sequências), `on_conflict` (para sobreposições dentro do plano) | `plan_id`, clips com frames, conflitos (`committed`, `foreign`), custo |
| `preview_animation` | `plan_id` (ou `operation_id` no envelope), `mode` (`static`/`live`), `time_seconds` | `preview_id`, frames-chave, pose aplicada |
| `cancel_preview` | `preview_id` ou `all: true` | prévias restauradas |
| `commit_animation` | `plan_id`, `on_conflict`, `on_modified`, `keying`, `placement` | operações gravadas/inalteradas/substituídas, `rescheduled`, `blended`, nº de F-curves e chaves |
| `inspect_animation` | — (`operation_id` opcional no envelope) | clip(s) da operação, `operation_hash`, frames, `modified` |
| `remove_animation` | `confirm: true`, `on_modified` (`operation_id` obrigatório) | removido (todos os clips da operação), restantes |
| `validate_animation` | `plan_id` ou `committed: true`, `max_step_deg`, `tolerance_deg` | `passed`, `violations` (limites de flexão e de spread, continuidade, tempo), métricas, fidelidade |
| `walk` (1.7; `footfalls` 1.8; `ground`/`contact` 1.9; cruzar 1.11) | `start_seconds` e `footfalls` (lista de `{foot, at: {forward, left, up} ou point, contact (`ankle`/`heel`/`ball`/`toe`), turn_deg, land_seconds, swing_seconds}`, na ordem do pouso), `ground` (`flat`/`given`/`surface`) com `ground_objects`, ou um destino: `distance` + `direction_deg`, `target` (`object`, `bone`, `point`) + `stop_distance`, ou `turn_deg`; `face` (`travel`/`keep`), `step_length` (0,65; era 0,8 até a 1.18), `steps_per_second` (1,8) ou `duration_seconds`, `lift` (0,12), `sway` (0,025), `crouch` (0,02), `lean_deg` (4; 1.19), `foot_roll_deg` (25), `arm_swing_deg` (14), `max_turn_per_step_deg` (45), `lead`, `sample_step_frames`, `bones` (`pelvis`, `root`, `legs`), `output`, `on_conflict`, `on_modified` | plano com `reaches` (camada `kind: "walk"`, lado `body`, com `hold_bones`); `walk.plan` (padrão, passos, `footfalls` no formato de entrada, `end_seconds`); pegadas impossíveis: `INVALID_PARAMETER` com `reason` e `footfall` (inclusive `no_ground_under_foot`, `foot_off_edge`, `slope_too_steep`, `step_too_high`, `swing_hits_ground`); cada pegada traz `ground` e `swing_lift`, `walk.arms` (com `from`: `held_pose` quando o braço sai de uma pose segurada, 1.19), `walk.contacts` (quando cada pé está no chão, no formato do `pose_joints`, 1.19), `walk.report` com `max_foot_error`, `max_hips_drop`, `legs_mode`, `travel_bone`, `max_knee_step_deg` (1.19); `knee_too_fast` recusa um joelho acima de 30° por quadro (45° em `run` e `jump`); aviso `ARMS_RAISED` |
| (1.18, `move_arm` e `grasp_object`) | `on_impossible` (`refuse`/`adjust`) | recusa com `details.problems` (cada um com `fixes`) e `details.suggested_changes` (`verified`); com `adjust`, `report.adjusted` |
| `move_arm` (1.10) | `side`, `keys` (lista de `{seconds, hand: {forward, out, up} ou point, elbow (`down`/`out`/`back`/`up`/`forward`/`in` ou vetor), palm (`neutral`/`down`/`up`/`forward`/`back`/`in`/`out`), wrist_bend_deg, wrist_side_deg, pass_through, held_upright (1.24)}`; no lugar de `hand`/`point`, `palm_on: {object, gap, offset}` (1.21) ou `palm_on: {hand: o outro lado, gap, offset}` (1.23)), `in_seconds` (0,3), `out_seconds` (0,4), `after` (`return`/`hold`), `sample_step_frames`, `output`, `on_conflict`, `on_modified` | plano com `reaches` (camada do braço); `move_arm.report` com `max_wrist_error`, `max_elbow_error_deg`, `forearm_twist_deg`, `max_step_deg_per_frame`; poses impossíveis: `INVALID_PARAMETER` com `reason` (`hand_out_of_reach`, `elbow_overfolded`, `elbow_along_arm`, `shoulder_beyond_range`, `forearm_twisted`, `palm_along_forearm`, `arm_into_body`, `hand_into_object` (1.21), `hand_into_hand` (1.23), `held_not_upright` (1.24), `too_fast`); com `palm_on`, `report.palm_on` (`backed_off`, `palm_gap`; contra a outra mão, `hand` e `palms_angle_deg`, 1.23); `report.held` (1.24): por objeto carregado, `keys` (`tilt_deg`, `upright`, `wrist`) e `max_tilt_deg` |
| `run` (1.11) | as do `walk`, com padrões de corrida (`steps_per_second` 2,8, `step_length` 1,4, `lift` 0,3, `arm_swing_deg` 30), mais `contact_fraction` (0,4), `compress` (0,06), `lean_deg` (8), `elbow_bend_deg` (80), `ramp_steps` (2; 1.12) | como o `walk`, em `run`; `run.report.gait`, `max_flight_seconds`, `max_flight_height`; recusas do `walk` e `flight_too_long`, `stance_too_short` |
| `jump` (1.12; `run_up_steps`, `ground` 1.13; `run_up_direction_deg`, `land_on` 1.14) | `start_seconds`; `run_up_steps` (0), `run_up_direction_deg`, `max_turn_per_step_deg` (30), `land_on` (`both`/`left`/`right`), `take_off` (`auto`/`both`/`left`/`right`; 1.15), `gather_seconds`, `gather_stance_seconds`, `gather_keep` (0,5; 1.16), `steps_per_second` (2,8), `contact_fraction`, `ramp_steps`, `ground` (`flat`/`surface`), `ground_objects`, `distance` (0), `direction_deg`, `turn_deg`, `height` (0,2 perna), `crouch_depth` (0,15), `load_seconds` (0,4), `settle_seconds` (0,45), `tuck` (0,1), `arm_swing_deg` (40), `foot_roll_deg`, `sample_step_frames`, `bones`, `output`, `on_conflict`, `on_modified` | como o `walk`, em `jump`; `jump.report.gait`, `max_flight_seconds`, `max_flight_height`; `jump.report.jump` (`run_up_speed`, `jump_distance`, `landing_up`, `apex`); recusas `jump_too_high`, `jump_too_long`, `run_up_too_short`, `gather_too_fast`, `stance_too_short`, `takeoff_too_flat`, `drop_too_deep`, `no_ground_under_foot`, `feet_too_close`, `legs_collide` |
| `pose_joints` (1.19) | `keys` (lista de `{seconds, joints: {junta: {eixo: valor}}}`; juntas `pelvis`, `spine`, `neck`, `head`, `clavicle_<lado>`, `upper_arm_<lado>`, `forearm_<lado>`, `hand_<lado>`, `thigh_<lado>`, `shin_<lado>`, `foot_<lado>`; graus a partir do corpo neutro, deslocamentos do `pelvis` em pernas), `mode` (`absolute`/`add`), `interpolation` (`smooth`/`ease`/`linear`), `in_seconds` (0,3), `out_seconds` (0,3), `after` (`hold`/`return`), `contacts` (`{foot, from_seconds, to_seconds}`; 1.22: `{seat, from_seconds, to_seconds, settle_seconds}`), `limits`, `check_body`, `sample_step_frames`, `output`, `on_conflict`, `on_modified`, `on_impossible` | plano com `reaches` (camada `kind: "pose"`, lado `pose:<operation_id>`); `pose_joints.report` com `max_error_deg`, `legs_mode`, `max_contact_slip_leg`, `lowest_foot_above_ground_leg`, `worst_support_offset_leg`, `kept_feet`, `body_check`, `seats` (`worst_gap_leg`: a folga da pele que encosta; `resting_on`: as partes que encostam, a mais frequente primeiro; `hips_moved_leg`; 1.22), `objects_checked`; recusas com `fixes`: `joint_limit`, `too_fast`, `leg_out_of_reach`, `foot_below_ground`, `knee_reversed`, `body_off_support`, `limb_into_body`, `not_over_seat`, `seat_not_reached`, `body_into_object` (1.22) |
| `repair_animation` (1.20) | `to_seconds`; `from_seconds` (0), `fix` (`feet`, `pops`; os dois por padrão), `contacts` (opcional; achados na animação quando ausentes), `output`, `on_conflict`, `on_modified` | `repair` com `contacts` (achados, com `drift_leg`), `feet_drift_before_leg`, `feet.slip_after_leg`, `pops` (`pops_found`, `smoothed`, `left_to_rig_ik`), `remaining`, `operation_ids` (`<id>:feet`, `<id>:pops`); camada sobre a animação, desfeita com `remove_animation` |
| `close_fingers` (1.21) | `side`, `object`, `seconds`; `close_seconds` (0,25), `fingers` (`{dedo: {max_curl, spread}}`; todos os mapeados por padrão), `thumb_opposition` (opcional: o plugin escolhe a que opõe melhor), `output`, `on_conflict`, `on_modified` | clipe de pose dos dedos; `close_fingers.curls`, `thumb_opposition`, `report` com, por dedo, `curl`, `gap`, `touching`, `stopped_by` (`object`/`body`/`max_curl`, ou o nome de outro objeto perto da mão, 1.24), `surface_faces`; `palm`, `touching`, `holds`, `opposed_pairs`, `why_not`, `palm_to_object`, `other_objects_checked` (1.24); recusas `nothing_to_touch`, `palm_inside_object`, `finger_inside_object`; aviso `NOT_A_HOLD`; `report.thumb_opposes_fingers` e `thumb_vs_fingers_dot` (1.25), aviso `THUMB_NOT_OPPOSED` |
| `hold_object` (1.21) | `side`, `object`, `seconds`; `release_seconds` (opcional), `output`, `on_conflict`, `on_modified` | registro sem ossos, só a fixação (`attach` com `release_seconds`); `hold_object.report` (`touching`, `opposed_pairs`, `parts`, `tilt` 1.24); recusas `not_held` (com `why_not` e cada parte), `released_inside`, `release_before_hold`; avisos `LET_GO_EARLY`, `RELEASED_IN_AIR`, `HELD_TILTS` (1.24) |
| `read_joints` (1.19) | `times`, ou `from_seconds`, `to_seconds` e `step_frames` (4); `joints` (opcional); `points`, `contacts`, `objects` (1.22, falso por padrão) | `read_joints.keys` no formato das chaves do `pose_joints`, com `points` (posição de cada junta, mais `head_end`, `hand_<lado>_end`, `toes_<lado>`), `contacts` (`part`, `object`, `gap` negativo = dentro, `at`; entre as duas mãos, `body_part` no lugar de `object`, 1.23) e `objects` (`min`, `max`) quando pedidos, no referencial do personagem (frente, esquerda, cima) em pernas, descrito em `read_joints.frame`; `joints` com `bones`, `axes` e `limits`; `leg_length`, `legs_mode` |
| `move_torso` (1.6) | `start_seconds`, `duration_seconds`; `bend_deg`, `side_deg`, `twist_deg`, `limit_per_bone_deg` (25), `ease_in_seconds`/`ease_out_seconds` (0,4), `sample_step_frames`, `bones.spine`, `output`, `on_conflict`, `on_modified` | plano com `reaches` (camada `kind: "torso"`); `torso.report` com `spine`, `applied_deg`, `clamped`, `max_error_deg` |
| `body_gesture` (1.6) | `gesture` (`nod`, `shake`, `tilt`, `shrug`, `wave`), `start_seconds`, `duration_seconds`; `side`, `amplitude_deg`, `cycles`, `ease_seconds` (0,25), `hand_pose` (`wave`), `sample_step_frames`, `output`, `on_conflict`, `on_modified` | plano com `reaches` (camada `kind: "gesture"`, lado `head`, `shoulders` ou o braço) e, no `wave`, os clipes `open`/`release`; `gesture.report` com `max_error_deg` ou `max_hand_error_deg` |
| `move_hips` (1.5) | `offset` (`down`, `forward`, `side`: frações da perna), `start_seconds`, `duration_seconds`; `ease_in_seconds`/`ease_out_seconds` (0,4), `plant_feet` (true), `sample_step_frames` (1), `bones` (`pelvis`, `legs`), `output`, `on_conflict`, `on_modified` | plano com `reaches` (camada `kind: "hips"`, com `locations` do quadril); `hips.report` com `pelvis`, `legs`, `legs_mode`, `max_foot_drift`, `max_pelvis_error`, `stretched_keys`, `offset_world` |
| `point_at` (1.4) | `side`, `target` (`object`, `object`+`bone`, `point` ou `camera`), `start_seconds`, `duration_seconds`; `ease_in_seconds`/`ease_out_seconds` (0,4), `finger` (`index`), `hand_pose` (`point`/`keep`), `sample_step_frames` (1), `output`, `on_conflict`, `on_modified` | plano com os clipes de dedo (`aim` e `release`, que volta ao estado anterior) e `reaches` (camada `kind: "point"`); `point.report.max_aim_error_deg`, `unreachable_keys` |
| `touch` (1.4) | `side`, `target` (`object`, `object`+`bone` ou `point`), `touch_seconds`; `approach_seconds` (0,6), `hold_seconds` (0,4), `return_seconds` (0,6), `finger`, `hand_pose`, `sample_step_frames`, `output`, `on_conflict`, `on_modified` | idem, com `kind: "touch"`; `touch.report` com `touching`, `contact_distance`, `penetration` (pele do dedo contra a superfície), `calibration`, `unreachable_keys` |
| `look_at` (1.3) | `target` (`object`, `object`+`bone`, `point` ou `camera`), `start_seconds`, `duration_seconds`; `ease_in_seconds`/`ease_out_seconds` (0,3), `use_eyes` (true), `head_share` (0,6), `limits_deg` (`neck` 30, `head` 45, `eyes` 30), `sample_step_frames` (1), `forward`, `bones`, `output`, `on_conflict`, `on_modified` | plano com `reaches` (camada `kind: "look"`, `side: "head"`); `look.report` com `head`/`neck`/`eyes`, `forward_source`, `max_aim_error_deg` e `clamped_keys` (medidos na pose avaliada), `target_follows_head_ranges` e `max_turn_deg` |
| `grasp_object` (1.2) | `object`, `side`, `grasp_seconds`; `reach_seconds` (0,8), `close_seconds` (0,25), `hold_seconds` (0,5), `return_seconds` (0,8; 0 = fica na pose da pegada), `grip` (`pinch`), `attach` (true), `output`, `on_conflict`, `on_modified`, `keying`, `placement` | plano com os clips dos dedos (pré-forma + contato) e `reaches` (braço); `grasp.report` com `contacts` por dedo (distância na malha deformada), `all_touching`, `sides`/`opposite_sides`, `placement`, candidatos e tempo; `grasp.arm_mode` (`keys` ou `layer` sobre a animação do braço, com `layered_over`) e `grasp.attach` (`mode` `parent` ou `overlay`, `reference_seconds`, `release_seconds`) |
| `import_visemes` (M3), `animate_target` (M5) | — | ainda indisponíveis: `INVALID_PARAMETER` com `reason: operation_not_available` |

## Gestos

`alvo = strength × pose_completa`. Todo gesto de pose define a mão inteira (curl e spread dos cinco dedos, oposição e
relax), então nunca herda uma abertura ou oposição deixada pelo clip anterior.

| Gesto | Desde | Pose completa |
|---|---|---|
| `open_hand` | 1.0 | tudo 0 (`strength` não tem efeito) |
| `fist` | 1.0 | dedos longos 1,0; polegar 0,75 |
| `point` | 1.0 | dedo escolhido (`finger`, padrão indicador) 0; outros longos 1,0; polegar 0,6 |
| `thumbs_up` | 1.0 | polegar 0; longos 1,0 |
| `relaxed` | 1.1 | `relax` 1 (a forma vem da tabela `relax` do perfil) |
| `spread` | 1.1 | dedos estendidos; spread +1 no polegar, indicador, anelar e mínimo; médio reto |
| `pinch` | 1.1 | polegar e indicador com os valores do **ajuste de contato** do perfil (pontas se tocam); outros dedos levemente curvados |
| `ok` | 1.1 | contato polegar-indicador como no `pinch`; médio, anelar e mínimo estendidos e abertos |
| `peace` | 1.1 | indicador e médio estendidos em V (spread +1 / -1); anelar e mínimo fechados; oposição 0,5 |
| `grip` | 1.1 | longos 0,7; polegar 0,45; oposição 0,8 |
| `count` | 1.1 | sequência: `sequence` (números 0..5, até 20), `count_style` (`index_first`/`thumb_first`), `hold_fraction` (0..0,9, padrão 0,4); `duration_seconds` é dividido igualmente entre os números |
| `wave_fingers` | 1.1 | sequência: `cycles` (1..20, padrão 2), `amplitude` (padrão 0,7), `direction` (`pinky_to_index`/`index_to_pinky`), `include_thumb`, `base_curl`; cada dedo começa um quarto de período depois do vizinho; só os curls se movem |

Um clip leva cada canal do valor que ele tem no início até o alvo, dentro de `[start, start+duration]`. Com
`stagger_seconds`, cada dedo começa um pouco depois (ordem polegar→mínimo) e todos terminam juntos. Os gestos de
sequência geram vários clips com o **mesmo** `operation_id`: são uma operação só para idempotência, inspeção e remoção.

## Políticas

- `on_conflict` (sobreposição com clips do MotionBridge nos mesmos canais e no mesmo intervalo):
  - `error` (padrão) → `CHANNEL_CONFLICT`;
  - `replace_owned` → remove as operações próprias sobrepostas (também vale para o mesmo `operation_id` com hash diferente);
  - `blend` → o clip novo é uma camada por cima: `valor = abaixo + blend_weight × progresso × (alvo − abaixo)`;
    o resultado é contínuo e, terminada a transição, assenta na mistura ponderada;
  - `schedule_after` → a operação nova (todas as batidas juntas) passa a começar quando as sobrepostas terminam;
    a resposta lista `rescheduled` e o clip guarda `scheduled_from_seconds`. Reenviar o mesmo comando dá `unchanged`.
- `on_modified`: `error` (padrão; edição manual em canal próprio → `ARTIFACT_MODIFIED`) | `overwrite`.
- `keying`: `sparse` (chaves nas fronteiras com interpolação equivalente ao easing; segmentos que desviariam mais de
  2° recebem chaves por frame) | `bake` (uma chave exata por frame).
- `placement`: `auto` | `active_action` | `nla`.
- Mesmo `operation_id` com o mesmo hash → nada é reescrito. Hash diferente → `OPERATION_EXISTS_WITH_DIFFERENT_HASH`.
- Animação que não pertence ao MotionBridge nos mesmos canais → `CHANNEL_CONFLICT`, sem exceção de política.

## Códigos de erro

`INVALID_SCHEMA`, `UNSUPPORTED_VERSION`, `INVALID_PARAMETER`, `CHARACTER_NOT_FOUND`, `RIG_NOT_CALIBRATED`,
`AMBIGUOUS_BONE_MAP`, `UNSUPPORTED_RIG`, `CHANNEL_CONFLICT`, `PREVIEW_NOT_FOUND`, `ARTIFACT_MODIFIED`,
`OPERATION_EXISTS_WITH_DIFFERENT_HASH`, `FILE_ACCESS_DENIED`, `AUDIO_BACKEND_UNAVAILABLE`, `UNREACHABLE_TARGET`,
`SOLVER_FAILED`, `BLENDER_CONTEXT_UNAVAILABLE`, `TIMEOUT`, `INTERNAL_ERROR`.

`INVALID_SCHEMA` = estrutura (campo desconhecido, tipo, obrigatório); `INVALID_PARAMETER` = valor (faixa, enum, padrão).

## Avisos frequentes

`PREVIEW_NOT_SAVED`, `PREVIEW_REPLACED`, `PREVIEW_CANCELLED`, `FINGER_NOT_MAPPED`, `LOW_CONFIDENCE_MAPPING`,
`LOW_CONFIDENCE_CONTROL` (spread/oposição para conferir), `CONTACT_NOT_FITTED`, `CONTACT_APPROXIMATE`,
`CLIPS_REPLACED`, `CLIPS_BLENDED`, `CLIP_RESCHEDULED`, `NOTHING_TO_EXTEND`, `REBAKED`, `PROFILE_CHANGED_SINCE_PLAN`,
`ARTIFACT_OVERWRITTEN`, `VALIDATION_FAILED`, `PROFILE_INVALID`.

Exemplos completos em [`examples/`](../examples) e respostas reais em [`examples/expected_responses/`](../examples/expected_responses).
