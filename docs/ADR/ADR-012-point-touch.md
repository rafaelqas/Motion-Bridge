# ADR-012 — Apontar e tocar (`point_at` e `touch`)

**Status:** aceito (ciclo 7, M5)

## Contexto
Depois de pegar (ADR-009/010) e olhar (ADR-011), os gestos de braço mais pedidos são apontar para algo e tocar
algo: um botão, outro personagem, o próprio corpo ("mão no peito"). Para o agente, as duas tarefas exigem o que
ele faz mal: posicionar o braço no espaço, alinhar um dedo com um alvo e encostar na superfície sem atravessar
nem ficar no ar.

## Decisão
- **Duas operações, contrato 1.4:**
  - `point_at`: `side`, `target`, `start_seconds`, `duration_seconds`, com entrada e saída suaves.
  - `touch`: `side`, `target`, `touch_seconds`, `approach_seconds`, `hold_seconds` e `return_seconds`.
  - Em comum: `finger` (indicador por padrão), `hand_pose` (`point` ou `keep`) e `sample_step_frames` (1).
  - Alvos: um objeto, `{object, bone}`, um ponto ou, só no `point_at`, a câmera.
- **Um solver para as duas** (`adapter/aim_solver.py`): em cada chave, a cena é avaliada como está animada, e só
  a camada do MotionBridge neste braço fica muda.
  - A geometria do dedo (base e ponta) é tomada no referencial da mão, já com a pose de dedo que será animada.
  - **point:** a mão vai na linha ombro → alvo, a uma distância natural (cotovelo levemente dobrado), e o pulso
    gira até a linha do dedo passar pelo alvo.
  - **touch:** o ponto de toque é escolhido uma vez, no instante do toque, e depois seguido no referencial do
    objeto ou do osso. O dedo chega contra a normal, vindo do lado do ombro.
  - O braço usa o solver analítico de dois ossos da pegada. O resultado é a camada de deltas do ADR-010: a
    animação do braço nunca é editada, e plano, prévia, commit, validação, remoção e conflito com outra
    operação do mesmo braço funcionam como na pegada.
- **Onde tocar uma parte do corpo:** um raio do osso para a frente do personagem, levemente inclinado para o
  lado da mão que toca. A frente vem dos olhos, a mesma direção do `look_at`. O braço que toca é excluído da
  superfície.
  - Antes, o ponto mais próximo do osso caía na lateral do tronco (a axila do rig A), e o dedo entrava no ombro.
  - Em objetos, vale a superfície mais próxima da mão.
- **Contato calibrado na malha:** no instante do toque, o MotionBridge mede a distância com sinal da pele da
  ponta do dedo até a superfície. A mão desliza na normal até encostar, sem vão e sem afundar. Só o raio do osso
  não basta: um dedo que chega inclinado, ou com a ponta reta, deixava um vão de 0,0066 numa caixa.
- **Dedos:** com `hand_pose: "point"`, o gesto de apontar entra junto com o braço. No fim, um clipe devolve os
  dedos exatamente ao estado que tinham antes, lido da timeline (curvatura, abertura, oposição e relaxamento).
- **Verificação de cada chave:** a pose é aplicada e a cena é reavaliada.
  - `point`: ângulo entre a linha do dedo e o alvo.
  - `touch` em força total: folga e penetração da pele.
  - Fora de alcance: `TARGET_OUT_OF_REACH`, com o braço parando esticado, nunca deformado.

## Alternativas descartadas
- **Child Of / Damped Track do Blender na mão:** não dão contato medido, nem divisão natural entre braço e pulso,
  nem algo que o agente possa conferir antes de gravar.
- **Ponto de toque como "o mais próximo do osso":** escolhe faces laterais (axila) e leva o dedo para dentro de
  outra parte do corpo.
- **Teste de "dentro" pela normal do ponto de contato:** é ambíguo nas faces laterais perto de uma quina. Vale a
  normal da própria face.

## Consequências
- O `touch` é lento num personagem grande: 11,5 s no Mimic, com 64 mil vértices, porque a malha é avaliada
  em cada chave do toque para medir o contato.
- O ponto de toque é escolhido uma vez. Não há escolha explícita de "em cima do ombro" ou "atrás". Para isso, o
  agente passa um `point` ou outro osso.
- `point_at` mira a linha do dedo, mas não controla o giro do antebraço (palma para baixo ou para o lado).

## Validação
- `tests/unit/test_aim.py`: pesos da janela e estado dos dedos lido da timeline.
- `tests/contracts/test_aim_contracts.py`: calibração exigida, gesto de entrada e volta ao estado anterior
  (inclusive um punho), `hand_pose: "keep"`, commit, validação, remoção, conflito e janela do toque.
- `tests/integration_blender/test_aim.py`: apontar (no rig parado e sobre um braço animado, com as chaves
  intactas), tocar uma caixa, tocar o próprio peito e alvo fora de alcance relatado.
- `scripts/bench_aim.py` no show do Mimic, com a mão esquerda em garra: veja `docs/reports/cycle-007.md`.
