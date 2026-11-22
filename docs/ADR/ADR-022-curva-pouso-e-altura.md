# ADR-022: corrida de impulso em curva, pouso num pé e altura exata do pulo

**Status:** aceito (ciclo 17, M5)

## Contexto
O ADR-021 terminou com duas limitações:
- a corrida de impulso ia reta na direção do pulo;
- o pouso era sempre com os dois pés.

Os relatórios dos ciclos 15 e 16 também mostravam que o quadril não chegava à altura pedida: de 76% a 95%. Aquilo
era tratado como efeito da decolagem, mas não era.

## Decisão

### Corrida de impulso em curva (`run_up_direction_deg`)
- **A direção desejada:** a corrida começa indo para `run_up_direction_deg` e faz uma curva suave até
  `direction_deg`, terminando no impulso.
- **Para onde o corpo vira:** em cada passada, o corpo vira em direção à direção desejada, no máximo
  `max_turn_per_step_deg` (30) por passada.
- **O caminho segue o corpo.** O caminho do corpo é traçado a partir de para onde ele está virado, e as pegadas ficam
  sobre esse caminho. Na primeira versão, o caminho seguia a direção desejada enquanto os pés seguiam o corpo, que
  vira devagar. Numa partida a −60°, a Miku punha os pés de lado em relação ao caminho, e as canelas se atravessavam
  (`legs_collide` na malha). Quem corre não corre de lado.
- **Recusa `run_up_too_short`:** na hora do impulso, o corpo não estaria virado para a direção do pulo (diferença
  maior que 1°).
- A distância do relatório é em linha reta, do começo ao pouso. O comprimento do caminho vai em `path_length`.

### Pouso num pé (`land_on`)
- `left` ou `right`: esse pé pousa no fim do voo, e o outro desce ao lado 35% de `settle_seconds` depois.
- No ar, o corpo carrega os dois pés, inclusive o que desce depois. A checagem das pegadas compara cada pouso com o
  lugar final do outro pé.
- Vale para o pulo parado e para o pulo com corrida.

### Altura exata do pulo
- **A causa:** o relatório passou a trazer `hips_drop_at_top`, quanto o quadril estava abaixo do arco no meio do voo.
  Na Miku, era 0,01416, e no Mimic, 0,4626. Os dois valores são exatamente 0,02 perna: o agachamento constante do
  andar, que existe para o joelho nunca travar, valia também no ar.
- **A correção:** no voo do pulo, as pernas estão dobradas. O agachamento e a suavização que vem da decolagem
  diminuem com 1 − sin(π u) ao longo do voo e chegam a zero no topo. Só fica o que as pernas realmente precisam.
- **A perna dobra no ar:** o tornozelo é puxado em direção ao quadril até 85% do alcance no meio do voo, medido no
  tornozelo e não no controle de IK. Assim, a pose esticada da decolagem, carregada pelo corpo, não segura o quadril
  embaixo.
- **O resultado:** de 96,7% a 100% da altura pedida nos dez pulos, e `hips_drop_at_top` perto de 0. O critério do
  benchmark subiu de 75% para 95%.

## Alternativas descartadas
- **Aceitar a perda de altura como efeito da decolagem:** os ciclos 15 e 16 fizeram isso. Medir o quadril no topo
  mostrou que a causa era outra e tinha conserto.
- **Corrida em curva com o caminho desejado e os pés virando devagar:** os pés ficam de lado em relação ao caminho e
  as pernas se cruzam.

## Consequências
- O agente pode pedir uma corrida que vem de um lado e salta para outro, e um salto que pousa num pé.
- **Limitações:** o impulso é sempre com um pé, saindo da corrida, ou com os dois, parado.

## Validação
- `tests/unit/test_gait.py`:
  - a corrida em curva começa para o lado, termina virada para o pulo, vira no máximo 30° por passada, e o pulo vai
    reto;
  - `run_up_too_short`;
  - pouso num pé, parado e com corrida.
- `tests/contracts/test_walk_contracts.py`: `run_up_direction_deg` e `land_on` vão ao solver.
- `tests/integration_blender/test_walk.py`: pulo com corrida em curva pousando num pé.
- `scripts/bench_walk.py`: três casos novos e os 27 anteriores, com `jumped_as_high_as_asked` a 95% (veja
  `docs/reports/cycle-017.md`).
