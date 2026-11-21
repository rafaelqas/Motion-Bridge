# ADR-010 — Pegada sobre um corpo e um objeto já animados

**Status:** aceito (ciclo 5, continua o M5)

## Contexto
O `grasp_object` 0.4.0 recusava (`CHANNEL_CONFLICT`) dois casos:
- um braço com animação própria;
- um objeto com animação ou constraints próprios.

Numa cena de produção esses são os casos comuns. O `mimic_show.blend` do mantenedor tem os dois:
- o corpo tem chaves em todos os ossos do braço;
- o chapéu tem quatro Child Of (cabeça → `prop_r` → voo → cabeça), com a influência animada.

No frame 32 o show troca o chapéu da cabeça para o osso `prop_r`, e o chapéu salta 4,6 unidades para dentro da mão,
inclinado e atravessando os dedos.

Gravar chaves no braço não resolve:
- sobrescreveria o trabalho do animador, o que o MotionBridge nunca faz;
- a Action ativa é avaliada por cima das faixas NLA, então as chaves do MotionBridge nem apareceriam.

## Decisão

### Braço: camada de deltas (`arm_mode: "layer"`)
- Se a cadeia do braço tem animação que não é do MotionBridge, o registro de alcance guarda **deltas**, não
  rotações absolutas. São identidade no início do alcance e no fim da volta e, na pegada,
  `delta = animação(t_pegada)⁻¹ · pose_resolvida`. Fora da janela, o braço é exatamente o original.
- Cada osso da cadeia recebe um constraint **Action** `MB_reach` no fim da pilha, com mix *After Original (Full)*:
  `local = animação · delta`. Conferido no Blender 5.3 com erro de 0°.
- Os deltas ficam numa Action do MotionBridge (`MB_reach_<armature>`). O tempo de avaliação segue o frame da cena
  por um driver de expressão simples (`min(1, max(0, (frame - a) / b))`), que roda sem executar Python.
- A escolha é automática (`keys` quando o braço está livre, `layer` quando não está) e aparece em
  `grasp.arm_mode` e `layered_over`. Nenhuma chave original é tocada.

### Objeto: hold sobreposto (`attach.mode: "overlay"`)
- Um objeto com animação ou constraints próprios não é editado. Ele ganha:
  - um empty `MB_hold_<objeto>`, filho do osso da mão;
  - um **Copy Transforms** `MB_attach_hold` no fim da pilha, ligado a esse empty, com a influência dada por um
    driver: 1 da pegada até a soltura, 0 fora disso.
- **Frame de referência:** se a animação do próprio objeto muda no frame da pegada (a troca do animador), o
  objeto é lido um frame antes, onde a mão precisa encontrá-lo. O solver usa essa pose, e o empty é colocado
  nela, então não há salto.
- **Soltura:** é a primeira chave depois da pegada em que alguma curva do objeto muda de valor. Uma troca rápida
  (até 1 frame) solta no fim dela, e uma mudança lenta solta no começo. No show isso é o frame 400, quando o
  chapéu sai voando. Depois da soltura, a pilha do animador volta a valer como antes.

### Solver
- Ao resolver, ele silencia as camadas e os holds do próprio MotionBridge, para não medir uma pegada sobre a outra.
- Lê o corpo animado no frame da pegada e o objeto no frame de referência.

### Dedos
Os clips do MotionBridge já gravados no caminho (no show, a "pegada falsa" `r_abre_aba` + `r_agarra`) continuam
sendo conflito. O agente escolhe `on_conflict: "replace_owned"`. A validação do plano passa a assumir a
política pedida no planejamento e informa `scope.assumes_replaced`.

## Alternativas descartadas
- **Chaves no braço em outra faixa NLA:** a Action ativa do corpo é avaliada por cima e as esconde.
- **Mexer na influência dos Child Of do animador ou na sua Action:** edita dados do usuário.
- **Constraint IK com influência animada:** o resultado depende do solver do Blender e não é igual ao que o
  MotionBridge verificou na malha. Os deltas reproduzem exatamente a pose resolvida.
- **Child Of extra no fim da pilha do objeto:** ele multiplica sobre o resultado anterior, que já salta. O Copy
  Transforms de um empty preso à mão substitui o resultado sem depender dele.

## Consequências
- A pegada funciona sobre animação de terceiros sem alterar nenhuma chave nem constraint do animador. O
  benchmark compara uma impressão digital de 173 itens antes e depois.
- Novos dados do MotionBridge na cena: constraints `MB_reach` nos ossos do braço, uma Action `MB_reach_*`, drivers
  de `eval_time` e, por objeto segurado, um empty `MB_hold_*`, um constraint e um driver. `remove_animation`
  remove tudo.
- A prévia de um registro em camada lê a animação do braço no instante pedido. A prévia ao vivo lê a pose que a
  cena acabou de avaliar. `capture_frame` com `plan_id` leva a cena para aquele instante antes da imagem.
- Ao revisar o show apareceu uma falha antiga do planejador de chaves: limites a menos de 0,01 frame viravam duas
  chaves, e o Blender guarda só uma, com a interpolação errada. Agora eles viram uma chave só, e o formato da
  curva tolera essa junção.

## Validação
- `tests/contracts/test_grasp_contracts.py`: braço animado vira camada, delta composto igual à pose resolvida,
  commit sem chaves de braço, validação e remoção da camada, prévia composta.
- `tests/integration_blender/test_grasp.py`: braço animado (chaves intactas, braço igual fora da janela,
  validação do braço) e objeto animado (overlay, sem salto, solto na hora certa, chaves intactas, remoção limpa).
- `tests/unit/test_timeline.py`: clipes que quase se tocam viram uma chave só, com fidelidade abaixo de 2,5°.
- `scripts/bench_grasp.py` no `mimic_show.blend`: todas as verificações aprovadas (veja `docs/reports/cycle-005.md`).
