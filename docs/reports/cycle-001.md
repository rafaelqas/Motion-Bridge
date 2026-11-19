# Relatório do ciclo 1 (modelo do item 24.3 do plano)

**Ciclo / commit:** ciclo 1 — fundação (M0) e primeiro caminho completo do M1. Repositório local iniciado,
**sem commits** (aguardando aprovação do mantenedor).

**Blender e SO testados:** Blender 5.3.0 (build 2026-11-10, hash 02f0899d78e3, Python 3.13.13) em Windows 10 Pro
10.0.19045. Core também em CPython 3.11.15. **Não testados:** Blender 4.5 LTS (versão-base do plano, ausente nesta
máquina), Linux, macOS.

## Requisitos RF cobertos

| RF | Marco | Situação | Evidência |
|---|---|---|---|
| RF-001 instalar/desinstalar sem resíduos | M0 | **ok no 5.3** | 5 ciclos ativar/desativar; `extension remove` + Blender sem a extensão |
| RF-002 detectar armatures, listar ossos/hierarquia | M1 | **ok no 5.3** | inspeção determinística, golden file, cena intacta |
| RF-003 detectar dedos com confiança | M1 | **ok no 5.3** | rig A: 10/10 `high`(longos); rig B (Mixamo) mapeado |
| RF-004 ajuste manual e perfil recarregado | M1 | **ok no 5.3** | override corrigido; perfil achado após reabrir e em outro arquivo (pasta do usuário) |
| RF-005 calibrar eixo de flexão | M1 | **ok no 5.3** | 20/20 dedos dobram para a palma (medido no Blender) + prévias renderizadas |
| RF-006 curl por dedo, clamp, neutralidade | M1 | **ok no 5.3** | curl 0 = pose neutra; 0→0,25→0,5→1 progressivo |
| RF-007 open/fist/point/thumbs_up | M1 | **ok no 5.3** | demo 0–4 s nos dois rigs, poses verificadas por frame |
| RF-008 início, duração, intensidade, easing | M1 | **ok no 5.3** | chaves nos frames exatos (25,0/37,0); fidelidade ≤ 1,17° |
| RF-009 prévia sem gravar | M1 | **ok no 5.3** | restauração exata; salvar durante a prévia não grava a pose |
| RF-010 keyframes em Action identificável e persistente | M1 | **ok no 5.3** | `MB_RigA` com slot; reabre e toca **sem a extensão** |
| RF-011 não sobrescrever animação existente | M1 | **ok no 5.3** | Action alheia intacta por hash; conflito bloqueia escrita |
| RF-012 comandos validados, `dry_run` | M1 | **ok no 5.3** | 26 testes de contrato + entradas inválidas no Blender |
| RF-025 capacidades/versão | M0 | **ok no 5.3** | `get_capabilities` + painel About |
| RF-014 rig alternativo | M2 | adiantado (parcial) | mesmo JSON no rig B; falta assistente de mapeamento M2 |
| RF-015 edição/remoção por `operation_id` | M2 | adiantado | idempotência, `replace_owned`, `remove_animation`, `ARTIFACT_MODIFIED` |
| RF-016 conflitos de canal | M2 | adiantado (parcial) | detecção + `replace_owned`; `blend` reservado |
| RF-013, RF-017…RF-024 | M2–M5 | não iniciados | — |

## Checklist M1 (18.3)

- [x] Instalação por ZIP e desinstalação limpa (5.3, perfil isolado).
- [x] Lista rig com cadeia de dedos e confiança, sem modificar pose.
- [x] Correção manual de osso mapeado incorretamente.
- [x] Calibração não inverte dedos nem estoura limites (validação de limites sem violações).
- [x] `finger_curl` 0 / 0,5 / 1 gera flexão progressiva em cinco dedos (nos dois lados, dois rigs).
- [x] `fist`, `point`, `thumbs_up`, `open_hand` com duração parametrizada.
- [x] Prévia e cancelamento restauram a pose inicial.
- [x] Commit escreve Action separada, editável e persistente.
- [x] Commit em cena com animação existente não apaga keys alheias.
- [x] Reexecutar o mesmo `operation_id` não duplica artefatos.
- [x] Comando inválido produz erro estável sem corromper o `.blend`.
- [x] Testes unitários e de integração sem erros.
- [x] Screenshots comparativos de aberta, punho, apontar e positivo (abaixo). Vídeo/GIF não gerado.
- **Fora do escopo:** os mesmos itens no Blender 4.5 LTS (decisão do mantenedor; ver o fim deste relatório).
- [x] Roteiro de UI MB-003 numa janela real do Blender, automatizado: 16/16 passos (ver o fechamento no fim deste
      relatório). Uma passada feita por uma pessoa continua recomendada.

**M1 concluído em 2026-11-19 (versão 0.1.0).**

## Testes executados

| Comando | Resultado |
|---|---|
| `python scripts/run_all_tests.py --ui` | todas as suítes **PASS** em 120 s ([test-summary.json](cycle-001/test-summary.json)) |
| ↳ `sync_core.check()` | cópias schemas → core → vendor idênticas |
| ↳ unit (`tests/unit`, Python 3.11.15) | 51/51 |
| ↳ contratos (`tests/contracts`, Python 3.11.15) | 26/26 |
| ↳ core no Python do Blender 3.13.13 | 77/77 |
| ↳ integração no Blender 5.3.0 (ZIP instalado em perfil isolado) | 27/27 + desinstalação limpa ([integration-report.json](cycle-001/integration-report.json)) |
| ↳ smoke de UI (janela real) | 0 tracebacks; todos os painéis desenhados |
| `blender --command extension validate` (pasta e ZIP) | sucesso |
| `scripts/mb_cli.py` com `examples/agent_session.jsonl` | 11/11 comandos (fluxo C7 sem MCP) |

### Métricas (máquina de desenvolvimento, Blender 5.3.0)

| Medida | Valor | Meta do plano |
|---|---|---|
| `inspect_rig`, 42 ossos | 17–36 ms | < 2 s (até 200 ossos) |
| Planejar + gravar 4 s de gestos (rig A, 24 fps) | 0,047 s + 0,056 s | < 1 s para 3 s a 30 fps |
| Fidelidade das chaves esparsas (quaternion) | máx. 1,07–1,17° | tolerância de validação 2,5° |
| Avaliação real da cena vs. motor | máx. 1,0725° | idem (igual ao previsto pelo modelo) |
| Fidelidade rig B (Euler, eixo torcido, com refinamento) | máx. 0,13° | idem |
| Maior passo angular por frame na demo | 13,2° | limite padrão 30° |

### Evidência visual

Rig A (T-pose) e rig B (A-pose, nomes Mixamo, Euler): colunas aberta → punho → apontar → positivo; linha de cima vista
da palma, de baixo pelo lado do polegar.

![rig A](cycle-001/contact_sheet_rig_fixture_a.png)
![rig B](cycle-001/contact_sheet_rig_fixture_b.png)

UI real (painéis registrados na aba visível apenas para a captura, porque a aba ativa é somente leitura via Python):

![ui](cycle-001/ui_smoke.png)
![ui inferior](cycle-001/ui_smoke_lower_panels.png)

## Artefato instalável

`dist/motionbridge-0.1.0.zip` (82 KB), SHA-256 em `dist/motionbridge-0.1.0.zip.sha256`. Demos em `dist/demo/`
(`motionbridge_demo_rig_fixture_a.blend`, `…_b.blend`, `agent_session_rig_a.blend`). `dist/` não é versionado:
regenerar com `python scripts/run_all_tests.py`.

## Limitações reais

- Somente Blender 5.3.0/Windows testado; `blender_version_min = "4.5.0"` é uma intenção ainda não comprovada.
- Polegar: direção de flexão heurística (`medium`); sem oposição/abdução (M2). No punho, ele dobra sobre a palma, mas
  sem contato garantido com os outros dedos.
- `open_hand` ignora `strength` no schema 1.0.
- Quando já existe Action ativa do animador, as keys vão para a trilha NLA `MB_hands` (editar em tweak mode).
- Chaves esparsas em quaternion aproximam a progressão angular (erro ≤ ~1,2° nos gestos medidos); `keying: "bake"` é exato.
- Rigs com controles indiretos (constraints, control bones separados de deform bones) só funcionam com confirmação
  explícita e podem ser sobrepostos pelas constraints (adapter dedicado é M2).
- Planos e rascunhos de perfil vivem só na sessão (somem ao recarregar o arquivo); clips gravados persistem.
- A aba MotionBridge não pode ser aberta por script; o smoke de UI usa um registro temporário na aba visível.

## Problemas em aberto por severidade

- ~~**Alta:** validar no Blender 4.5 LTS~~: fora do escopo (decisão do mantenedor, ver abaixo).
- **Baixa:** passada de UI feita por uma pessoa (a automatizada cobre o roteiro) e GIF/vídeo de demonstração.
- ~~**Média:** decisão formal de licença e do mantenedor no manifesto~~: adiada até haver distribuição.
- **Baixa:** contagem de chaves alta em rigs com eixos torcidos e Euler (1473 chaves na demo do rig B).

## Próxima tarefa mais curta, com critério de aceite

**MB-003 — passada manual de UI no Blender 5.3.** Abrir o Blender com o build atual
(`python scripts/dev_blender.py -- assets/rig_fixture_a.blend`) e percorrer: Analyze Rig → Test Curl → inverter e
desinverter uma articulação → Confirm Mapping → sliders por dedo → presets → Preview Gesture com a timeline tocando →
Restore Pose → Key Gesture → salvar, reabrir e tocar → desativar a extensão. Aceite: cada passo funciona ou vira bug
registrado com teste de regressão. (Um GIF de demonstração é opcional: os screenshots já cumprem o item do plano.)
**Feito, de forma automatizada:** ver "Fechamento do M1" abaixo.

O MB-003 original (validar no 4.5 LTS) foi cancelado; ver abaixo.

## Decisões do mantenedor após o ciclo (2026-11-19)

- **Versão do Blender:** o alvo passa a ser só o Blender 5.3 já instalado; o 4.5 LTS sai do escopo por enquanto.
  `blender_version_min` foi para `"5.3.0"` e `python scripts/run_all_tests.py` foi reexecutado com o manifesto
  novo: todas as suítes PASS (unit 51 e contratos 26 em CPython 3.12.10, core 77 no Python 3.13.13 do Blender,
  integração 27 no Blender 5.3.0 com desinstalação limpa).
- **Licença:** a distribuição ainda não foi decidida. O manifesto mantém GPL-3.0-or-later porque o Blender exige o
  campo; o tema volta só se houver distribuição (M6).

## Fechamento do M1 (2026-11-19, versão 0.1.0)

O MB-003 foi executado por `scripts/ui_walkthrough.py` (também em `python scripts/run_all_tests.py --ui`), que
percorre o roteiro numa janela real do Blender 5.3.0. Ele usa os operadores dos painéis e altera os sliders dentro do
contexto da janela, disparando os mesmos callbacks de um arraste, e confere a cena depois de cada passo. Resultado:
**16/16 passos** em 16 s ([resumo](cycle-001/ui_walkthrough/summary.json)).

| Passo | O que foi conferido |
|---|---|
| Analyze Rig | 10 dedos mapeados (longos `high`, polegares `medium`), pose intacta |
| Test Curl | `index_02.R` a 1,70 rad em prévia |
| Inverter e desinverter a junta 2 | a rotação troca de sinal e volta exatamente |
| Confirm Mapping | perfil salvo (`MB_profile_RigA.json`) |
| Sliders | indicador 0,5 → 0,85 rad; médio 1,0 → 1,70 rad |
| Presets | punho (todos os dedos longos a 1,70 rad) e apontar (indicador reto) |
| Preview Gesture com a timeline tocando | a pose segue a reprodução; o frame inicial fica em repouso |
| Restore Pose (3 vezes) | pose idêntica à inicial, nenhuma prévia ativa |
| Key Gesture | Action `MB_RigA` ativa, 1 clip na lista do painel Timeline |
| Salvar, reabrir e tocar | mesmos ângulos depois de reabrir |
| Desativar a extensão | a animação continua tocando |

![Test Curl](cycle-001/ui_walkthrough/02_test_curl.png)
![Apontar](cycle-001/ui_walkthrough/07_preset_point.png)
![Sem a extensão](cycle-001/ui_walkthrough/11_extension_disabled.png)

**Limitação registrada:** a passada foi automatizada. O controle da tela por computer use não foi autorizado nesta
sessão, então ninguém avaliou a interface com olhos de usuário. Essa avaliação continua recomendada e não bloqueia o M2.
