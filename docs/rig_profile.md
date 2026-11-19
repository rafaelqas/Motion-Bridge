# Perfil de rig

Schema: [`schemas/rig_profile_v1.schema.json`](../schemas/rig_profile_v1.schema.json). O perfil é **dado** (JSON
validado), nunca código.

```json
{
  "schema_version": "1.0",
  "profile_id": "RigA_44c7da658c0d",
  "character_id": "RigA",
  "rig_fingerprint": "sha256:44c7…",
  "unit_scale": 1.0,
  "engine_version": "0.1.0",
  "calibration_method": "geometric_palm_chirality_v1",
  "sides": {
    "right": {
      "hand_bone": "hand.R",
      "palm_normal_armature": [0.0, 0.0, -1.0],
      "fingers": {
        "index": {
          "joints": ["index_01.R", "index_02.R", "index_03.R"],
          "flex_axes_local": [[1, 0, 0], [1, 0, 0], [1, 0, 0]],
          "flex_signs": [-1, -1, -1],
          "flexion_limits_rad": [[0, 1.45], [0, 1.7], [0, 1.2]],
          "weights": [1, 1, 1],
          "reference_quaternions": [[1, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0]],
          "rotation_modes": ["QUATERNION", "QUATERNION", "QUATERNION"],
          "axis_deviation_deg": [0, 0, 0],
          "curl_response": "linear",
          "confidence": "high",
          "reasons": [],
          "calibrated": true
        }
      }
    }
  }
}
```

## Detecção

1. Nomes são quebrados em tokens (camelCase, dígitos, separadores): `mixamorig:LeftHandIndex1` → `mixamorig left hand index 1`.
2. Lado por token (`l/left`, `r/right`); sem token, pela posição X (lado esquerdo do personagem = +X) com confiança `medium`.
3. Cadeias por relação pai→filho dentro do mesmo dedo/lado/papel (`DEF-`, `ORG-`, `MCH-`); ossos-ponta não deformantes
   além de 3 juntas (ex.: Mixamo `…4`) são descartados com razão registrada.
4. Pontuação: papel (controle > deform > org > mch), nº de juntas, numeração consecutiva; constraints → `low`;
   empate → `low` ("ambiguous").
5. Mão = menor ancestral comum das primeiras falanges.

## Calibração geométrica (sem girar ossos)

Com `forward` = direção média dos dedos longos e `across` = base do indicador → base do mínimo, a normal da palma é
`s · cross(forward, across)`, com `s = +1` para a mão direita e `−1` para a esquerda (quiralidade; vale para qualquer
pose de braço). Cada articulação flexiona em torno de `cross(dir_osso, normal⊥)`, o que leva a ponta do dedo para a
palma. Esse eixo é convertido para o espaço local do osso (`matrix_local`), "encaixado" em ±X/±Z se estiver a até 20°
(desvio registrado em `axis_deviation_deg`) ou mantido exato com confiança `medium`. O polegar flexiona em direção à
palma e ao lado do mínimo (heurística, confiança `medium` até o M2).

Limites padrão (editáveis por rig): dedos longos `[0,1.45]`, `[0,1.70]`, `[0,1.20]` rad; polegar `[0,0.55]`, `[0,0.85]`,
`[0,1.10]`; quarta junta (metacarpo) `[0,0.20]`.

## Fingerprint

SHA-256 sobre nomes, pais, matrizes de repouso quantizadas (4 casas), comprimentos, escala do objeto e versão do
schema do perfil, considerando só os ossos do perfil e seus ancestrais. Se o rig mudar depois da calibração, as
operações respondem `RIG_NOT_CALIBRATED` com `reason: fingerprint_mismatch`.

## Persistência

- Cópia embutida: Text datablock `MB_profile_<objeto>.json` (`use_fake_user`).
- Cópia do usuário: `bpy.utils.extension_path_user(<pacote>, "profiles")/<profile_id>.json` (nunca dentro da pasta
  instalada da extensão).
- Busca: cópia embutida com o mesmo nome → pasta do usuário (casada por fingerprint) → outras cópias embutidas
  (renomeação do objeto, casada por fingerprint).

## Correções

```json
{"operation": "calibrate_rig", "character_id": "RigA", "payload": {
  "mapping_overrides": {"right.index": ["index_01.R", "index_02.R", "index_03.R"], "left.pinky": null},
  "joint_overrides": {"right.middle.0": {"flex_sign": 1, "flexion_limits_rad": [0, 1.2]}},
  "confirm_low_confidence": true
}}
```
