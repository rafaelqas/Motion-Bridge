# ADR-020: os limites das pernas (desvio adaptativo, malha, corrida que acelera, pulo)

**Status:** aceito (ciclo 15, M5)

## Contexto
O ADR-019 terminou com quatro limitações:
- a curva do desvio do balanço tinha forma fixa (uma senoide com o pico no meio do passo);
- a checagem das pernas usava cápsulas, não a malha inteira;
- a corrida partia e parava sem acelerar nem frear;
- não havia pulo parado.

## Decisão

### Desvio com o pico onde o pé passa
O plugin calcula, em cada amostra do balanço, o menor desvio que afasta essa amostra do pé e da perna de apoio. A
curva é sin(π u^e), com o expoente que põe o pico na amostra que mais precisa (entre 20% e 80% do balanço). A
amplitude é a menor que cobre todas as amostras e é verificada no caminho inteiro. Continua valendo o menor desvio
entre a frente e os dois lados. O relatório traz onde fica cada pico (`swing_bulge_peaks`).

O planejamento do desvio ficou mais próximo da pose real:
- **Joelho dobrado:** a perna é a metade de baixo da coxa e a canela. O joelho sai do triângulo coxa–canela e dobra
  para a frente do pé, em vez de uma reta do quadril ao tornozelo.
- **Pé que balança:** sobe `lift` como no movimento real.
- **Os pés entram na conta** (do tornozelo à bola), contra a perna e o pé do outro lado.

A checagem na malha mostrou por que isso é preciso: na passarela da Miku, o pé direito que balançava afundava 14 mm
na canela esquerda dobrada. A reta não via isso.

### Pernas checadas na malha (`legs_collide`)
- Cada polígono cujos vértices seguem uma só perna pertence à coxa, à canela ou ao pé dessa perna. Os dedos contam
  como pé.
- Em cada amostra em que duas partes chegam perto (as cápsulas indicam onde, agora com os pés), o plugin cruza as
  superfícies das duas pernas, na pose avaliada. Ele mede quanto os vértices dos polígonos que se cruzam ficam
  abaixo da superfície da outra perna.
- Desconta o que já afunda na pose inicial do personagem. A recusa vem quando sobra mais que metade da grossura da
  parte mais fina (`depth`, `max_depth`, `measured_on: "mesh"`).
- Coxa contra coxa não conta: a parte de dentro das coxas roça.
- Sem malha nas pernas, continuam valendo as cápsulas dos ossos (`measured_on: "bones"`).

### Corrida que acelera e freia (`run.ramp_steps`)
- Com `ramp_steps` = 2, as passadas valem 0,5, 0,75, 1 ... 1, 0,75 e 0,5 da passada cheia. O número de passos é o
  menor que cobre a distância.
- O voo de cada passada encolhe na mesma proporção: o contato é 1 − (1 − `contact_fraction`) × peso. Cada pegada
  leva o seu `swing_fraction`, e o passo de fechamento não tem voo.
- A cadência fica a mesma. A velocidade cresce porque a passada cresce.
- A inclinação acompanha a velocidade medida do corpo, e não mais uma rampa de meio passo.
- `ramp_steps: 0` dá a corrida da 1.11. Com `footfalls`, nada muda, porque o agente já diz cada passo.

### Pulo (`jump`)
- **Plano (`gait.plan_jump`):** as duas pegadas pousam no mesmo lugar relativo, na distância, direção e giro
  pedidos. Recusas:
  - `jump_too_high`: acima de 0,6 perna;
  - `jump_too_long`: acima de 3 pernas;
  - `takeoff_too_flat`: num arco de chão a chão, alcance / altura = 4 / tan(ângulo). Abaixo de 20° de decolagem, a
    distância precisaria de corrida.
- **Tempo (`gait.jump_schedule`):** o voo dura √(8h/g), com a gravidade escalada pela perna, como na corrida.
- **Corpo:**
  - o quadril afunda `crouch_depth` numa senoide durante `load_seconds` e volta subindo na decolagem;
  - no ar, arco balístico;
  - no pouso, afunda de novo durante `settle_seconds`;
  - na horizontal, acelera nos últimos 0,2 s do empurrão, vai com velocidade constante no ar e freia depois do
    pouso.
- **Pés no ar:** o corpo carrega os pés, que giram com ele. Na primeira versão, os pés iam em linha reta até a
  posição girada, e num giro de 180° um pé atravessava o outro, o que a checagem na malha recusou. Os pés sobem
  `tuck` além do corpo.
- **Braços:** vão para trás enquanto o quadril afunda, vêm para a frente na decolagem e descem no pouso.
- **Checagem das pegadas:** a pegada de cada pé é comparada com a pegada do outro, porque os dois pousam juntos. Não
  há passada nem balanço passando por um pé parado.

## Alternativas descartadas
- **Pulo como pegadas da corrida com o mesmo tempo de pouso:** a ordem das pegadas e o voo entre elas pertencem à
  corrida. O pulo tem carga, voo e pouso próprios.
- **Só a malha, sem cápsulas:** medir a malha em todo quadro custa caro. As cápsulas apontam os quadros em que as
  pernas chegam perto, e só esses vão para a malha.
- **Aceleração variando a cadência:** mudar a cadência também mudaria o tempo de cada pegada, que o agente lê de
  volta. Variar a passada e o voo mantém o ritmo.

## Consequências
- O desvio do balanço é menor e cai onde o obstáculo está.
- `legs_collide` passa a valer para os pés e a deixar passar o que só encosta, medido no personagem de verdade.
- A corrida planejada sai do parado e para. As pegadas e os tempos da resposta mudam em relação à 1.11, a menos que
  se use `ramp_steps: 0`.
- **Limitações:**
  - o pulo é só em chão plano;
  - não há pulo com corrida de impulso;
  - a curva do desvio tem um pico só.

## Validação
- `tests/unit/test_gait.py`:
  - a corrida com rampa tem passadas e voos que crescem e encolhem;
  - o pulo sai e pousa junto, chega à altura pedida e tem velocidade constante no ar;
  - as três recusas do pulo.
- `tests/contracts/test_walk_contracts.py`:
  - `ramp_steps` vai ao solver (2 por padrão);
  - o `jump` manda a configuração e balança os braços.
- `tests/integration_blender/test_walk.py`:
  - o pulo tem quadros com os dois pés no ar, sobe e chega;
  - `jump_too_high` e `takeoff_too_flat`.
- `scripts/bench_walk.py --op jump`: os três pulos e os 20 casos anteriores (veja `docs/reports/cycle-015.md`).
