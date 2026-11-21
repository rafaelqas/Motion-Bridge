# ADR-011 — Olhar para um alvo (`look_at`)

**Status:** aceito (ciclo 6, primeira operação de corpo do M5)

## Contexto
É o primeiro passo para o MotionBridge animar o corpo, e não só as mãos. Um personagem que olha para o que
pega, para quem fala ou para a câmera muda muito a cena. Para o agente, isso é difícil de fazer à mão: é
preciso saber quais ossos formam o pescoço, para onde o rosto aponta, quanto cada osso pode girar e acompanhar
um alvo em movimento. E quase sempre a cabeça já tem animação própria.

## Decisão
- **Operação nova, contrato 1.3:** `look_at` com `target` (`{object}`, `{object, bone}`, `{point}` ou
  `{camera: true}`), `start_seconds` e `duration_seconds`. Opcionais:
  - `ease_in_seconds` e `ease_out_seconds` (0,3);
  - `use_eyes`;
  - `head_share` (0,6);
  - `limits_deg` (pescoço 30, cabeça 45, olhos 30);
  - `sample_step_frames` (1);
  - `forward`;
  - `bones`.
- **Sem calibração da mão:** a cadeia é encontrada pelos nomes, e a direção do rosto vem dos olhos.
  - Nomes reconhecidos: `neck*`, `head` (incluindo `mixamorig:Head`, `J_Bip_C_Head` e Rigify sem
    `ORG-`/`DEF-`/`MCH-`) e olhos com lado, sem pálpebra, órbita nem sobrancelha.
  - Direção do rosto: dos olhos em relação à cabeça; sem olhos, -Y. A resposta diz a origem e a confiança.
  - `bones` e `forward` corrigem o que a detecção não acertar.
- **Divisão da virada:** cada osso do pescoço gira uma parte, a cabeça gira `head_share` do total e cada parte
  tem limite. O que sobra vai para os olhos, cada um mirando separadamente (com paralaxe).
- **Camada, não chaves:** o resultado é um registro de alcance em camada (`kind: "look"`, `side: "head"`), o
  mesmo mecanismo do braço da pegada ([ADR-010](ADR-010-pegada-sobre-animacao.md)).
  - Por osso: `D = M⁻¹ · Rc⁻¹ · R · Rc · M`.
  - Identidade nas pontas, com entrada e saída suaves. A animação da cabeça nunca é editada.
  - Plano, prévia, captura, commit, validação, remoção e conflito vêm de graça: dois olhares sobrepostos
    são `CHANNEL_CONFLICT`.
- **Alvo em movimento:** uma chave por frame (padrão), cada uma resolvida na cena avaliada naquele instante.
  Isso inclui o corpo animado, o alvo animado e um objeto preso à mão pela pegada.
- **Cada chave é verificada:** os deltas são aplicados por um instante, a cena é reavaliada e o olhar é
  medido contra o alvo como ele está então.
  - Se o alvo se move junto com a cabeça (um chapéu ainda nela), a chave fica neutra e é relatada
    (`target_follows_head_ranges`, aviso `LOOK_TARGET_ON_HEAD`).
  - O olhar só começa a entrar depois que o alvo sai da cabeça, com peso 0 na primeira chave livre. Assim, a
    interpolação entre chaves também não move a cabeça nem o que está nela.
- **Honestidade nos limites:** `max_aim_error_deg` e `clamped_keys` dizem onde o alvo passou dos limites, com o
  aviso `LOOK_LIMITED`. O olhar para no limite e nunca torce o pescoço além dele.

## Alternativas descartadas
- **Damped Track / Track To do Blender na cabeça:** não divide a virada entre pescoço e olhos, não tem limites
  por parte e não mostra nada que o agente possa verificar antes. Além disso, o resultado dependeria da pilha de
  constraints do animador.
- **Calcular uma vez e deixar o Blender interpolar entre chaves espaçadas:** medido no show do Mimic, chaves a
  cada 2 frames deixaram até 8° de erro entre as chaves com o chapéu em movimento rápido. Por isso o padrão é 1
  frame (1,4 s de solução para 2,4 s de cena).
- **Exigir o perfil da mão:** uma operação de corpo não deve depender de calibrar os dedos. Commit, prévia e
  validação aceitam um perfil "só corpo" quando não há clipe de dedo envolvido.

## Consequências
- Operações em camada da mesma personagem interagem: um olhar gravado depois de uma pegada é resolvido sobre a
  pegada, inclusive o objeto na mão. O contrário não é automático. Uma pegada resolvida antes de um olhar que
  gira a cabeça enquanto o objeto ainda está nela precisaria ser refeita. O olhar evita esse caso por
  construção, porque nunca gira a cabeça enquanto o alvo está nela, mas outro alvo poderia.
- A detecção por nome cobre os padrões testados: rig A, Mixamo, o Mimic e nomes VRM. Rigs com nomes
  arbitrários precisam de `bones`.

## Validação
- `tests/unit/test_look.py`: detecção (fixture, Mixamo, Mimic, VRM, sobrescritas), pesos, inclusive a espera
  pelo alvo sair da cabeça, e o registro com identidade nas pontas.
- `tests/contracts/test_look_contracts.py`: plano sem calibração, commit, validação, remoção, conflito,
  prévia composta e formas de alvo inválidas.
- `tests/integration_blender/test_look.py`: mira medida na pose avaliada, inalterado fora da janela, alvo
  em movimento sobre um pescoço animado com as chaves intactas e alvo além dos limites relatado.
- `scripts/bench_look.py` no show do Mimic, depois da pegada: veja `docs/reports/cycle-006.md`.
