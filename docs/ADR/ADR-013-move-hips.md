# ADR-013 — Mover o quadril com os pés plantados (`move_hips`)

**Status:** aceito (ciclo 8, M5)

## Contexto
O pedido era "travar os pés". Ao olhar os rigs reais, o problema mudou de forma:
- **Mimic:** as pernas já são IK. O `calf_*` tem um constraint IK que aponta para `foot_*.001`, um osso de
  controle sem pai. No show, os pés não deslizam.
- **Miku (VRM) e Mixamo:** as pernas são FK. Qualquer mudança no quadril arrasta os pés.

O que o agente precisa, nos dois casos, é mudar a postura (agachar, inclinar para a frente, passar o peso para um
lado) sem que os pés saiam do lugar. Limpar o deslizamento de um mocap é outro uso, que fica para quando houver
mocap de teste.

## Decisão
- **Operação nova, contrato 1.5:** `move_hips` com `offset` (`down`, `forward`, `side`, em frações do comprimento
  da perna), `start_seconds`, `duration_seconds`, entrada e saída suaves (0,4 s), `plant_feet` (true) e `bones`.
  Não precisa calibrar a mão.
- **Detecção por nome:**
  - o quadril é `pelvis` ou `hips`, inclusive `mixamorig:Hips` e `J_Bip_C_Hips`;
  - cada perna é coxa → canela → pé, com lado;
  - ossos auxiliares ficam de fora (`Retract`, `.001`, `twist`, `pole`, `IK`...);
  - num rig IK, o pé pode não ser filho da canela, e a detecção registra isso.
- **Cada perna é classificada no Blender:**
  - `rig_ik`: a canela tem um IK cujo alvo não segue o quadril. O rig já planta o pé, e o MotionBridge só confere.
  - `solved`: perna FK. Coxa, canela e pé são resolvidos com o solver de dois ossos da pegada, para o pé manter
    exatamente a matriz que a animação lhe dava.
- **A camada passa a ter posição:** o registro em camada ganha `locations` por chave (`[dx, dy, dz]` no
  referencial do osso). A gravação ganha curvas de `location` na Action da camada, e o constraint *After
  Original (Full)* aplica `animação @ T(d)`. A prévia compõe `location = base + rot_base @ (escala · d)` (modo
  `LOCATION` em `BoneChannelValues`).
- **As pernas são resolvidas para o deslocamento real de cada chave** (deslocamento × peso). Resolver para o
  deslocamento cheio e só suavizar os deltas depois fazia os pés escorregarem 3,6% do comprimento da perna na
  entrada e na saída: a solução para meio deslocamento não é metade da solução cheia.
- **Verificação de cada chave:** a pose é aplicada e a cena é reavaliada. O relatório traz quanto o pé saiu do
  lugar e o erro do quadril. Uma perna esticada além do alcance é relatada (`LEG_OUT_OF_REACH`).

## Alternativas descartadas
- **Mexer nos controles IK do animador (`foot_*.001`):** edita dados do usuário. Num rig IK, mover só o quadril já
  basta.
- **Constraint IK do Blender nas pernas FK:** acrescenta uma fonte de verdade fora do que o MotionBridge mediu, e
  o resultado depende do pole e do estiramento.
- **Rotação do quadril em vez de translação:** agachar e passar o peso são deslocamentos, não giros. Inclinar o
  tronco pode virar um parâmetro depois.

## Consequências
- Funciona nos dois tipos de rig sem configurar nada. A resposta diz como cada perna foi tratada (`legs_mode`).
- Ainda não há inclinação do tronco nem giro do quadril, nem limpeza de deslizamento de mocap
  (`plant_feet` automático por contato).
- Um deslocamento grande para cima estica as pernas FK até o limite. O pé levanta um pouco, e isso é relatado.

## Validação
- `tests/contracts/test_hips_contracts.py`: detecção, curvas de `location` com entrada e saída, conflito, prévia
  com a translação composta e teste unitário da composição.
- `tests/integration_blender/test_hips.py`: pernas FK com os pés parados e o quadril no lugar pedido, perna IK
  deixada para o rig, prévia restaurando a pose e remoção.
- `scripts/bench_hips.py` na Miku (FK) e no show do Mimic (IK): veja `docs/reports/cycle-008.md`.
