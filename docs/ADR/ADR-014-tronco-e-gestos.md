# ADR-014 — Tronco e gestos de corpo (`move_torso`, `body_gesture`)

**Status:** aceito (ciclo 9, M5)

## Contexto
Com o quadril (ADR-013), a cabeça (ADR-011) e os braços (ADR-009, ADR-012) cobertos, faltavam o tronco e os
gestos que um agente pede por intenção: "acene", "concorde com a cabeça", "dê de ombros". Como nos gestos de mão,
o agente não deve compor isso osso por osso.

## Decisão
- **Duas operações, contrato 1.6:**
  - `move_torso`: `bend_deg` (frente +), `side_deg` (esquerda +), `twist_deg` (esquerda +), com janela, entrada
    e saída suaves e `limit_per_bone_deg` (25).
  - `body_gesture`: `gesture` (`nod`, `shake`, `tilt`, `shrug`, `wave`), `side`, `amplitude_deg`, `cycles`,
    `ease_seconds` e `hand_pose` (só no `wave`).
- **Um solver genérico de cadeias:** cada "parte" é uma cadeia girada em torno de um eixo do próprio personagem.
  - A frente vem dos olhos, o cima é o do mundo, e a esquerda é `cima × frente`.
  - O giro composto da chave é repartido entre os ossos (`shares`), todos em torno do mesmo eixo, e vira o delta
    local da camada (`D = M⁻¹ · Rc⁻¹ · R · Rc · M`).
  - Verificação: o osso do topo de cada parte precisa terminar com a mudança de orientação pedida, medida na pose
    avaliada.
- **Cadeias por nome:**
  - **Tronco:** os ancestrais do pescoço com nome de coluna (`spine*`, `chest`...), do quadril ao pescoço.
  - **Gestos de cabeça:** pescoço e cabeça, com a cabeça fazendo 60% do giro.
  - **`shrug`:** as clavículas, ou seja, o pai do braço quando ele tem nome de `clavicle`, `shoulder` ou `collar`.
- **Curvas** (`bodygest.py`):
  - `nod`: só desce e volta, `cycles` vezes.
  - `shake` e o balanço do `wave`: seno.
  - `tilt` e `shrug`: vai, segura e volta.
  - Todas com envelope suave, 0 fora da janela.
- **`wave`:** o braço sobe ao lado da cabeça com os dedos para cima e a palma para a frente. A normal da palma vem
  da calibração da mão. A mão balança em torno do eixo da frente. O braço usa o solver de dois ossos, os dedos
  abrem e, no fim, voltam ao que eram (como no `point_at`). Exige a mão calibrada; os outros gestos, não.
- **Conflitos:** um gesto de cabeça e um `look_at` na mesma janela são `CHANNEL_CONFLICT` (mesmo lado `head`), e um
  `wave` conflita com outra operação do mesmo braço.

## Bug de base encontrado e corrigido
Os quatérnios de uma animação real raramente são unitários. No show, o `lowerarm_l` chega a norma 0,9365. O Blender
normaliza ao avaliar a pose, mas o solver de dois ossos e o cálculo do delta liam os valores crus. Isso deixava até
2,9° de erro na mão e 2,1 unidades de posição. Corrigido em `_basis_q` e no `cur_q` do solver de dois ossos: o erro
do `wave` caiu para 0,0°, e o `point_at` no show foi de 0,9° para 0,0°. A falha afetava toda operação sobre um braço
animado: pegada, apontar e tocar.

## Alternativas descartadas
- **Gestos como clipes de rotação fixos por osso:** não se adaptam aos eixos de cada rig nem respeitam a animação
  existente.
- **Mãos na cintura e braços cruzados agora:** envolvem colisão entre os braços e o corpo e contato da palma. Ficam
  para um ciclo próprio, sobre o `touch`.

## Consequências
- Um agente pede "acene com a esquerda de 8,6 a 10,2 s" ou "incline o tronco 30° e gire 25°" num comando só, sobre
  qualquer animação.
- O `nod` e o `shrug` são sutis por natureza. Nas imagens de longe, os números dizem mais que o olho.

## Validação
- `tests/contracts/test_body_gesture_contracts.py`: eixos e sinais do tronco, limite, cadeias e eixos dos gestos de
  cabeça, `nod` só para baixo, clavículas em sentidos opostos, `wave` com calibração exigida e dedos de volta, e
  conflito com `look_at`.
- `tests/integration_blender/test_body_gestures.py`: tronco medido na pose, `nod` e `shake`, conflito, `shrug`
  subindo os dois ombros e `wave` com a mão acima do ombro e de volta.
- `scripts/bench_body.py`: 7 casos no Mimic (show) e na Miku, todos aprovados (veja `docs/reports/cycle-009.md`).
