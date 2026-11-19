# Arquitetura

## Camadas

```text
 Agente / UI / CLI  ──JSON v1──►  Engine (core)  ──SceneBackend──►  BlenderBackend (bpy, thread principal)
                                    │                                    │
                     schema ▸ rig ▸ hands ▸ gestures              rig_inspector  pose_writer
                     curves ▸ timeline ▸ validation               animation_writer  storage
                                                                   preview_state (handlers)
```

| Nível | Onde | Regra |
|---|---|---|
| L1 intenção | `gestures.py`, operações `animate_gesture`/`plan_animation` | nunca toca `bpy` |
| L2 controles semânticos | canais `hand.<side>.<finger>.curl` em `timeline.py` | nunca assume nomes de ossos |
| L3 execução | `hands.py` (ângulos/quaternions) → `FCurveSpec` → `animation_writer.py` | nunca interpreta texto livre |

A conversão L2→L3 usa o **perfil do rig** (mapa de ossos, eixo/sinal, limites), nunca nomes fixos.

## Módulos do core (`core/motionbridge_core`, Python puro)

- `schema.py` + `jsonschema_lite.py`: parser JSON estrito (rejeita NaN/Infinity, chaves duplicadas, tamanho e
  profundidade excessivos) e validador do subconjunto de JSON Schema 2020-12 usado pelos contratos, com caminho JSON
  em cada erro. Preenche `default`s do schema.
- `rig.py`: tokenização de nomes (convenções `.L`, `_R`, `Left…`, `mixamorig:`, `DEF-`…), cadeias por topologia,
  pontuação/confiança/razões, calibração geométrica e fingerprint.
- `profiles.py`: validação semântica, migração e visão de execução (`ProfileRuntime`).
- `hands.py`: `curl → ângulos → q = q_ref ⊗ axis_angle(eixo, sinal·θ)` e conversão para o modo de rotação do osso.
- `gestures.py`: gestos como funções que geram poses semânticas.
- `curves.py`: easing, `TimeMap` (segundos ↔ frames, FPS não inteiro), canais por partes.
- `timeline.py`: clips, hash semântico, conflitos de canal, avaliação, planejamento de chaves.
- `validation.py`: limites, continuidade, tempo e fidelidade das F-curves.
- `engine.py`: as 14 operações v1, sessões de prévia/plano/rascunho, envelope de resposta.
- `backend.py`: interface abstrata que o Blender implementa (e um backend em memória implementa nos testes).

O core roda igual fora do Blender (Python 3.11+) e dentro dele (cópia em `blender_extension/vendor_core`, sincronizada
por `scripts/sync_core.py`; um teste falha se as cópias divergirem).

## Extensão (`blender_extension`)

- `adapter/compat.py` concentra a API de Actions com slots/layers (4.4+; a API legada foi removida no 5.0).
- `adapter/animation_writer.py` é o único lugar que escreve keyframes. Ele só modifica F-curves listadas como
  próprias no estado e nunca escreve em Actions alheias.
- `adapter/preview_state.py` registra handlers persistentes: `frame_change_post` (prévia ao vivo), `save_pre`/
  `save_post` (restaura a pose original antes de salvar e reaplica depois) e `load_pre` (restaura e limpa a sessão).
- `api.py` expõe `execute()`, `execute_json()`, `execute_batch()` e `execute_batch_text()`. Recusa chamadas fora da
  thread principal com `BLENDER_CONTEXT_UNAVAILABLE`.
- `ui/` usa somente `api.execute`: a UI e os agentes passam pelo mesmo contrato.

## Contrato de não destrutividade

| Operação | Escrita persistente |
|---|---|
| `get_capabilities`, `list_characters`, `inspect_rig`, `propose_rig_profile`, `plan_animation`, `validate_animation`, `inspect_animation`, qualquer `dry_run` | nenhuma |
| `set_semantic_pose`/`preview_animation` (prévia) | só pose temporária, com snapshot; nunca entra no arquivo salvo |
| `calibrate_rig` | Text `MB_profile_<objeto>.json` + arquivo na pasta de dados da extensão |
| `commit_animation` / `animate_gesture(output=commit)` | só a Action `MB_<objeto>` (marcada como própria) e, se necessário, a trilha NLA `MB_hands` |
| `remove_animation` | remove apenas canais próprios; mantém a Action se houver keys humanas nela |

### Dados próprios

- Uma Action por personagem, `use_fake_user=True`, propriedades `motionbridge_owned`, `motionbridge_character`,
  `motionbridge_slot` e `motionbridge_state` (JSON com clips, canais próprios, digests e mapeamento de tempo).
- Colocação `auto`: Action ativa se o slot ativo estiver livre; senão uma trilha NLA `MB_hands` abaixo da Action do
  animador. Animação alheia nos mesmos canais gera `CHANNEL_CONFLICT` e nada é escrito.
- Digests por canal detectam edição manual (`ARTIFACT_MODIFIED`); só `on_modified: "overwrite"` sobrescreve.

## Tempo

`frame = segundos × fps / fps_base + scene.frame_start`. Chaves são criadas em frames fracionários exatos; o
estado guarda o mapeamento usado e um novo commit regera as chaves se o FPS mudar (a duração em segundos é preservada).

## Threads

Toda chamada `bpy` acontece na thread principal (operadores, handlers ou scripts). O M4 adicionará uma fila
thread-safe consumida por `bpy.app.timers`; até lá não existe nenhuma thread nem socket.
