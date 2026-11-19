# Ambiente verificado (ciclo 1, 2026-11-19)

| Item | Valor |
|---|---|
| SO | Windows 10 Pro 10.0.19045 (x64), CPU Intel64 Family 6 Model 62 |
| Blender | 5.3.0, build 2026-11-10, hash `02f0899d78e3`, instalação Steam (`E:\SteamLibrary\steamapps\common\Blender`) |
| Python do Blender | 3.13.13 |
| Python de desenvolvimento | CPython 3.11.15 (gerenciado pelo uv), sem dependências externas |
| Blender 4.5 LTS | **não disponível** nesta máquina; compatibilidade não testada |

## Probe da API instalada

Script: [`scripts/probe_blender_api.py`](../scripts/probe_blender_api.py) (plano 24.2: testar APIs ambíguas no
Blender alvo e guardar o resultado). Resultados relevantes no 5.3.0:

- `Action` **não** tem `fcurves`/`groups` (API legada removida no 5.0). Disponível: `slots`, `layers`,
  `is_action_layered`, `fcurve_ensure_for_datablock` (exige a Action já atribuída ao ID), `use_frame_range`.
- `ActionSlots.new(id_type, name)`; identificador do slot de objeto = `"OB" + nome`.
- `ActionLayers.new(name)`, `ActionStrips.new(type='KEYFRAME')`, `ActionKeyframeStrip.channelbag(slot, ensure)` e a
  coleção `channelbags`.
- `ActionChannelbagFCurves.new/ensure/find(data_path, index, group_name)`, `remove`, `clear`.
- `AnimData.action_slot`, `action_suitable_slots`; `NlaStrip.action_slot`; `NlaStrips.new(name, start:int, action)`.
- `NlaStrip` **não** aceita ID properties (por isso a posse é marcada na Action e no nome da trilha `MB_`).
- `Keyframe.interpolation`: CONSTANT, LINEAR, BEZIER, SINE, QUAD, CUBIC, …; `easing`: AUTO, EASE_IN, EASE_OUT,
  EASE_IN_OUT; handles FREE, ALIGNED, VECTOR, AUTO, AUTO_CLAMPED.
- Eixos com roll 0: osso em +X → X=(0,−1,0), Y=(1,0,0), Z=(0,0,1); osso em +Z → X=(1,0,0), Z=(0,−1,0)
  (reproduzido por `rig_specs.bone_rest_matrix`; teste de integração compara as duas com erro < 1e-5).
- Quaternion não normalizado (2,0,0,0) é guardado como está e normalizado na avaliação da matriz.
- ID property string de 100 000 caracteres em Action funciona (estado JSON).
- `BLENDER_USER_RESOURCES` isola config, scripts e extensões (repositório `user_default` passa a viver na pasta temporária).
- `Region.active_panel_category` é **somente leitura** (a passada de UI automatizada não consegue trocar de aba por script).
- `bpy.ops.screen.screenshot` chamado de um timer captura o último quadro desenhado; é preciso forçar um redesenho
  antes (`wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)`), senão a captura mostra o passo anterior.
- `bpy.app.online_access` = False com `--factory-startup`.
