# ADR-002 — Actions com slots/layers e posse explícita

**Status:** aceito (ciclo 1)

## Contexto
Blender 4.4 introduziu Actions em camadas com slots; o 5.0 removeu `Action.fcurves`. O plano proíbe sobrescrever
animação alheia e exige Actions editáveis, persistentes e reproduzíveis sem a extensão.

## Decisão
- Usar **somente** a API em camadas: `slots.new` → `layers.new` → `strips.new('KEYFRAME')` → `channelbag(slot, ensure=True)`
  → `fcurves.new/find`. Isolada em `adapter/compat.py`.
- Uma Action por personagem (`MB_<objeto>`), com `use_fake_user` e propriedades `motionbridge_owned`,
  `motionbridge_character`, `motionbridge_slot`, `motionbridge_state` (JSON com clips, canais próprios, digests,
  mapeamento de tempo, versões).
- Colocação `auto`: Action ativa quando o slot ativo está livre; senão faixa na trilha NLA `MB_hands` (extrapolação
  HOLD, REPLACE), deixando a Action do animador como ativa. `NlaStrip` não aceita ID properties, então a posse é
  identificada pela Action e pelo prefixo da trilha.
- Antes de escrever: qualquer F-curve alheia (Action ativa, faixas NLA, drivers) nos mesmos `data_path` →
  `CHANNEL_CONFLICT` e nada é escrito.
- Só as F-curves listadas em `owned_channels` são reescritas ou removidas; keys humanas adicionadas na mesma Action
  são preservadas, e a Action deixa de ser marcada como própria se sobrarem só elas.

## Consequências
- Não há caminhos legados. A API existe desde o 4.4, mas a versão suportada é só a 5.3, a única testada
  (ver `docs/installation.md`).
- Quando já existe Action ativa, as keys do MotionBridge ficam no NLA (editáveis em tweak mode), o que é menos
  imediato para o animador, mas preserva o trabalho dele.

## Validação
`test_commit.py` (slot atribuído, 60 F-curves, persistência, reprodução sem a extensão), `test_preservation.py`
(Action alheia intacta por hash, coexistência via NLA, conflito bloqueia escrita).
