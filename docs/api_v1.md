# API JSON v1

Fonte de verdade: [`schemas/command_v1.schema.json`](../schemas/command_v1.schema.json) e
[`schemas/response_v1.schema.json`](../schemas/response_v1.schema.json). Tempo em **segundos**, ângulos em
**radianos**, intensidades em **[0,1]**, `left/right` sempre do ponto de vista do personagem.

## Envelope

```json
{
  "schema_version": "1.0",
  "command_id": "c-0001",
  "operation": "animate_gesture",
  "character_id": "RigA",
  "operation_id": "hand_001",
  "dry_run": false,
  "payload": {}
}
```

- `schema_version`: major diferente de 1 → `UNSUPPORTED_VERSION`; minor maior → aviso `SCHEMA_MINOR_NEWER`.
- `command_id` identifica a requisição; `operation_id` identifica o resultado editável e idempotente.
- Campos desconhecidos são rejeitados. Comando limitado a 256 KiB, profundidade 24, sem NaN/Infinity, sem chaves duplicadas.

## Resposta

```json
{
  "schema_version": "1.0", "command_id": "c-0001", "operation": "animate_gesture", "operation_id": "hand_001",
  "status": "ok", "engine_version": "0.1.0", "dry_run": false,
  "data": {}, "warnings": [{"code": "PREVIEW_NOT_SAVED", "message": "..."}], "artifacts": [{"type": "action", "name": "MB_RigA", "owned": true}]
}
```

Em erro, `data` dá lugar a `error: {code, message, details, retryable}`. `details.issues` traz `path`/`message`/
`keyword` para problemas de schema; `details.action` sugere o próximo passo.

## Operações

| Operação | Payload (principais campos) | `data` |
|---|---|---|
| `get_capabilities` | — | versões, operações disponíveis/planejadas, gestos, easings, limites, unidades |
| `list_characters` | `selected_only` | armatures com `profile_status` (`none`/`draft`/`calibrated`/`stale`) |
| `inspect_rig` | `include_bones`, `include_matrices`, `include_proposal` | ossos (hierarquia, matrizes de repouso), fingerprint, detecção de dedos, estado do perfil |
| `propose_rig_profile` | `sides` | perfil proposto (não salvo), diagnóstico, itens de baixa confiança |
| `calibrate_rig` | `mapping_overrides`, `hand_bone_overrides`, `joint_overrides`, `confirm_low_confidence`, `use_current_pose_as_neutral`, `embed_in_blend`, `save_to_user_dir` | perfil confirmado e salvo (`dry_run` só gera rascunho de sessão) |
| `set_semantic_pose` | `side`, `fingers: {index: {curl}}`, `output` (`preview`/`plan`/`commit`), timing | prévia estática ou clip de pose |
| `animate_gesture` | `gesture`, `side`, `start_seconds`, `duration_seconds`, `strength`, `easing`, `bezier`, `finger` (point), `stagger_seconds`, `output`, `on_conflict`, `on_modified`, `keying`, `placement` | plano e, conforme `output`, prévia ou commit |
| `plan_animation` | `clips: [{type: gesture|pose, operation_id, ...}]` (até 64), `on_conflict` | `plan_id`, clips com frames, conflitos (`committed`, `foreign`), custo |
| `preview_animation` | `plan_id` (ou `operation_id` no envelope), `mode` (`static`/`live`), `time_seconds` | `preview_id`, frames-chave, pose aplicada |
| `cancel_preview` | `preview_id` ou `all: true` | prévias restauradas |
| `commit_animation` | `plan_id`, `on_conflict`, `on_modified`, `keying`, `placement` | clips gravados/inalterados/substituídos, nº de F-curves e chaves |
| `inspect_animation` | — (`operation_id` opcional no envelope) | clip(s), frames, `modified` |
| `remove_animation` | `confirm: true`, `on_modified` (`operation_id` obrigatório) | removido, restantes |
| `validate_animation` | `plan_id` ou `committed: true`, `max_step_deg`, `tolerance_deg` | `passed`, `violations`, métricas, fidelidade |
| `import_visemes` (M3), `animate_target` (M5) | — | ainda indisponíveis: `INVALID_PARAMETER` com `reason: operation_not_available` |

### Semântica dos gestos

`target_curl = strength × pose_completa`. Pose completa: `fist` = dedos longos 1,0 e polegar 0,75; `point` = dedo
escolhido 0, outros longos 1,0, polegar 0,6; `thumbs_up` = polegar 0, longos 1,0; `open_hand` = tudo 0 (`strength`
não tem efeito no schema 1.0). Um clip vai do valor que o canal tem no início (alvo do clip anterior, ou mão aberta)
até o alvo, dentro de `[start, start+duration]`. Com `stagger_seconds`, cada dedo começa um pouco depois (ordem
polegar→mínimo) e todos terminam juntos.

### Políticas

- `on_conflict`: `error` (padrão) | `replace_owned` (substitui clips próprios sobrepostos ou com mesmo
  `operation_id`) | `blend` (reservado M2).
- `on_modified`: `error` (padrão; edição manual em canal próprio → `ARTIFACT_MODIFIED`) | `overwrite`.
- `keying`: `sparse` (chaves nas fronteiras com interpolação equivalente ao easing; segmentos que desviariam mais de
  2° recebem chaves por frame) | `bake` (uma chave exata por frame).
- `placement`: `auto` | `active_action` | `nla`.
- Mesmo `operation_id` com o mesmo hash → nada é reescrito. Hash diferente → `OPERATION_EXISTS_WITH_DIFFERENT_HASH`.
- Animação não pertencente ao MotionBridge nos mesmos canais → `CHANNEL_CONFLICT`, sem exceção de política.

## Códigos de erro

`INVALID_SCHEMA`, `UNSUPPORTED_VERSION`, `INVALID_PARAMETER`, `CHARACTER_NOT_FOUND`, `RIG_NOT_CALIBRATED`,
`AMBIGUOUS_BONE_MAP`, `UNSUPPORTED_RIG`, `CHANNEL_CONFLICT`, `PREVIEW_NOT_FOUND`, `ARTIFACT_MODIFIED`,
`OPERATION_EXISTS_WITH_DIFFERENT_HASH`, `FILE_ACCESS_DENIED`, `AUDIO_BACKEND_UNAVAILABLE`, `UNREACHABLE_TARGET`,
`SOLVER_FAILED`, `BLENDER_CONTEXT_UNAVAILABLE`, `TIMEOUT`, `INTERNAL_ERROR`.

`INVALID_SCHEMA` = estrutura (campo desconhecido, tipo, obrigatório); `INVALID_PARAMETER` = valor (faixa, enum, padrão).

## Avisos frequentes

`PREVIEW_NOT_SAVED`, `PREVIEW_REPLACED`, `PREVIEW_CANCELLED`, `FINGER_NOT_MAPPED`, `LOW_CONFIDENCE_MAPPING`,
`CLIPS_REPLACED`, `REBAKED`, `PROFILE_CHANGED_SINCE_PLAN`, `ARTIFACT_OVERWRITTEN`, `VALIDATION_FAILED`, `PROFILE_INVALID`.

Exemplos completos em [`examples/`](../examples) e respostas reais em [`examples/expected_responses/`](../examples/expected_responses).
