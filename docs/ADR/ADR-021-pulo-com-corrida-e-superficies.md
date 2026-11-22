# ADR-021: pulo com corrida, pulo em superfícies e desvio com vários picos

**Status:** aceito (ciclo 16, M5)

## Contexto
O ADR-020 terminou com três limitações:
- o pulo era só em chão plano;
- não havia pulo com corrida de impulso;
- a curva do desvio tinha um pico só.

## Decisão

### Pulo em superfícies (`jump.ground: "surface"`)
- **Voo com alturas diferentes (`gait.jump_flight`):** o corpo sobe `height` acima da ponta mais alta, entre
  decolagem e pouso. O topo fica a `height + max(0, Δ)` acima da decolagem. O voo dura o tempo de subida mais o de
  descida, √(2·topo/g) + √(2·(topo − Δ)/g), e a velocidade de subida na decolagem é g·√(2·topo/g).
- **Duas passadas de posicionamento:** a altura do pouso só se conhece depois de pôr as pegadas na superfície. Então
  o plugin planeja, posiciona, replaneja com a altura medida e posiciona de novo. Com corrida, faz uma terceira vez
  se a corrida mudou o lugar do pouso.
- **Recusas:**
  - `jump_too_high`: o topo passaria de 0,6 perna acima da decolagem, contando o degrau;
  - `drop_too_deep`: mais de uma perna para baixo;
  - `no_ground_under_foot`, `foot_off_edge` e `slope_too_steep`, como no andar.

### Pulo com corrida (`jump.run_up_steps`)
- **Um só perfil de velocidade para o corpo (`gait.plan_run_jump`):**
  - a velocidade sobe em rampa nas passadas da corrida (só no começo);
  - fica constante no voo, que é balístico;
  - cai a zero em 80% de `settle_seconds` depois do pouso.
- **As pegadas seguem o corpo:** cada pé da corrida pousa 15% da passada à frente do corpo, e os dois pés pousam onde
  o corpo para. A distância do pé do impulso ao pouso depende linearmente da velocidade, então a velocidade cheia é
  exatamente a que dá a `distance` pedida.
- **Tempos:** a corrida segue `footfall_times(run=True)`, com o contato em rampa. O pé do impulso sai depois do seu
  tempo de apoio, o outro pé já está no ar, e os dois pousam juntos depois do voo.
- **Corpo no ar:** a altura segue o arco balístico a partir da altura do corpo na decolagem. A frente e os lados
  seguem o perfil. No ar, o corpo carrega os pés só no voo do pulo; os passos da corrida são passos de corrida.
- **Braços:** balançam como na corrida até o impulso, sobem no voo e descem no pouso.
- **Recusa `jump_too_long`:** a corrida teria de passar de 7,2 pernas/s, a passada mais longa da corrida (2,4
  pernas) a 3 passos/s.
- **Por que não a média dos pés:** a primeira versão usava a média dos pés, e no voo a velocidade caía de 5 para 3,4
  pernas/s. A média fica para trás no impulso, porque o pé de trás ainda está atrás. Isso é impossível no ar.

### Desvio com vários picos
- Cada amostra do balanço tem o menor desvio que a afasta sozinha.
- Lombadas sin(π u^e)² são postas, da maior para a menor, onde uma amostra ainda não está coberta.
- As lombadas se juntam por um máximo suave (potência 6), que nunca fica abaixo de nenhuma delas e não tem quinas.
- A amplitude conjunta cresce até o caminho inteiro ficar livre, e fica o lado (frente, esquerda ou direita) com o
  menor desvio máximo.

### Rolamento do calcanhar limitado pela pele
- **O problema:** com o banco de testes medindo o chão também no plano, o pulo da Miku afundava 8,1 mm a ponta do pé
  no chão, e o andar, 6,9 mm. Não era o agachamento, que dava o mesmo resultado com metade da profundidade. Era o
  rolamento do calcanhar: a ponta do pé da Miku é 51% dedos e 49% pé, e com pele linear metade da rotação do pé a
  empurra para baixo.
- **A decisão (`_roll_limit`):** no início, o plugin calcula, com os pesos de cada vértice do pé, até quantos graus o
  calcanhar pode rolar sem nenhum vértice descer mais que 0,008 perna abaixo da sola. O rolamento fica limitado a
  isso (`report.foot_roll_limit_deg`).
- **O resultado:** a Miku rola até 18,9° e afunda 4,5 mm. O Mimic rola os 30° pedidos e afunda zero.

## Alternativas descartadas
- **Recusar o rolamento que afunda:** o pedido é possível. O que impede é a pele do modelo, e o plugin pode pedir
  menos rolamento sem mudar o resto do passo.
- **Mudar o pivô do rolamento para a ponta da sola:** os dedos, que ficam planos, subiriam ou escorregariam.
- **Pulo com corrida como `run` mais `jump`:** o pulo parado começa agachando e parado. Juntar os dois perderia a
  velocidade da corrida, que é o que dá a distância.

## Consequências
- O agente pode pular para uma caixa, descer de um degrau e saltar correndo, com as mesmas garantias do andar.
- **Limitações:**
  - a corrida de impulso vai reta na direção do pulo, virando o corpo só nas primeiras passadas;
  - não há impulso com um pé só pousando num pé só (o pouso é sempre com os dois).

## Validação
- `tests/unit/test_gait.py`:
  - o pulo para um degrau voa acima da ponta mais alta e pousa na altura;
  - `jump_too_high` e `drop_too_deep`;
  - o pulo com corrida acelera, tem velocidade constante no ar e para sobre os pés;
  - `jump_too_long`.
- `tests/contracts/test_walk_contracts.py`: `run_up_steps` vai ao solver; pulo com corrida sem distância é recusado.
- `tests/integration_blender/test_walk_ground.py`: pulo para uma caixa (altura do pouso, topo, pés e quadril no
  fim), e `jump_too_high` com a caixa.
- `tests/integration_blender/test_walk.py`: pulo com corrida (seis pegadas, os dois pés pousam juntos, distância do
  pé do impulso).
- `scripts/bench_walk.py`: quatro casos novos e os 23 anteriores (veja `docs/reports/cycle-016.md`).
