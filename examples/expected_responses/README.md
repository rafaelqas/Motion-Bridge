# Respostas reais

`agent_session_rig_a.responses.json` é a saída de:

```bash
python scripts/dev_blender.py --no-build -- --background assets/rig_fixture_a.blend \
  --python scripts/mb_cli.py -- --commands examples/agent_session.jsonl --out dist/demo/agent_session_responses.json
```

no Blender 5.3.0 / Windows 10 (ciclo 1). `plan_id`, hashes e chaves são determinísticos para o mesmo rig, comando e
versão do motor; campos de host (`host_version`, `platform`, `python`) variam com o ambiente.
