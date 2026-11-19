# ADR-004 — Calibração geométrica e chaves esparsas com refinamento

**Status:** aceito (ciclo 1)

## Contexto
O agente não deve adivinhar eixos locais. Os rigs variam (rolls, poses de repouso, modos de rotação). O plano pede
keyframes "nos momentos necessários", sem excesso, com opção de bake por frame, e reprodutibilidade numérica.

## Decisão: calibração
Inferir eixo/sinal **da geometria de repouso**, sem girar ossos: a normal da palma vem da quiralidade da mão
(`s · cross(forward, across)`, `s = ±1` por lado) e cada junta flexiona em torno de `cross(dir_osso, normal⊥)`.
O eixo é levado ao espaço local do osso e encaixado em ±X/±Z até 20° de desvio (registrado). A verificação visual do
plano é coberta pelo Test Curl, pelas prévias renderizadas e por testes que medem, no Blender, a ponta do dedo
indo para a palma e o dedo encurtando monotonicamente com o curl.

Alternativas descartadas: testar rotações e medir (lento, modifica pose); assumir eixo X fixo (falha no rig B).

## Decisão: chaves
- `sparse`: chaves só nas fronteiras de transição; a interpolação do Blender reproduz o easing (CUBIC+EASE_IN_OUT =
  `ease_in_out_cubic` exata; BEZIER com handles FREE em 1/3 e 2/3 = smoothstep exato; bézier do usuário exata).
  Para cada junta e segmento, o erro entre a interpolação do Blender e a rotação exata é medido em 7 pontos; acima de
  2° o segmento recebe chaves por frame. Quaternions (nlerp) ficam abaixo de ~1,2° em gestos usuais; Euler em eixo
  não principal (rig B) é refinado.
- `bake`: uma chave exata por frame.

## Consequências
- Rig A: 348 chaves para a demo de 4 gestos; rig B: 1473 (eixos torcidos + Euler).
- A avaliação real do Blender bateu com o motor (erro máximo 1,0725°, exatamente o previsto pelo modelo nlerp).
- Rigs com controles indiretos (constraints) recebem confiança `low` e exigem confirmação explícita.

## Validação
`tests/unit/test_rig.py`, `tests/unit/test_timeline.py`, `test_calibration.py`, `test_commit.py::test_scene_evaluation_matches_engine`.
