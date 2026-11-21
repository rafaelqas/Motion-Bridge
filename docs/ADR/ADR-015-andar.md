# ADR-015 — Andar com os pés plantados (`walk`)

**Status:** aceito (ciclo 10, M5)

## Contexto
Um ciclo de caminhada é das tarefas mais difíceis de animar à mão: cada pé precisa ficar parado enquanto carrega o
peso, o quadril sobe e desce conforme as pernas, o corpo balança sobre o pé de apoio, os braços vão em oposição e
nada pode escorregar. Um agente quer pedir isso por intenção ("ande 1,5 m", "vá até a cadeira", "dê dois passos para
o lado", "vire para a direita"), sobre qualquer animação que já exista.

## Decisão
- **Uma operação, contrato 1.7:** `walk` com `start_seconds` e uma destas formas:
  - `distance` + `direction_deg` (relativo à frente do personagem);
  - `target` (`object`, `object`+`bone` ou `point`) + `stop_distance`;
  - só `turn_deg` (virar no lugar).
  Ajustes: `face` (`travel` vira para onde anda, `keep` mantém a frente), `step_length` (em comprimentos de perna,
  0,8), `steps_per_second` (1,8) ou `duration_seconds`, `lift`, `sway`, `crouch`, `foot_roll_deg`, `arm_swing_deg`,
  `max_turn_per_step_deg` e `lead`.
- **O plano dos passos é Python puro** (`core/motionbridge_core/gait.py`, testado sem Blender):
  - **Pegadas:** no padrão `walk` os pés alternam e um passo final fecha os pés lado a lado. No padrão `side`
    (passo lateral com a frente mantida), o pé do lado da direção sai e o outro fecha sem cruzar.
  - **Giro:** é distribuído nos primeiros passos, no máximo 45° por passo.
  - **Tempo:** meio passo para transferir o peso, um passo a cada `1/steps_per_second` (o pé fica no ar em 80% do
    tempo do passo) e meio passo no fim para o corpo assentar.
  - **Corpo:** o tronco segue a média dos pés, suavizada ao longo de um passo (começa e para devagar), e balança
    sobre o pé de apoio. Os braços acompanham a perna do lado oposto.
- **O solver no Blender** (`adapter/walk_solver.py`) transforma o plano em poses, como camada sobre a animação
  (ADR-010):
  - **Deslocamento:** `C(s, giro)` vai para o osso `root` quando há um acima do quadril. O personagem termina onde
    andou e continua lá; sem `root`, o quadril leva o deslocamento.
  - **Pés:** cada pegada é a pose animada do pé no momento em que ele pousa, levada por `C` daquele passo. Entre
    pegadas o pé desliza com smoothstep e sobe em seno.
  - **Rolamento do pé:** no último meio passo antes de levantar, o calcanhar sobe girando em torno da ponta do pé
    (osso `ball`/`toe` ou a ponta do osso do pé).
  - **Pernas FK:** são resolvidas com o solver de dois ossos. A direção em que o joelho dobra vem do plano em que a
    própria perna dobra na animação, levado junto com o corpo. Quando a perna está reta e esse plano não existe, vem
    da frente do pé (`adapter/limb.py`). Nunca vem da posição do joelho em relação à linha nova quadril→pé: quando o
    pé avança, essa linha inclina e o joelho de uma perna reta fica "atrás" dela, e o joelho dobrava para trás.
  - **Joelho invertido é recusado:** em cada chave, aplicada por um instante, o joelho precisa dobrar para o mesmo
    lado que dobra neste rig (lido no início: para a frente do pé numa pessoa, para trás numa perna digitígrada). Se
    dobrar para o outro lado, a operação falha com `SOLVER_FAILED` (`reason: knee_reversed`) e nada é gravado. O
    `move_hips` usa a mesma regra.
  - **Pernas que o rig planta com IK:** o alvo do IK é movido e o pole acompanha o corpo. Sem pole, o IK do Blender parte da
    rotação atual dos ossos: a coxa e a canela recebem um ponto de partida dobrado para a frente.
  - **Altura do quadril:** em cada chave, o quadril desce exatamente o que as pernas precisam para alcançar os pés,
    mais um pequeno agachamento. A curva é suavizada sem nunca ficar acima do necessário, e é daí que sai o sobe e
    desce natural da caminhada. A folga de alcance parte de quanto a própria animação já estica a perna.
  - **Braços:** balançam em torno do eixo esquerdo do personagem (o mesmo solver do `move_torso`). Um braço que
    outra operação já usa na mesma janela não balança, e o motivo é informado.
  - **Verificação:** cada chave é aplicada por um instante e os pés medidos na pose avaliada. Numa perna IK, conta
    só o quanto a canela deixa de alcançar o pé além do que o rig já deixa na própria animação.
- **Conflitos:** o deslocamento continua valendo depois do andar (`hold_bones`). Os conflitos agora consideram também
  os ossos em comum (`reach_conflicts`):
  - uma operação no quadril depois do andar é `CHANNEL_CONFLICT`, porque desfaria o deslocamento;
  - antes do andar, ela é aceita;
  - os braços voltam ao fim do andar e ficam livres depois.

## Alternativas descartadas
- **Mover o objeto da armature:** isso editaria a animação do objeto (ou criaria uma), fora do sistema de camadas.
  Pela regra, a animação do usuário nunca é editada.
- **Ciclo de caminhada pronto (clipe):** não respeita as proporções de cada rig, não chega num alvo exato e não se
  soma à animação existente.
- **Altura do quadril por uma senoide fixa:** com passos longos a perna estica demais e o pé escorrega. A altura
  calculada pelo alcance garante que a perna sempre chegue.

## Consequências
- Um agente pede "ande até o ponto (1,2; −1,2) e pare a 0,3" num comando só, e o personagem vira, anda e para.
- **Limitações:**
  - sem batida de calcanhar (`heel strike`);
  - caminho reto: curvas viram vários comandos;
  - o terreno é plano: os pés ficam na altura da animação.

## Validação
- `tests/unit/test_gait.py`: alternância, passadas, passo lateral sem cruzar, giro, virar no lugar, tempo, corpo que
  nunca volta, pé no ar só no balanço, balanço para o pé de apoio e braços em oposição (invertidos ao andar de
  costas).
- `tests/contracts/test_walk_contracts.py`: `root`, braços, sem braços, conflito do quadril depois e não antes, sem
  `root`, nada a fazer e alvo/giro repassados.
- `tests/integration_blender/test_walk.py`: pés plantados, chegada, permanência e nada mudado antes; `root` com
  perna IK; virar 90°; conflito.
- `scripts/bench_walk.py`: 7 casos na Miku (FK) e no Mimic (IK, também sobre o show), todos aprovados (veja
  `docs/reports/cycle-010.md`).
