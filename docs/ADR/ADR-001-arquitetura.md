# ADR-001 — Core puro + backend abstrato + extensão fina

**Status:** aceito (ciclo 1)

## Contexto
O plano exige um motor determinístico testável fora do Blender, um contrato JSON estável usado igualmente por UI,
CLI e (no M4) MCP, e toda chamada `bpy` concentrada no adaptador e na thread principal.

## Opções
1. Lógica dentro dos operadores Blender.
2. Core puro chamando `bpy` em pontos isolados.
3. Core puro que conversa com o host só por uma interface abstrata (`SceneBackend`).

## Decisão
Opção 3. `motionbridge_core.engine.Engine` implementa as 14 operações v1 sobre `SceneBackend`. A extensão implementa
`BlenderBackend` (leitura de rig, pose, Actions, perfis) e a UI usa somente `api.execute()`. O core é empacotado como
cópia em `blender_extension/vendor_core` por `scripts/sync_core.py` (sem instalações em tempo de execução).

## Consequências
- Os mesmos 77 testes do core rodam no Python de desenvolvimento e no Python embutido do Blender.
- Testes de contrato exercitam o motor completo com um backend em memória (`tests/helpers.py::FakeBackend`).
- O MCP do M4 só precisa traduzir chamadas de ferramenta para o envelope já validado.
- Custo: manter a interface do backend estável e a cópia sincronizada (um teste falha se divergir).

## Validação
`tests/contracts/test_schema_contracts.py::test_packaged_copies_match_sources`,
`scripts/run_core_tests_in_blender.py`, suíte de integração.
