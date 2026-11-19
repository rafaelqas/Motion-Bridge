# Solução de problemas

| Código / sintoma | Causa provável | O que fazer |
|---|---|---|
| `RIG_NOT_CALIBRATED`, `reason: no_profile` | o personagem nunca foi calibrado | `propose_rig_profile` → `calibrate_rig` (UI: Analyze Rig → Confirm Mapping) |
| `RIG_NOT_CALIBRATED`, `reason: fingerprint_mismatch` | ossos mudaram depois da calibração | recalibrar; o perfil antigo não é usado para não gerar eixos errados |
| `AMBIGUOUS_BONE_MAP` | algum dedo com confiança `low` (constraints, cadeia incompleta, lado ambíguo, candidatos empatados) | corrigir com `mapping_overrides`/`joint_overrides` ou confirmar com `confirm_low_confidence` |
| `CHANNEL_CONFLICT` com `foreign` | outra Action, faixa NLA ou driver já anima esses ossos | remover/mover essas keys ou animar outra mão; o MotionBridge nunca sobrescreve |
| `CHANNEL_CONFLICT` com `conflicts` | clips próprios se sobrepõem no tempo | ajustar tempos ou `on_conflict: "replace_owned"` |
| `OPERATION_EXISTS_WITH_DIFFERENT_HASH` | mesmo `operation_id`, parâmetros diferentes | novo `operation_id` ou `on_conflict: "replace_owned"` |
| `ARTIFACT_MODIFIED` | keys do MotionBridge foram editadas à mão | manter as edições (não faça nada) ou `on_modified: "overwrite"` |
| `PREVIEW_NOT_FOUND` | prévia já cancelada, substituída ou arquivo recarregado | `cancel_preview` com `all: true` é sempre seguro |
| `BLENDER_CONTEXT_UNAVAILABLE` | chamada fora da thread principal | agendar com `bpy.app.timers.register` |
| `INVALID_SCHEMA` / `INVALID_PARAMETER` | comando fora do contrato | ver `details.issues[].path` |
| Dedo dobra para o lado errado | eixo/sinal mal inferido (rig incomum) | Rig Mapping → ↔ na junta → Test Curl → Confirm Mapping (ou `joint_overrides.flex_sign`) |
| Prévia "presa" | — | botão **Restore Pose** (sempre visível em Rig Mapping e Hands) ou `cancel_preview {"all": true}` |
| Animação não aparece no Dope Sheet | a Action foi colocada numa trilha NLA `MB_hands` porque já havia uma Action ativa | editar no NLA (Tab na faixa) ou remover a Action alheia e recommitar com `placement: "active_action"` |

Relatórios: o painel Diagnostics guarda a última resposta completa; **Export Last Response** salva em JSON.
