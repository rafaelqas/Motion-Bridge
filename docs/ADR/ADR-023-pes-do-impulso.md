# ADR-023: com quais pés o pulo sai (`jump.take_off`)

**Status:** aceito (ciclo 18, M5)

## Contexto
Até a 0.17.0, o impulso era sempre com os dois pés no pulo parado e com o pé da última passada no pulo com corrida.
O agente não podia escolher o pé, nem pular parado saindo de um pé só, nem correr e sair com os dois pés.

## Decisão
- **`take_off`:**
  - `auto` (o padrão): os dois pés parado, o pé da última passada com corrida;
  - `left` ou `right`;
  - `both`.
- **Parado, num pé:** o pé livre sai do chão em 30% do agachamento (`FREE_FOOT_LIFT`), e o corpo o carrega até o
  pouso, com a perna dobrando no ar como os outros pés do voo. O pé do impulso sai na decolagem.
- **Com corrida, escolhendo o pé:** a primeira passada é escolhida de modo que a última caia no pé pedido: o mesmo pé
  com um número ímpar de passadas, o outro com um número par.
- **Com corrida, com os dois pés (o passo de junta):**
  - o pé de trás desce ao lado do pé da última passada, na mesma posição relativa, 40% de um passo depois (`GATHER`);
  - os dois ficam no chão por meio passo (`GATHER_STANCE`) e empurram juntos;
  - nesse tempo, o quadril afunda metade de `crouch_depth` e os braços vão para trás e voltam para a frente, como no
    pulo parado;
  - o corpo freia à metade da velocidade da corrida (`GATHER_KEEP`) e voa com ela. A velocidade da corrida é a que
    dá a `distance` do pé do impulso ao pouso, como antes. Com a frenagem, é preciso correr mais rápido para a mesma
    distância, e o limite de 7,2 pernas/s continua valendo.
- **A checagem das pegadas** começa a comparar os pousos depois do passo de junta (`together_from`).

## Alternativas descartadas
- **Corpo sem frear no passo de junta:** o corpo passaria 1,4 perna à frente dos pés durante o apoio duplo, e as
  pernas não alcançariam. Na decolagem com os dois pés, a velocidade vira altura.
- **Escolher o pé do impulso mudando o número de passadas:** o agente pediu um número de passadas. Mudar qual pé
  começa respeita o pedido.

## Consequências
- O agente escolhe o pé do impulso e o do pouso em qualquer combinação, parado ou correndo.
- **Limitações:** o passo de junta tinha tempos fixos (40% e meio passo). Isso foi resolvido no ciclo 19 (contrato
  1.16), com `gather_seconds`, `gather_stance_seconds` e `gather_keep`, e com as recusas `gather_too_fast` (o pé de
  trás balançaria em menos de 0,12 s) e `stance_too_short` (os dois pés ficariam menos de 0,06 s no chão).

## Validação
- `tests/unit/test_gait.py`:
  - pulo parado num pé: o pé livre sai cedo, e os dois pousam juntos;
  - com corrida, o pé pedido é o da última passada, com 3 e com 4 passadas;
  - passo de junta: o outro pé desce ao lado, os dois saem juntos depois dele, e a velocidade no ar é constante.
- `tests/contracts/test_walk_contracts.py`: `take_off` vai ao solver.
- `tests/integration_blender/test_walk.py`: pulo com corrida saindo com os dois pés.
- `scripts/bench_walk.py`: quatro casos novos e os 30 anteriores (veja `docs/reports/cycle-018.md`).
