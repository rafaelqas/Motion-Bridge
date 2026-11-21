# ADR-016 — Pegadas controladas pelo agente (`walk.footfalls`)

**Status:** aceito (ciclo 11, M5)

## Contexto
O `walk` da 0.10.0 recebe uma intenção ("ande 1,5 m", "vá até o ponto") e o plugin decide sozinho onde e quando cada
pé pisa. Isso foge do objetivo do MotionBridge: o agente controla o movimento com poucos valores que têm significado,
como faz com os dedos (curl, spread), e o plugin transforma esses valores em rotações exatas, garantindo que o
resultado é um corpo possível. Para andar, os valores com significado são as pegadas: qual pé, onde ele pousa, para
onde aponta e quando.

## Decisão
- **Contrato 1.8:** `walk.footfalls` é uma lista, na ordem em que os pés pousam. Cada pegada tem:
  - `foot` (`left`/`right`);
  - onde o tornozelo pousa:
    - `at: {forward, left}`, em unidades do mundo, a partir de onde o personagem estava em `start_seconds` (o
      quadril projetado no chão) e da frente que tinha então;
    - ou `point` (mundo; a altura é ignorada, o chão é plano);
  - `turn_deg`, a direção do pé em relação à frente inicial (padrão: como o pé estava);
  - `land_seconds` (padrão: um passo depois da pegada anterior; a primeira, depois de meio passo);
  - `swing_seconds`, o tempo no ar (padrão: 80% de um passo).

  `footfalls` não se combina com `distance`/`direction_deg`/`target`/`turn_deg`/`face`/`lead`/`step_length`/
  `duration_seconds`. Continuam valendo `lift`, `sway`, `crouch`, `foot_roll_deg`, `arm_swing_deg` e
  `steps_per_second`, que dá o ritmo padrão.
- **O agente decide, o plugin garante.** Nada é escolhido pelo agente: as pegadas ficam como foram dadas, e o plugin
  cuida do resto:
  - o pé fica plantado enquanto carrega peso;
  - o corpo segue a média dos pés, suavizada;
  - o quadril desce o que as pernas precisam;
  - o calcanhar sobe antes do pé sair do chão;
  - os braços vão em oposição;
  - o joelho nunca dobra ao contrário.
- **Pegadas impossíveis são recusadas antes de resolver qualquer coisa.** A resposta é `INVALID_PARAMETER`, com
  `reason`, o índice da pegada e o campo (`payload.footfalls[i]`). Nada é gravado.
  - **Tempo** (`gait.footfall_times`, Python puro):
    - `not_in_order`: as pegadas não estão na ordem em que pousam;
    - `lift_before_start`: um pé sai do chão antes de `start_seconds`;
    - `lift_before_landing`: um pé sai antes de ter pousado o passo anterior;
    - `both_feet_in_air`: os dois pés ficam no ar ao mesmo tempo (isso é correr ou pular, não andar);
    - `swing_too_fast`: o pé fica menos de 0,12 s no ar.
  - **Geometria** (`walk_solver._check_footfalls`, medida em cada pouso contra o outro pé e ao longo do balanço):
    - `step_too_long`: mais de 1,6 comprimento de perna entre os tornozelos;
    - `feet_too_close`: os pés ficam a menos da metade da distância que tinham no início;
    - `feet_crossed`: o pé esquerdo passa para a direita do direito;
    - `swing_hits_foot`: no caminho, o pé passa pelo outro;
    - `feet_twisted`: os pés ficam a mais de 90° um do outro.
  - **Na pose avaliada, a cada chave:**
    - `knee_reversed` (SOLVER_FAILED), que já existia;
    - `leg_out_of_reach` (SOLVER_FAILED): uma perna não alcança o pé nem com o quadril baixado. Antes era só um
      aviso, agora é recusa.
- **Um único caminho.** O planejador por intenção (`gait.plan_steps`) agora também produz pegadas como deslocamento
  2D e giro (x, y, giro), e as duas formas passam pelas mesmas verificações e pelo mesmo solver. A resposta de qualquer
  `walk` traz `walk.plan.footfalls` no formato de entrada (`at`, `turn_deg`, `lift_seconds`, `land_seconds`). Assim o
  agente pode planejar com uma intenção, editar uma pegada e reenviar.
- **Rolamento do pé por passo:** o quanto o calcanhar sobe depende de quanto aquele passo avança na direção do pé.
  Nada num passo lateral, num passo para trás ou num giro; o máximo num passo de uma perna ou mais. Antes, era um
  valor só para o andar todo.

## Alternativas descartadas
- **Posição do pé relativa ao passo anterior** ("avance 0,4"): somar passos acumula erro, e o agente perde a noção
  de onde o pé está. A posição absoluta, a partir de onde o personagem estava, é o que um animador marca no chão.
- **Corrigir as pegadas impossíveis em silêncio** (encurtar o passo, afastar os pés): o agente pediria uma coisa e
  receberia outra. A recusa diz o que está errado e onde.
- **Permitir corrida (os dois pés no ar):** está fora deste ciclo. Correr precisa de fase aérea, impacto e outra curva
  de quadril, e merece uma operação própria.

## Consequências
- O agente controla a caminhada nos valores que importam: quantos passos, de que tamanho, com pausas, com o pé virado
  para girar, abrindo a base.
- O modo por intenção continua existindo, montado sobre o mesmo controle.
- **Limitações:**
  - chão plano;
  - o ponto de controle é o tornozelo, e não a ponta ou o meio do pé;
  - sem corrida;
  - pernas cruzadas (andar de passarela) são recusadas mesmo quando seriam possíveis.

## Validação
- `tests/unit/test_gait.py`: pegadas mantidas como foram dadas, sem braços ao pisar no lugar, ritmo padrão e explícito,
  e as cinco recusas de tempo.
- `tests/contracts/test_walk_contracts.py`: `footfalls` repassado ao solver, não misturado com as formas planejadas,
  pegada sem lugar recusada e perna fora de alcance recusada.
- `tests/integration_blender/test_walk.py`:
  - os tornozelos pousam onde foram pedidos;
  - um andar planejado reenviado como `footfalls` dá as mesmas pegadas;
  - `step_too_long`, `feet_crossed`, `feet_too_close`, `feet_twisted` e `both_feet_in_air` são recusados sem gravar
    nada.
- `scripts/bench_walk.py`: a nova verificação `footfalls_where_asked` mede o tornozelo no frame do pouso. São 11
  casos, todos aprovados (veja `docs/reports/cycle-011.md`).
