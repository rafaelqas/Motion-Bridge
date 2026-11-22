# ADR-018: controle do braço por chaves (`move_arm`)

**Status:** aceito (ciclo 13, M5)

## Contexto
A análise do show do Mimic (feito por IA) mostrou que o centro da cena são os braços: a pose "SHOW", os golpes
("stabs") e o "YEAH". Também mostrou que é ali que estão os piores defeitos:
- mais de 500 trocas de quadro acima de 18°/quadro;
- estalos de 67° a 152° num único quadro.

As operações existentes não davam ao agente controle geral do braço:
- `point_at` mira um dedo;
- `touch` encosta um dedo;
- `grasp_object` pega um objeto;
- `body_gesture` faz um "wave" pronto.

O princípio continua o mesmo: o agente passa valores com significado, como sliders, e o plugin faz exatamente isso ou
recusa dizendo por quê.

## Decisão
- **Contrato 1.10, `move_arm`:** um lado e uma lista de chaves no tempo. Cada chave tem:
  - `hand`: onde o pulso vai, a partir do ombro, em comprimentos de braço, no referencial do peito: `forward`, `out`
    (para longe do corpo daquele lado) e `up`. Ou `point` (mundo);
  - `elbow`: para onde o cotovelo aponta (`down`, `out`, `back`, `up`, `forward`, `in` ou um vetor). Vale a parte
    perpendicular à linha ombro-pulso. O padrão é para baixo, um pouco para fora e para trás;
  - `palm`: para onde a palma vira (`neutral` = polegar para cima e antebraço sem torção, `down`, `up`, `forward`,
    `back`, `in`, `out`);
  - `wrist_bend_deg` e `wrist_side_deg`;
  - `pass_through`: o braço passa pela chave sem parar.

  Na janela também valem:
  - `in_seconds` e `out_seconds`, para sair da animação e voltar a ela;
  - `after: "hold"`, para manter a última pose.

  Exige a mão calibrada, por causa da palma.
- **Referencial do peito:** a frente, o lado e o cima do personagem acompanham o osso do peito como ele está animado
  naquele instante. Com isso, "mão na frente do peito" continua lá quando o tronco se inclina.
- **Dobradiça de verdade (`HingeArm`).** O resolvedor de duas juntas antigo girava a partir da pose da animação.
  Quando a animação e o alvo eram quase opostos, o braço virava até 91° num quadro, e o antebraço não ficava preso a
  uma dobradiça.
  - Agora a orientação do braço e do antebraço é construída a partir de ombro, cotovelo, pulso e do eixo da dobradiça,
    mantendo a relação de repouso de cada osso com esse eixo.
  - A convenção do eixo é lida da pose de repouso: a dobra dela, ou a frente quando o braço de repouso é reto.
  - A mão recebe a orientação exata.
  - A pronação/supinação fica no osso do antebraço, girando em volta do próprio eixo, como o rádio sobre a ulna. O punho
    fica só com a dobra e a inclinação. Na primeira versão a torção inteira ia para o punho, e a mão girava até 36° por
    quadro em relação ao antebraço.
  - A torção do antebraço é conferida antes de resolver.
- **Arcos.** Entre as chaves, o pulso anda em arco em volta do ombro: a direção é interpolada esfericamente e a
  distância é suavizada.
  - Em linha reta, ele passaria perto do ombro e o cotovelo entraria no tronco; o benchmark mostrou isso.
  - O cotovelo e a orientação da mão usam a mesma suavização: param nas chaves ou passam por elas com
    `pass_through`.
- **Entrada e saída como chaves.** O blend de camada entre a animação e a pose não era controlado: no show, ele
  passava a palma por dentro do corpo. Agora:
  - o começo e o fim da janela são chaves lidas da própria animação (pulso, cotovelo, mão e o rolamento de cada osso
    em volta do próprio eixo);
  - a camada fica em força total na janela inteira e é exatamente a animação nas bordas;
  - nas bordas, a mudança é exatamente zero, sem arredondamento;
  - num braço esticado da animação, o cotovelo é deduzido da dobradiça do próprio osso.
- **Recusas** (`INVALID_PARAMETER`, com `reason`, a chave ou as chaves vizinhas e o tempo), sem gravar nada:
  - por chave:
    - `hand_out_of_reach`;
    - `elbow_overfolded` (mais de 150° de dobra);
    - `elbow_along_arm`;
    - `shoulder_beyond_range` (braço a menos de 35° de apontar reto para trás);
    - `forearm_twisted` (mais de 100° de pronação/supinação a partir do polegar para cima, para aquele cotovelo);
    - `palm_along_forearm`;
  - em qualquer amostra:
    - `arm_into_body`;
    - `too_fast` (mais de 30° num quadro em relação ao osso pai, o mesmo limite e a mesma medida do
      `validate_animation`). Um tronco que dá um tranco na animação carrega o braço junto, e esse salto não é do braço:
      a primeira versão, medida no mundo, culpava o braço pelo tranco do agachamento da IA no show.
- **Corpo, de um jeito que funciona em robô.** Primeiro tentei testar "ponto dentro do corpo" pela normal da face mais
  próxima. Isso falha em malhas mecânicas feitas de muitas peças que se cruzam: acusou o Mimic parado. A regra final:
  - mede a interseção real das superfícies do braço e do antebraço (sem a mão, que pode encostar no corpo) com as do
    resto do corpo;
  - recusa só quando o braço cruza uma parte que a animação original não cruzava naquele quadro;
  - não contam como corpo a clavícula e o que pende dela, nem as peças que seguem o braço por constraint (pistões),
    em cadeia;
  - peças com constraint dentro do braço são ajudantes, não carne.

## Alternativas descartadas
- **Cotovelo por ângulo (`elbow_deg`):** foi a primeira versão. O ângulo é medido a partir de "baixo", e com o braço
  erguido "baixo" vira "trás": +90° apontava o cotovelo para a cabeça. Uma direção no referencial do peito é o que um
  animador diz.
- **Posição da mão por cinemática direta (ângulos de ombro e cotovelo):** o agente teria de saber os eixos de cada rig.
  Onde a mão vai é universal.
- **Corrigir em silêncio uma pose impossível:** o agente pediria uma coisa e receberia outra.

## Consequências
- O agente controla poses e gestos de braço com poucos valores, com arcos e sem estalos, sobre qualquer animação.
- `forearm_twisted` ensina a anatomia na prática. Braço aberto para o lado com a palma para cima pede o cotovelo para
  baixo, não para trás; a mensagem diz o que mudar.
- **Limitações:**
  - os limites (150° de dobra, ±100° de torção, 35° do ombro para trás) são humanos médios;
  - a mão pode atravessar o corpo (não é checada, para poder encostar);
  - o ombro (clavícula) não se move: encolher os ombros continua com `body_gesture`.

## Validação
- `tests/unit/test_armpose.py`:
  - padrões e ordem das chaves;
  - janela;
  - interpolação que para nas chaves e passa por elas;
  - limite de dobra do cotovelo.
- `tests/contracts/test_arm_contracts.py`:
  - exige calibração;
  - pedido ao host e camada;
  - `hold`;
  - chaves ruins nunca chegam ao host;
  - conflito com `point_at`;
  - capacidades.
- `tests/integration_blender/test_arm.py`:
  - pulso, cotovelo e palma onde pedido, medidos na cena;
  - `hold`;
  - nada muda antes da janela;
  - as recusas.
- `scripts/bench_arm.py`: poses do show no Mimic (veja `docs/reports/cycle-013.md`).
