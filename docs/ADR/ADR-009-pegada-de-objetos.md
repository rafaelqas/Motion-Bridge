# ADR-009 — Pegada de objetos (`grasp_object`)

**Status:** aceito (ciclo 4, adianta parte do M5)

## Contexto
O teste de fogo proposto pelo mantenedor foi o Mimic tirar o próprio chapéu segurando pela aba. O laboratório
(`docs/reports/grasp-lab-mimic.md`) mostrou dois pontos:
- os gestos fixos (`grip`, `pinch`) não conhecem o objeto e atravessam a malha;
- com o braço no lugar errado, nenhuma curvatura dos dedos alcança a aba.

Logo, a pegada precisa decidir onde a mão fica e medir o contato na malha real.

## Decisão
- **Operação nova, contrato 1.2:** `grasp_object` com `object`, `side`, `grasp_seconds` e tempos de aproximação,
  fechamento, espera e volta. Comandos 1.0 e 1.1 continuam válidos.
- **Divisão de papéis:** o core decide a operação (clips, registros de braço, conflitos, gravação, remoção) e não vê
  malha nenhuma. A geometria fica no adaptador do Blender (`adapter/grasp_solver.py`), atrás de
  `SceneBackend.solve_grasp`. Hosts sem malha respondem `SOLVER_FAILED`.
- **Modelo da mão:** os vértices dos dedos e da palma são deformados por skinning linear a partir das rotações do
  próprio MotionBridge, expressos no referencial do osso da mão. Assim, um conjunto de varreduras de curvatura serve
  para todas as posições candidatas do objeto. Conferido contra a malha avaliada do Blender: erro de 0.
- **Candidatos:** são pontos finos do objeto (espessura menor que ~45 % da abertura da mão), preferindo a borda
  mais externa. O ponto é colocado no ponto de pinça, com a normal ao longo do eixo em que polegar e indicador se
  fecham (velocidade relativa na hora do contato) e o volume do objeto para fora da palma. Variações: lado, giro de
  ±25° e profundidade.
- **Critérios de aceite de um candidato:**
  - o braço alcança;
  - a palma fica fora do objeto e do corpo;
  - o indicador e o polegar encostam em lados opostos da parte segurada, medindo o lado pela normal da própria
    parte, não pela normal da face mais próxima;
  - nenhum dedo toca ou cruza o corpo (o corpo é a malha deformada menos o braço que pega).
- **Contato:** cada dedo fecha até tocar (margem de 1,2 % do comprimento do dedo) ou até cruzar a superfície entre
  dois passos, testado com raios, porque cascas finas como a aba são cruzadas e não penetradas. Depois disso, há um
  refinamento por bissecção com todos os vértices.
- **Braço:** dois ossos analíticos mais o pulso, no plano do cotovelo atual. A pose é gravada como chaves de
  rotação na Action do MotionBridge: início, pegada, espera e volta, com Bézier auto-clamped. Braço com animação
  própria gera `CHANNEL_CONFLICT`, porque nada é sobrescrito.
- **Dedos:** dois clips na mesma operação. O primeiro é a pré-forma durante a aproximação (polegar em oposição,
  metade da curvatura); o segundo é o contato em `close_seconds`. Isso mantém a continuidade abaixo de 30° por frame.
- **Objeto preso à mão:** reversível. O parentesco original vai para uma propriedade do objeto e é trocado por dois
  Child Of (`MB_attach_from` e `MB_attach_hand`). A influência troca no frame da pegada, numa Action própria, sem
  salto. Remover a operação restaura tudo. Objeto com animação ou constraints próprias gera `CHANNEL_CONFLICT`.
- **Verificação:** a solução é aplicada por um instante e medida na malha avaliada (deformada) antes de responder.
  O relatório vai junto da resposta.

## Alternativas descartadas
- **Gestos com curvatura fixa:** atravessam o objeto (medido: até 2/3 do raio de um cilindro).
- **Constraint IK do Blender para o braço:** teria duas fontes de verdade, uma na prévia e outra na gravação, além de
  dependência circular com o objeto preso à mão.
- **Avaliar a malha inteira do Blender a cada passo:** 55 ms por passo, contra poucos ms do modelo no espaço da mão.

## Consequências
- Tipos de pegada: só `pinch` (borda fina). Pegada de força (`power`, um cabo na palma) fica para depois.
- O braço só pode estar parado ou livre de chaves no intervalo da pegada. Camadas sobre a animação do corpo ficam
  para depois. *Atualização (0.5.0):* resolvido pelo [ADR-010](ADR-010-pegada-sobre-animacao.md), que adiciona a
  camada de deltas no braço e o hold sobreposto para objetos animados.
- O tempo de solução é de 5 a 7 s no Mimic (64 mil vértices).

## Validação
- `tests/contracts/test_grasp_contracts.py`: 9 testes de contrato, com solver simulado.
- `tests/integration_blender/test_grasp.py`: 5 testes no Blender (disco fino no rig A).
- `scripts/bench_grasp.py`: benchmark do chapéu do Mimic, com todas as verificações aprovadas.
