# Respostas reais

`agent_session_rig_a.responses.json` é a saída de:

```bash
python scripts/dev_blender.py --no-build -- --background assets/rig_fixture_a.blend \
  --python scripts/mb_cli.py -- --commands examples/agent_session.jsonl --out dist/demo/agent_session_responses.json
```

no Blender 5.3.0 / Windows 10 (MotionBridge 0.2.0, ciclo 2; os comandos continuam no schema 1.0 de propósito, para provar a compatibilidade). `plan_id`, hashes e chaves são determinísticos para o mesmo rig, comando e
versão do motor; campos de host (`host_version`, `platform`, `python`) variam com o ambiente.

`m2_agent_session_rig_a.responses.json` é a saída de `examples/m2_agent_session.jsonl` (contrato 1.1: os gestos
novos, `count` e `wave_fingers` num plano, validação antes e depois do commit), gerada do mesmo jeito:

```bash
python scripts/dev_blender.py --no-build -- --background assets/rig_fixture_a.blend \
  --python scripts/mb_cli.py -- --commands examples/m2_agent_session.jsonl --out examples/expected_responses/m2_agent_session_rig_a.responses.json
```
