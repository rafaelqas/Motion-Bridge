# ADR-007 — Rigs de controle (Rigify) e perfis 1.0 → 1.1

**Status:** aceito (ciclo 2, M2)

## Contexto
Personagens reais quase sempre usam rigs de controle: o animador gira controles com custom shape, e os ossos que
deformam a malha (`DEF-`) seguem por constraints. Gravar chaves num osso com `COPY_TRANSFORMS` não tem efeito
nenhum. O plano exige não manipular deform bones às cegas (matriz de riscos) e migrações de perfil testadas, com
backup (seção 22).

## Decisão: detecção
- Cadeias pelo **ancestral mais próximo do mesmo grupo**: o Rigify põe `MCH-f_index.02_drv.L` entre
  `f_index.01.L` e `f_index.02.L`, então exigir parentesco direto fragmentava os dedos.
- Pontuação favorece controles de animador (todos com custom shape, +3) e penaliza ossos ocultos. Só constraints que
  reescrevem a rotação (ou drivers na rotação) derrubam a confiança para `low`; limites, `COPY_LOCATION` e
  `COPY_SCALE` não.
- O adaptador lê `custom_shape`, `driven` (propriedades com driver) e `visible` (coleções visíveis), que também
  aparecem no `inspect_rig`.

## Decisão: migração
- O fingerprint usa uma constante própria, `FINGERPRINT_SCHEMA = "1.0"`, separada da versão do perfil. Um formato
  novo não faz os perfis antigos parecerem de outro rig.
- Perfis 1.0 são lidos como 1.1 sem os controles novos. `calibrate_rig` `mode: "extend_saved"` acrescenta spread,
  oposição, relax e contato sem tocar no resto, inclusive nas correções manuais.
- Ao gravar sobre um documento de outra versão, o adaptador guarda antes o original (`MB_backup_profile_*.v1.0.json`
  e `*.v1.0.json.bak`), em nomes que os carregadores ignoram.

## Consequências
- No Rigify gerado pelo Blender 5.3, os dez dedos caem nos controles FK e os ossos `DEF-` acompanham (verificado na
  cena: a ponta deformante do indicador se move mais de 3 cm no punho).
- O controle "master" do Rigify (curl por escala) não é usado; o MotionBridge gira os controles FK, que é o que um
  animador faz à mão.
- Auto-Rig Pro e outros rigs comerciais não foram testados.

## Validação
`tests/unit/test_control_rigs.py` (dump real da mão do Rigify), `tests/unit/test_m2_controls.py::MigrationTests`
(perfil 1.0 autêntico gerado pela tag v0.1.0), `tests/contracts/test_m2_contracts.py::MigrationContractTests`,
`test_m2_hands.py::RigifyTests` e `::MigrationInBlenderTests` no Blender.
