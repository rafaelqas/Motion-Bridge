# ADR-019: pernas cruzadas e corrida (`walk` sem `feet_crossed`, `run`)

**Status:** aceito (ciclo 14, M5)

## Contexto
O plano de limitações do ADR-016 tinha mais duas etapas:
- **pernas cruzadas:** o `walk` recusava qualquer pé que passasse para o lado do outro (`feet_crossed`), inclusive a
  passada de passarela, que é possível;
- **corrida:** com os dois pés no ar, o `walk` recusava (`both_feet_in_air`), e o corpo não tinha fase aérea.

## Decisão

### Pernas cruzadas (contrato 1.11)
- **Sai `feet_crossed`.** Um pé pode pousar do outro lado, na frente do outro.
- **Entra `hip_too_closed`:** o quadril não fecha mais de 30° em direção à linha do meio (limite de adução), medido do
  quadril ao tornozelo no momento do pouso. A posição do quadril vem do movimento do corpo naquele instante. Como o
  corpo vai para o meio dos pés, uma passarela comum fecha só 10° a 20°.
- **Entra `legs_collide`:** em cada amostra, na pose avaliada, canela contra canela e canela contra coxa são cápsulas
  com o raio medido na malha de cada segmento. A colisão é contato real (a soma dos raios). Exceções:
  - nas pernas que já se encostam em repouso, vale metade da distância inicial;
  - sem malha para medir, só segmentos que quase se encontram (um quarto da distância inicial).

  Coxa contra coxa não conta, porque a parte de dentro das coxas roça. Cruzar demais já é pego por `hip_too_closed`.
- **O balanço contorna.** Quando o caminho do pé passaria pelo pé de apoio, ou a perna de baixo (do meio da coxa ao
  tornozelo, com a perna reta como aproximação) passaria pela outra, o pé faz uma curva. A curva pode ser pela frente
  ou por um dos lados, a que precisar de menos desvio, e o desvio é o mínimo para manter as canelas afastadas. Só
  quando nem meia perna de desvio resolve vem `swing_hits_foot`.

### Corrida (operação `run`, contrato 1.11)
- **Os mesmos controles e garantias do `walk`:** destino ou pegadas, chão, contato do pé, cruzar e todas as recusas.
  O que muda:
  - `contact_fraction` (0,4): quanto de cada passo o pé fica no chão. O resto é voo;
  - os padrões de corrida: 2,8 passos/s e passo de 1,4 perna;
  - o passo máximo é de 2,4 pernas (contra 1,6 no andar).
- **Corpo balístico (`gait.bounce_at`):**
  - com os dois pés no ar, o quadril segue z = g (t − a)(b − t)/2. Ele sai e pousa em zero e chega a g·T²/8 no
    meio do voo;
  - num pé só depois de um pouso, o quadril afunda `compress` (0,06 perna) numa senoide.
- **Gravidade escalada pela perna** (a perna conta como 0,85 m). O voo mais longo, que mantém o corpo abaixo de um
  quarto de perna, é então 0,416 s para qualquer tamanho de personagem.
- **O calcanhar sobe dentro do apoio.** O rolamento do calcanhar começa no máximo 60% do tempo que o pé fica no
  chão antes de ele sair. Na corrida, o apoio dura só 0,13 s, e a regra do andar (meio passo) fazia o calcanhar subir
  antes de o pé pousar: o tornozelo ficava 4,8 mm fora do lugar no quadro do pouso.
- **Postura:**
  - o corpo inclina `lean_deg` (8°) para a frente a partir do quadril, entrando e saindo em meio passo;
  - os braços balançam 30°, com os cotovelos dobrados `elbow_bend_deg` (80°).
- **Recusas novas:**
  - `flight_too_long`: o voo levaria o corpo acima de um quarto de perna;
  - `stance_too_short`: o pé ficaria menos de 0,06 s no chão.

## Alternativas descartadas
- **Corrigir em silêncio uma passarela que colide** (abrir os pés): o agente pediria uma coisa e receberia outra.
  O plugin desvia o balanço, que é como o corpo faz, e recusa o que não tem saída.
- **Corrida com gravidade real em metros:** cada cena tem uma escala (a Miku em metros, o Mimic em outra). A
  gravidade proporcional à perna dá o mesmo movimento em qualquer tamanho.
- **Uma operação de pulo separada:** a corrida já tem voo e pouso. Um pulo parado (os dois pés saindo juntos) fica
  para depois.

## Consequências
- **Cruzar:** o andar aceita passarela e passo cruzado, sempre com garantia de que as pernas não se atravessam.
- **Correr:** a corrida reaproveita tudo o que o andar já garante (pés plantados, joelho, dedos planos, chão, cruzar).
- **Limitações:**
  - a curva do balanço tem forma fixa (uma senoide);
  - a checagem das pernas usa cápsulas, não a malha inteira;
  - a corrida parte e para com um passo de fechamento (sem aceleração gradual);
  - não há pulo parado.

## Validação
- `tests/unit/test_gait.py`:
  - a corrida tem voo e o andar recusa;
  - voo longo demais e contato curto demais são recusados;
  - o arco balístico tem a altura certa;
  - o quadril afunda no pouso.
- `tests/contracts/test_walk_contracts.py`:
  - o `run` manda voo, inclinação e gravidade, e dobra os cotovelos;
  - o `walk` continua um andar.
- `tests/integration_blender/test_walk.py`:
  - a passarela cruza os pés e contorna o pé de apoio;
  - `hip_too_closed`;
  - a corrida tem quadros com os dois pés no ar e chega ao destino;
  - `flight_too_long`.
- `scripts/bench_walk.py --op run`: corrida da Miku e do Mimic, passarela dos dois e os casos anteriores (veja
  `docs/reports/cycle-014.md`).
