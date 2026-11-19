# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões seguem SemVer.
O contrato JSON tem versão própria (`schema_version` 1.0).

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
