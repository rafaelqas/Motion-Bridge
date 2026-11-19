# Guia rápido para agentes

O agente **não** manipula `pose.bones[...].rotation_*`. Ele envia comandos JSON v1 e lê respostas estruturadas.

## Fluxo recomendado (cenário C7)

1. `get_capabilities` — versões, gestos, limites.
2. `list_characters` → escolha `character_id`; `inspect_rig` se precisar do esqueleto.
3. `propose_rig_profile` — se `needs_review` for `true`, leia `low_confidence` e as `reasons`.
4. `calibrate_rig` — com `mapping_overrides`/`joint_overrides` quando necessário. Baixa confiança exige correção ou
   `confirm_low_confidence: true` (decisão consciente).
5. `plan_animation` com `dry_run: true` — confira `conflicts` e `frame_range`.
6. `preview_animation` (`time_seconds` para inspecionar uma pose) → `validate_animation` com o `plan_id`.
7. Corrija só o que falhou (parâmetros, tempos). Limite as tentativas e compare métricas entre elas.
8. `cancel_preview` → `commit_animation`.
9. `validate_animation` com `committed: true`; `inspect_animation` devolve os `operation_id` editáveis.
10. Salve o arquivo (pela ferramenta que controla o Blender ou `mb_cli.py --save`).

Conflitos nunca devem ser resolvidos sobrescrevendo: escolha outro tempo, outro `operation_id`, ou
`on_conflict: "replace_owned"` (afeta só clips do próprio MotionBridge).

## Dentro do Blender

```python
import importlib, bpy
name = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
mb = importlib.import_module(name + ".api")

resp = mb.execute({
    "schema_version": "1.0", "command_id": "g1", "operation": "animate_gesture",
    "character_id": "RigA", "operation_id": "fist_right_1",
    "payload": {"gesture": "fist", "side": "right", "start_seconds": 1.2, "duration_seconds": 0.65,
                "strength": 0.85, "output": "commit"}
})
assert resp["status"] == "ok", resp["error"]
```

`mb.execute_batch([...])` roda vários comandos em ordem e substitui a string literal `"${plan_id}"` pelo último
`plan_id` devolvido.

## Headless (sem UI)

```bash
blender --background cena.blend --python scripts/mb_cli.py -- \
  --commands examples/agent_session.jsonl --out respostas.json --save-as cena_animada.blend
```

`examples/agent_session.jsonl` percorre o fluxo inteiro (11 comandos); a saída real está em
`examples/expected_responses/agent_session_rig_a.responses.json`. Código de saída 0 quando tudo deu certo, 3 se
algum comando falhou.

## Segurança

Comandos são dados validados por schema; nada é avaliado como código. Arquivos de comando são limitados a 1 MiB.
Ainda não existe servidor de rede: o servidor MCP local (somente loopback, token por sessão, desligado por padrão)
é o marco M4.
