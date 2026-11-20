# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões seguem SemVer.
O contrato JSON tem versão própria (`schema_version` 1.1; comandos 1.0 continuam válidos).

## [0.4.0] — 2026-11-20 (ciclo 4: pegar objetos)

### Adicionado
- `grasp_object` (contrato 1.2): o braço leva a mão até uma borda fina do objeto. Cada dedo fecha até tocar a malha,
  com o polegar do lado oposto e sem atravessar o corpo, e o objeto passa a seguir a mão sem salto, de forma
  reversível. O relatório traz o contato de cada dedo medido na malha deformada. Ferramenta MCP
  `motionbridge_grasp_object`. Veja o [ADR-009](docs/ADR/ADR-009-pegada-de-objetos.md).
- Benchmark `scripts/bench_grasp.py` (o Mimic tira o chapéu pela aba, com todas as verificações aprovadas) e testes
  de pegada no contrato (9) e no Blender (5).
- `validate_animation` confere as chaves do braço; `inspect_animation` e `list_characters` mostram as pegadas.

### Corrigido
- Captura de imagem: câmeras ligadas a marcadores da timeline e o compositor da cena deixavam todas as vistas iguais.
  Agora são desligados durante a captura, que também corta o que fica à frente da mão.

### Alterado
- Versões: plugin 0.4.0, motor 0.3.0 (commits antigos são regravados na próxima gravação), contrato 1.2, estado 1.2.

### Corrigido (interface e MCP, antes da pegada)
- Calibração pela interface: depois do *Analyze Rig*, o painel *Character* continuava mostrando "Needs Calibration"
  com o mesmo botão, e o *Confirm Mapping* ficava no painel *Rig Mapping*, que começa fechado. Quem testava ficava
  repetindo a análise sem nunca salvar (visto no teste manual com a Miku). Agora o painel mostra "Step 2 of 2" com o
  botão **Save Calibration**, e o painel *Hands* avisa que os sliders não fazem nada antes da calibração.
- `propose_rig_profile` devolve `next_step`, deixando explícito para o agente que a proposta é um rascunho e que o
  próximo passo é `calibrate_rig`.

### Alterado (atritos do teste real de agente, MB-005)
- MCP: `plan_animation`, `commit_animation`, `animate_gesture` e `set_semantic_pose` devolvem um resumo por clip
  (3,3 vezes menor no plano do teste de ponta a ponta). `verbose: true` devolve a resposta completa. O contrato JSON do motor
  não mudou.
- MCP: `capture_frame` aceita `plan_id` + `seconds` e mostra um plano não gravado numa chamada só, restaurando a pose.
  A resposta traz `source` (`plan`, `preview` ou `scene`). Com uma prévia ativa, o `frame` deixa de ser informado
  como o frame da cena, e pedir um `frame`/`seconds` é recusado, porque a imagem misturaria a prévia com a timeline.
- `list_characters` traz `profile_review`, com os controles de confiança baixa do perfil salvo.

## [0.3.0] — 2026-11-19 (ciclo 3: M4, ponte para agentes)

O plano numera o M4 como 0.4.0. Ele veio antes do M3 (rosto) por decisão do roteiro, e a versão segue SemVer.

### Adicionado
- Agent Bridge no Blender (painel *Agent Bridge*): só em 127.0.0.1, token por sessão, fila na thread principal,
  timeout, limites e log de auditoria; desligada por padrão. Permissão `network` declarada no manifesto.
- Servidor MCP `mcp_server/motionbridge_mcp.py` (stdio, só biblioteca padrão), com 16 ferramentas geradas dos schemas
  1.1, inclusive `motionbridge_capture_frame`, que devolve a imagem da mão.
- `scripts/bridge_host.py` (ponte em Blender sem janela) e `scripts/e2e_mcp.py` (C7 ponta a ponta, 21 verificações).
- Prévias: escala de câmera automática e `--gestures`/`--side`.

### Corrigido
- Nomes anatômicos VRM/Unity (`index_proximal`, `little_distal`, `thumbMetacarpal`) contam como numeração e deixam
  de baixar a confiança (achado no teste com um personagem GLB real).

## [0.2.0] — 2026-11-19 (ciclo 2: M2)

### Adicionado
- Controles 1.1: `spread` por dedo, `thumb_opposition` e `relax` por mão, em `set_semantic_pose` e nos sliders.
- Calibração 1.1: eixo/sinal de spread por geometria, oposição do polegar escolhida por cinemática direta
  (`kinematics.py`) e ajuste de contato polegar–indicador por rig (`contacts.thumb_index`).
- Gestos `relaxed`, `spread`, `pinch`, `ok`, `peace`, `grip` e as sequências `count` e `wave_fingers` (várias
  batidas numa operação só).
- Políticas `on_conflict: "blend"` (camada com `blend_weight`) e `"schedule_after"`; timeline em camadas.
- Rigs de controle: cadeias pelo ancestral do mesmo grupo, preferência por custom shapes, constraints/drivers que
  reescrevem rotação marcados; fixture Rigify (`assets/rig_fixture_c.blend`).
- Migração de perfis 1.0 → 1.1 (`calibrate_rig` `mode: "extend_saved"`, botão *Add Spread & Opposition*) com backup.
- UI: sliders de spread/oposição/relax, dez presets, parâmetros de count/wave, *On Overlap*, assistente de mapeamento
  (próximo dedo a revisar, conta-gotas por junta, Test Spread), Timeline agrupada por operação.
- Testes: 77 unitários, 37 de contrato, 35 de integração no Blender (inclui Rigify e migração), 22 passos de UI.

### Alterado
- Gestos de pose definem a mão inteira (spread, oposição e relax em 0), então o hash de `open_hand`/`fist`/`point`/
  `thumbs_up` mudou: reenviar um comando 0.1.0 com o mesmo `operation_id` pede `replace_owned`.
- O fingerprint usa constante própria; perfis 0.1.0 continuam reconhecidos.
- `inspect_rig` expõe `custom_shape`, `driven` e `visible` por osso.

### Limitações conhecidas
- Contato medido nos ossos, não na malha; oposição com confiança `medium`. Auto-Rig Pro não testado.
- Sobreposições com `blend` e janelas de relax/stagger diferentes geram mais chaves (refino por frame).

## [0.1.0] — 2026-11-19 (ciclo 1: M0 e M1)

### Adicionado
- Core Python puro `motionbridge_core` (sem `bpy`): validador JSON Schema sem dependências, matemática de
  quaternions/Euler (port das rotinas do Blender), easing, detecção de dedos com confiança, calibração geométrica
  de eixo/sinal por quiralidade da mão, fingerprint de rig, gestos `open_hand`/`fist`/`point`/`thumbs_up`,
  timeline semântica com detecção de conflitos, planejamento de chaves esparsas com refinamento adaptativo e modo
  bake, validação (limites, continuidade, tempo, fidelidade), motor de operações v1.
- Contratos `schemas/command_v1`, `response_v1`, `rig_profile_v1` e rascunho `viseme_cues_v1` (M3).
- Extensão Blender (`blender_manifest.toml`, mínimo declarado 5.3.0) com adaptadores para Actions com slots/layers,
  NLA, prévia estática/ao vivo com handlers que impedem salvar poses temporárias, persistência de perfis
  (Text datablock + pasta de dados do usuário), UI na barra lateral (Character, Rig Mapping, Hands, Timing,
  Timeline, Diagnostics, About), `api.execute()` e execução de arquivos JSON/JSONL.
- Fixtures geradas por script (`rig_fixture_a` T-pose, `rig_fixture_b` estilo Mixamo/A-pose/Euler).
- Scripts: build/validação do ZIP com SHA-256, testes no Blender em perfil isolado, CLI headless, prévias
  renderizadas, passada de UI automatizada (`ui_walkthrough.py`, roteiro MB-003 numa janela real),
  orquestrador `run_all_tests.py`.
- Testes: 51 unitários, 26 de contrato, 27 de integração no Blender 5.3.0, 16 passos de UI.

### Limitações conhecidas
- Suportado e testado apenas no Blender 5.3.0 / Windows 10 (4.5 LTS fora do escopo por decisão do mantenedor);
  Linux/macOS não testados.
- Polegar: direção de flexão estimada por heurística (confiança `medium`); oposição só no M2.
- Chaves esparsas em quaternion aproximam a progressão angular exata (nlerp): erro máximo medido 1,07–1,17°.
- `on_conflict: "blend"` reservado para o M2.
