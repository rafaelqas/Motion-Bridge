# ADR-017: chão irregular e ponto do pé (`walk.ground`, `footfalls[].contact`)

**Status:** aceito (ciclo 12, M5)

## Contexto
Até a 0.11.0, o `walk` supunha um chão plano na altura do início, e o ponto controlado era sempre o tornozelo. Com
isso:
- não dava para subir uma escada nem andar numa rampa;
- não dava para pôr a ponta do pé numa marca ou o calcanhar logo depois da borda de um degrau.

As duas limitações estavam no ADR-016.

O princípio continua o mesmo: o agente passa valores com significado (onde, a que altura, qual ponto do pé) e o
plugin faz exatamente isso ou recusa dizendo por quê.

## Decisão
- **Contrato 1.9, `ground`:**
  - `flat` (padrão): o comportamento de antes, com a altura de `point` ignorada;
  - `given`: cada pegada diz a altura do chão onde pousa, sem malha. É um controle direto, como um slider:
    - `at.up` é relativo ao chão onde aquele pé estava no início;
    - `point` usa a altura no mundo.
    Exige `footfalls`.
  - `surface` + `ground_objects`: o chão é o topo das malhas listadas (o chão também entra na lista). Funciona com
    `footfalls` e por intenção.
- **Contrato 1.9, `contact`** por pegada (`ankle` padrão, `heel`, `ball`, `toe`): o ponto do pé que fica exatamente
  sobre `at`/`point`.
  - Os pontos da sola (fundo do calcanhar, planta, ponta, meio, todos na altura da sola) são medidos na malha
    deformada do próprio pé, nos vértices dos ossos do pé e dos dedos, e guardados no referencial do osso do pé
    (`adapter/ground.py`).
  - Sem malha, saem dos ossos, e a resposta informa `foot_points: "bones"`.
- **Como o pé fica no chão (`surface`):** em cada pouso, o chão é procurado logo abaixo do calcanhar, do meio e da
  planta.
  - Se o meio cai numa face e nenhum dos outros pontos fica acima do plano dela, o pé deita nesse plano. Numa rampa,
    o pé inclina em relação ao chão onde estava no início, girando em torno do meio da sola.
  - Caso contrário, o pé está atravessando uma borda e fica reto no ponto mais alto (`edge: true`).
  - Depois da inclinação, o pé desliza no plano do chão até o ponto de contato voltar exatamente ao lugar pedido. A
    inclinação nunca tira o contato do lugar.
  - O pé sobe ou desce a altura do chão em relação ao chão de onde partiu, e o corpo acompanha a média dos pés.
- **Balanço:**
  - ao subir, o pé faz a mudança de altura nos primeiros 60% do balanço, e ao descer, nos últimos 60%, para passar
    pela borda (`gait.swing_rise`);
  - sobre uma superfície, a sola é conferida contra o chão em 19 pontos do caminho, e o balanço sobe o mínimo para
    manter uma folga de 1% da perna;
  - o valor usado é devolvido em `swing_lift`, e `lift` continua sendo o mínimo.
- **Os dedos ficam planos (correção).** O rolamento do calcanhar girava o pé inteiro em torno da articulação dos
  dedos, e os vértices à frente dela afundavam no chão, até 2,4% da perna na Miku. Isso acontecia desde a 0.10.0 e
  só apareceu quando o benchmark passou a medir os vértices.
  - Agora o osso dos dedos, quando existe e é filho do pé, mantém a orientação que teria sem o rolamento.
  - Sem osso de dedo, o pé rola sobre a ponta da sola medida na malha. Sem malha, rola sobre a ponta do osso do pé,
    que é o único dado real nesse caso.
- **Recusas** (`INVALID_PARAMETER`, com `footfall`, `foot` e `reason`), antes de resolver qualquer pose:
  - `no_ground_under_foot`: nenhum dos `ground_objects` debaixo do pé (também no início);
  - `foot_off_edge`: menos de dois entre calcanhar, meio e planta apoiados. Os dedos podem ficar para fora de uma
    borda;
  - `slope_too_steep`: mais de 30°;
  - `step_too_high`: o chão dos dois pés difere mais de 0,5 perna;
  - `swing_hits_ground`: para passar, o balanço teria de subir mais de 0,6 perna (o máximo de `lift`).
  - No motor, combinações sem sentido também são recusadas: `given` sem `footfalls`, `surface` sem `ground_objects`,
    `ground_objects` fora de `surface`, e `at.up` fora de `given`.

## Alternativas descartadas
- **Supor sempre um chão plano infinito na altura do início além das malhas:** descer de uma plataforma ficaria
  impossível, porque o chão "virtual" estaria acima. O agente lista o chão como qualquer outro objeto.
- **Medir o chão só sob o tornozelo:** um pé com metade fora de um degrau pareceria apoiado. Com três pontos, a borda
  é detectada e recusada.
- **Inclinar o pé em torno do tornozelo:** a sola entraria ou sairia da rampa. A inclinação é em torno do meio da
  sola, seguida do deslizamento no plano.
- **Recusar quando o balanço passa perto de um degrau, em vez de levantá-lo:** subir uma escada exige levantar o pé.
  O plugin levanta o mínimo, informa quanto, e só recusa quando nenhum balanço possível passa.

## Consequências
- Escadas, rampas e terreno funcionam com o mesmo controle de pegadas, e o modo por intenção serve para rampas.
- Numa escada, por intenção, o passo pode cair na borda e ser recusado com `foot_off_edge`. Nesse caso, use
  `footfalls`.
- **Limitações:**
  - o chão é lido no quadro de início (não pode se mover durante o andar);
  - a altura máxima é meia perna por passo, e a inclinação máxima é 30°;
  - os dedos ficam planos, mas os vértices da dobra entre o pé e os dedos ainda descem até 1% da perna no auge do
    rolamento (0,7 cm na Miku);
  - pernas cruzadas e corrida continuam fora (próximas etapas do plano).

## Validação
- `tests/unit/test_gait.py`:
  - o corpo sobe com os pés e nunca desce numa subida;
  - o perfil do balanço sobe cedo e desce tarde.
- `tests/contracts/test_walk_contracts.py`:
  - `ground`, `ground_objects` e `contact` são repassados ao solver;
  - as combinações inválidas são recusadas com o campo certo.
- `tests/integration_blender/test_walk_ground.py`:
  - alturas dadas levantam pés e corpo;
  - na escada da cena, pés e corpo ficam na altura do degrau, sem atravessá-lo em nenhum quadro;
  - a rampa inclina o pé 15° com o tornozelo no lugar;
  - `contact: "ball"` pousa a planta onde pedido;
  - as cinco recusas são testadas.
- `scripts/bench_walk.py --build-ground`: 15 casos, todos aprovados (veja `docs/reports/cycle-012.md`).
