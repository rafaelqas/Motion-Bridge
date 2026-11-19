# ADR-005 — Spread, oposição do polegar e contato por cinemática direta

**Status:** aceito (ciclo 2, M2)

## Contexto
O RF-013 pede abertura lateral dos dedos (`finger_spread`), oposição do polegar e relaxamento, com testes de faixa e
de pose. O plano (9.2) avisa que o polegar precisa de tratamento próprio, com até dois eixos. Os gestos `pinch` e `ok`
só funcionam se as pontas do polegar e do indicador se encontrarem, e isso depende das proporções de cada rig.

## Decisão: spread
Eixo = normal da palma projetada perpendicular ao osso da base do dedo (o metacarpo nos dedos longos com 4 ossos, o
primeiro osso no polegar). O eixo vai para o espaço local, com o mesmo encaixe ±X/±Z da flexão. O **sinal** é
escolhido geometricamente: um ângulo positivo leva a ponta para longe do dedo médio (o médio vai para o lado do
indicador, o polegar se afasta do indicador). A composição na junta da base é
`q = q_ref · oposição · R(spread) · R(flexão)`: a flexão acontece no plano do dedo já aberto, e com spread e oposição
em 0 a fórmula é exatamente a do 1.0.

## Decisão: oposição
Regras geométricas fixas foram testadas e descartadas: a direção "normal + 0,6·across + 0,25·forward", com torção
para o lado da polpa, funciona nos fixtures A e B, mas **afasta** o polegar no Rigify, onde o polegar de repouso já
aponta para a frente e levemente para o dorso. A oposição total passa a ser **escolhida por cinemática direta** na
geometria de repouso:

- as candidatas giram o osso da base em direção a `normal + wa·across + wf·forward` (ângulo `sigma`) e torcem em torno
  da nova direção (`tau`);
- a pontuação soma a menor distância entre a ponta do polegar e a ponta do mínimo em oposição total e a menor distância
  até a ponta do indicador em oposição parcial (curls em grades pequenas), ambas normalizadas pelo comprimento do
  indicador;
- uma grade de 48 candidatas é refinada por busca de padrão, com cache por geometria e calibração de flexão.

Resultado: o polegar alcança o mínimo a 6–7 % e o indicador a 8–10 % do comprimento do indicador nos três rigs, com
confiança `medium`.

## Decisão: contato e relax
- `contacts.thumb_index`: oposição, curl do polegar e curl do indicador ajustados (grade e busca de padrão) para as
  pontas se tocarem, com leve preferência por curl do indicador 0,55. `pinch` e `ok` usam esses valores.
  Fica: 1,3 % do comprimento do indicador nos fixtures A/B e 6,2 % no Rigify.
- `relax`: tabela por mão no perfil, aplicada sobre os outros controles na proporção do que resta de cada faixa. Assim
  um punho continua punho e a mão aberta ganha a cascata natural.

## Alternativas descartadas
- Dois eixos fixos de polegar (abdução + flexão) sem medir o resultado: dependem do roll e da pose de repouso de cada
  rig e erraram no Rigify.
- Solver de contato em tempo de animação (IK): é escopo do M5. O ajuste aqui roda uma vez, na calibração.

## Consequências
- A calibração completa leva de 1,7 a 2,6 s na primeira vez por rig e 0,2 a 0,35 s com o cache.
- O contato é medido nas pontas dos ossos, não na malha: em personagens com dedos grossos pode sobrar ou faltar alguns
  milímetros. O valor que sobra fica no perfil (`relative_distance`) e acima de 15 % gera aviso.

## Validação
`tests/unit/test_m2_controls.py` (spread lateral sem sair do plano nos rigs A/B e nos dois lados, oposição monotônica,
contato < 3 %), `tests/unit/test_control_rigs.py` (Rigify), `tests/integration_blender/test_m2_hands.py` (pinça
medida na cena do Blender).
