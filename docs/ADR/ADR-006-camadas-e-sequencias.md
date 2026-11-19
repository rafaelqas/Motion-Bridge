# ADR-006 — Timeline em camadas, blend, schedule_after e operações com várias batidas

**Status:** aceito (ciclo 2, M2)

## Contexto
O RF-016 pede camadas de animação e detecção lógica de colisão de canais ("dois gestos com canais coincidentes são
resolvidos"). O plano (10.2) lista as escolhas `replace`, `blend` e `schedule_after`. Os gestos `count` e
`wave_fingers` (9.3) precisam de várias transições num pedido só, com idempotência e remoção por `operation_id`
(RF-015).

## Decisão
- **Canais por mão:** `curl.<dedo>`, `spread.<dedo>`, `opposition`, `relax`. Um clip leva só os canais que define.
  Os gestos de pose definem todos, para não herdar spread ou oposição do clip anterior.
- **Avaliação em camadas:** os clips de um canal são aplicados em ordem (início, depois `sequence` de commit):
  `v = abaixo + peso · progresso_suavizado · (alvo − abaixo)`. Sem sobreposição e com peso 1, isso é exatamente a
  cadeia de transições do 1.0. Com sobreposição, o clip de cima assume a partir do valor que está em movimento,
  sem salto.
- **Políticas de conflito:** `error` (padrão), `replace_owned`, `blend` (aceita a sobreposição como camada, com
  `blend_weight`) e `schedule_after` (move a operação inteira para depois das sobrepostas). O hash do clip identifica o
  **pedido**, não o horário final, então reenviar um comando reagendado dá `unchanged`.
- **Operações com várias batidas:** cada batida é um clip; todas compartilham o `operation_id`. O hash da operação
  combina os hashes das batidas, e as batidas da mesma operação nunca conflitam entre si. Inspeção e remoção agem
  sobre a operação inteira.
- **Chaves:** os instantes de chave de um dedo são as fronteiras de todos os canais que o movem. Um segmento recebe a
  interpolação do easing só quando todas as camadas que se movem nele o cobrem exatamente com a mesma forma; caso
  contrário, LINEAR mais a verificação de fidelidade de 2°, que refina por frame onde for preciso. Canais constantes
  no segmento (por exemplo, relax 0 → 0) são ignorados nessa escolha.

## Consequências
- Clips 1.0 guardados em arquivos continuam válidos e com o mesmo hash (os campos 1.1 só aparecem quando usados).
- Sobreposições com `blend` custam mais chaves (os segmentos misturados são refinados por frame).
- `count` muito rápido pode passar do limite de continuidade (30°/frame a 24 fps); a validação aponta, como deve.

## Validação
`tests/unit/test_m2_timeline.py` (camadas contínuas, mistura ponderada, equivalência com o 1.0, hash preservado no
reagendamento, batidas sem conflito, fidelidade das chaves dos gestos novos), `tests/contracts/test_m2_contracts.py`
(blend, schedule_after, idempotência de sequências) e `test_m2_hands.py` no Blender.
