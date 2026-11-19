# Perfil de rig (schema 1.1)

Schema: [`schemas/rig_profile_v1.schema.json`](../schemas/rig_profile_v1.schema.json). O perfil é **dado** (JSON
validado), nunca código.

```json
{
  "schema_version": "1.1",
  "profile_id": "RigA_44c7da658c0d",
  "character_id": "RigA",
  "rig_fingerprint": "sha256:44c7…",
  "unit_scale": 1.0,
  "engine_version": "0.2.0",
  "calibration_method": "geometric_palm_chirality_v2",
  "sides": {
    "right": {
      "hand_bone": "hand.R",
      "palm_normal_armature": [0.0, 0.0, -1.0],
      "relax": {"curl": {"index": 0.12, "pinky": 0.33}, "spread": {"pinky": 0.15}, "opposition": 0.2},
      "contacts": {"thumb_index": {"opposition": 0.9, "thumb_curl": 0.01, "index_curl": 0.64,
                                   "distance": 0.0011, "relative_distance": 0.013}},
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
          "calibrated": true,
          "spread": {"joint_index": 0, "axis_local": [0, 0, 1], "sign": 1, "limits_rad": [-0.15, 0.35],
                     "axis_deviation_deg": 0, "confidence": "high", "reasons": []}
        },
        "thumb": {
          "…": "…",
          "opposition": {"joint_index": 0, "rotation_local": [0.83, 0.31, 0.22, -0.4], "swing_rad": 1.0,
                         "twist_rad": -0.75, "confidence": "medium", "reasons": ["…"]}
        }
      }
    }
  }
}
```

## Detecção

1. Nomes são quebrados em tokens (camelCase, dígitos, separadores): `mixamorig:LeftHandIndex1` → `mixamorig left hand index 1`.
2. Lado por token (`l/left`, `r/right`); sem token, pela posição X (lado esquerdo do personagem = +X) com confiança `medium`.
3. Cadeias dentro do mesmo dedo/lado/papel (`DEF-`, `ORG-`, `MCH-`, controle). Cada osso se liga ao **ancestral mais
   próximo do mesmo grupo**, não só ao pai direto: rigs de controle põem ossos auxiliares entre os controles (Rigify:
   `f_index.01.L → MCH-f_index.02_drv.L → f_index.02.L`). Ossos-ponta não deformantes além de 3 juntas (Mixamo
   `…4`, Rigify `f_index.01.L.001`) são descartados com razão registrada.
4. Pontuação: papel (controle > deform > org > mch), nº de juntas, numeração consecutiva, **custom shape** (controle de
   animador, +), ossos ocultos (−). Constraints que reescrevem a rotação (`COPY_ROTATION`, `COPY_TRANSFORMS`,
   `CHILD_OF`, `DAMPED_TRACK`, `STRETCH_TO`, `IK`, `ARMATURE`, `TRANSFORM`, `ACTION`…) ou drivers na rotação → `low`,
   porque as chaves seriam sobrescritas. Constraints de limite, `COPY_LOCATION` e `COPY_SCALE` não penalizam.
   Empate → `low` ("ambiguous").
5. Mão = menor ancestral comum das primeiras falanges.

Num rig Rigify gerado pelo próprio Blender, os dez dedos caem nos controles FK (`f_index.01.L`…, `thumb.01.L`…),
nunca em `ORG-`/`DEF-`/`MCH-`, e os ossos `DEF-` seguem as chaves pelas constraints do rig.

## Calibração geométrica (sem girar ossos)

Com `forward` = direção média dos dedos longos e `across` = base do indicador → base do mínimo, a normal da palma é
`s · cross(forward, across)`, com `s = +1` para a mão direita e `−1` para a esquerda (quiralidade; vale para qualquer
pose de braço).

- **Flexão:** cada articulação flexiona em torno de `cross(dir_osso, normal⊥)`, o que leva a ponta do dedo para a
  palma. O eixo é convertido para o espaço local do osso, "encaixado" em ±X/±Z se estiver a até 20° (desvio em
  `axis_deviation_deg`) ou mantido exato com confiança `medium`. O polegar flexiona em direção à palma e ao lado do
  mínimo (heurística, `medium`).
- **Spread (1.1):** na junta da base (a do metacarpo nos dedos longos com 4 ossos, a primeira no polegar), em torno da
  normal da palma vista do osso. O sinal é escolhido geometricamente: + leva a ponta para longe do dedo médio, qualquer
  que seja o roll do osso. Limites padrão (rad): polegar `[-0.25, 0.35]`, indicador `[-0.15, 0.35]`, médio
  `[-0.15, 0.15]`, anelar `[-0.15, 0.30]`, mínimo `[-0.20, 0.45]`.
- **Oposição (1.1):** rotação local do osso da base do polegar em oposição total, escolhida por **cinemática direta**
  na geometria de repouso. As candidatas giram o osso em direção a `normal + wa·across + wf·forward` (ângulo `sigma`) e
  torcem em torno da nova direção (`tau`). Cada candidata é pontuada por quanto a ponta do polegar chega perto da ponta
  do mínimo em oposição total e da ponta do indicador em oposição parcial. Uma grade grossa é refinada por busca de
  padrão, com cache por geometria. Nenhuma regra fixa serve a todos os rigs: os fixtures A/B e o Rigify preferem
  direções bem diferentes.
- **Contato polegar–indicador (1.1):** a calibração também ajusta oposição, curl do polegar e curl do indicador para que
  as pontas se toquem (`contacts.thumb_index`). Os gestos `pinch` e `ok` usam esses valores. A distância que sobra
  fica registrada (`distance`, `relative_distance`). Ela é medida na geometria dos ossos, sem malha.
- **Relax (1.1):** tabela por mão (`relax`) aplicada com `relax` = r: `curl' = curl + r·relax_curl·(1 − curl)`,
  `spread' = clamp(spread + r·relax_spread)`, `oposição' = oposição + r·relax_opposition·(1 − oposição)`.

Limites de flexão padrão (editáveis por rig): dedos longos `[0,1.45]`, `[0,1.70]`, `[0,1.20]` rad; polegar
`[0,0.55]`, `[0,0.85]`, `[0,1.10]`; quarta junta (metacarpo) `[0,0.20]`.

## Fingerprint

SHA-256 sobre nomes, pais, matrizes de repouso quantizadas (4 casas), comprimentos e escala do objeto, considerando só
os ossos do perfil e seus ancestrais. A constante de versão do fingerprint é independente da versão do schema do
perfil, então atualizar o formato do perfil não invalida perfis antigos. Se o rig mudar depois da calibração, as
operações respondem `RIG_NOT_CALIBRATED` com `reason: fingerprint_mismatch`.

## Persistência

- Cópia embutida: Text datablock `MB_profile_<objeto>.json` (`use_fake_user`).
- Cópia do usuário: `bpy.utils.extension_path_user(<pacote>, "profiles")/<profile_id>.json` (nunca dentro da pasta
  instalada da extensão).
- Busca: cópia embutida com o mesmo nome → pasta do usuário (casada por fingerprint) → outras cópias embutidas
  (renomeação do objeto, casada por fingerprint).

## Migração 1.0 → 1.1

- Um perfil 1.0 é lido normalmente: curl e os gestos do 1.0 funcionam, e o perfil aparece como `hand_controls: false`.
- `spread` ou `thumb_opposition` diferentes de 0 respondem `RIG_NOT_CALIBRATED` com `details.control` e a ação abaixo.
- `calibrate_rig` com `"mode": "extend_saved"` (ou o botão **Add Spread & Opposition** no painel Character) mantém
  mapeamento, eixos, sinais, limites, pesos e correções manuais, e só acrescenta `spread`, `opposition`, `relax` e
  `contacts`. O `profile_id` e o fingerprint não mudam.
- Antes de sobrescrever um documento de outra versão, o arquivo antigo é guardado como backup: Text
  `MB_backup_profile_<objeto>.v1.0.json` no `.blend` e `<profile_id>.v1.0.json.bak` na pasta do usuário. Os
  carregadores ignoram os backups. Para voltar atrás, basta renomear o backup para o nome original.

## Correções

```json
{"operation": "calibrate_rig", "character_id": "RigA", "payload": {
  "mapping_overrides": {"right.index": ["index_01.R", "index_02.R", "index_03.R"], "left.pinky": null},
  "joint_overrides": {
    "right.middle.0": {"flex_sign": 1, "flexion_limits_rad": [0, 1.2], "spread_sign": -1},
    "right.thumb.0": {"opposition_rotation_local": [0.9, 0.2, 0.1, -0.35]}
  },
  "confirm_low_confidence": true
}}
```

`spread_*` só vale na junta da base do dedo e `opposition_rotation_local` só em `<lado>.thumb.0`. Em qualquer outra
junta, a calibração recusa a correção com `INVALID_PARAMETER`.
