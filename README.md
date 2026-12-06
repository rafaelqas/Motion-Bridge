# MotionBridge

**Extensão Blender para agentes de IA (e artistas) animarem mãos por intenção, sem adivinhar rotações de ossos.**

Um agente envia `{"operation": "animate_gesture", "payload": {"gesture": "fist", "side": "right", "start_seconds": 1.2, "duration_seconds": 0.65}}`
e o MotionBridge resolve o resto: encontra os dedos do rig, calibra o eixo de flexão de cada articulação, mostra uma
prévia reversível e grava keyframes editáveis numa Action própria, sem tocar na animação que já existe.

> Estado: **0.28.0** (M0, M1, M2 e M4 concluídos; do M5, a pegada de objetos, inclusive sobre um corpo já animado, `look_at`, `point_at`, `touch`, `move_hips`, `move_torso`, `body_gesture` e `walk` com pegadas controladas pelo agente, inclusive em escadas e rampas, pés que cruzam, corrida (`run`) que acelera e freia, e pulo (`jump`), parado ou com corrida (também em curva), saindo e pousando num pé ou nos dois, também para cima e para baixo de degraus, `move_arm` (poses de braço por chaves) e `pose_joints` (o corpo inteiro como sliders, com contatos e garantias) e `repair_animation` (conserta uma animação qualquer numa chamada), e os dedos como controle: palma no objeto, dedos que fecham até tocar e objeto que vai junto (`close_fingers`, `hold_object`), sentar com o assento como contato e bater palmas, a palma contra a outra mão, o copo carregado em pé e o relatório do polegar oposto aos dedos; M3 rosto pendente), testado no **Blender 5.3.0 (Windows 10)**, a única versão suportada
> por enquanto (decisão do mantenedor). Relatórios: [ciclo 1](docs/reports/cycle-001.md) e
> [ciclo 2](docs/reports/cycle-002.md), [ciclo 3](docs/reports/cycle-003.md), [ciclo 4](docs/reports/cycle-004.md).
> Especificação de origem: [docs/plan/MotionBridge_Plano_Mestre.md](docs/plan/MotionBridge_Plano_Mestre.md).

## O que já funciona (verificado no Blender real)

| Capacidade | Requisitos | Evidência |
|---|---|---|
| ZIP instalável, ativar/desativar 5× sem deixar classes/handlers, desinstalação limpa | RF-001 | `test_m0_registration.py` + verificação de remoção |
| `get_capabilities`, painel About | RF-025 | idem |
| Inspeção de armature determinística e somente leitura (golden file) | RF-002 | `test_inspect.py` |
| Detecção de dedos por nome + topologia, com confiança e razões | RF-003 | rigs A (T-pose) e B (Mixamo, A-pose, Euler) |
| Correção manual de mapeamento, perfil salvo no `.blend` e na pasta do usuário | RF-004 | `test_calibration.py` |
| Calibração geométrica do eixo/sinal de flexão (sem rotacionar nada para "testar") | RF-005 | ponta do dedo vai para a palma em 20/20 dedos |
| `curl` por dedo com limites e neutralidade | RF-006 | progressão 0 → 0,25 → 0,5 → 1 medida no Blender |
| Gestos `open_hand`, `fist`, `point`, `thumbs_up` | RF-007 | demo de 4 gestos nos dois rigs |
| Início, duração, intensidade, easing (linear, smoothstep, cúbica, bézier) e defasagem | RF-008 | chaves nos frames exatos |
| Prévia estática/ao vivo, cancelamento com restauração exata, nunca salva no arquivo | RF-009 | `test_preview.py` |
| Commit em Action própria `MB_<objeto>` com slot, persistente, toca sem a extensão | RF-010 | `test_commit.py` |
| Nunca sobrescreve animação existente (conflito → `CHANNEL_CONFLICT`) | RF-011 | `test_preservation.py` |
| API JSON validada, `dry_run`, erros estáveis com caminho JSON | RF-012 | 37 testes de contrato |
| Abertura dos dedos (`spread`), oposição do polegar e `relax`, com contato polegar–indicador ajustado por rig | RF-013 | pinça a 1,1 mm medida na cena; spread lateral nos 3 rigs |
| Rig alternativo e rig de controle: Mixamo (A-pose, Euler) e **Rigify** gerado pelo Blender, nos controles FK | RF-014 | `test_m2_hands.py` (ossos DEF seguem as chaves) |
| Operações com várias batidas (`count`, `wave_fingers`), idempotência, inspeção e remoção por `operation_id` | RF-015 | contrato + integração |
| Camadas: `blend` com peso e `schedule_after` para gestos que disputam os mesmos canais | RF-016 | contrato + integração |
| Gestos 1.1: `relaxed`, `spread`, `pinch`, `ok`, `peace`, `grip`, `count`, `wave_fingers` | RF-013/015 | folhas de contato nos 3 rigs |
| Perfis 1.0 continuam valendo; upgrade para 1.1 mantém as correções manuais e guarda backup | M2 (migração) | perfil 1.0 real da v0.1.0 |

| Agentes de IA no Blender aberto via **MCP**: ponte local (127.0.0.1 + token), 17 ferramentas, captura de imagem | RF-021/022 | `scripts/e2e_mcp.py` (24 verificações) |
| **Pegar um objeto** (`grasp_object`): o braço leva a mão até uma borda fina, cada dedo fecha até tocar a malha, sem atravessar o corpo, e o objeto passa a seguir a mão | M5 (parte) | `test_grasp.py` + benchmark do chapéu do Mimic (`scripts/bench_grasp.py`) |

Fora do escopo até aqui (marcos futuros do plano): rosto e lipsync (M3); alvos genéricos no espaço (`animate_target`, resto do M5).

## Instalação rápida

1. Gere o pacote (ou use `dist/motionbridge-0.10.0.zip`):
   ```bash
   python scripts/build_extension.py
   ```
2. No Blender: *Edit → Preferences → Get Extensions → (menu ⌄) → Install from Disk…* e escolha o ZIP.
3. Viewport 3D → `N` → aba **MotionBridge**.

Detalhes, linha de comando e desinstalação: [docs/installation.md](docs/installation.md).

## Uso pela interface (artista)

1. Selecione a armature → **Analyze Rig** (proposta, nada é salvo) → confira ossos/confiança em *Rig Mapping*. A seta
   ▸ pula para o próximo dedo a revisar; o conta-gotas de cada junta usa o osso selecionado na viewport.
2. **Test Curl** e **Test Spread** mostram as direções; os botões ↔ invertem uma articulação. **Confirm Mapping** salva
   o perfil. Perfis da 0.1.0 ganham o botão **Add Spread & Opposition** no painel *Character*.
3. Em *Hands*: curl e spread por dedo, oposição do polegar, relax e dez presets (prévia temporária),
   **Preview Gesture** (ao vivo na timeline), **Key Gesture** (grava; *On Overlap* escolhe parar, substituir, mesclar
   ou começar depois). **Restore Pose** desfaz qualquer prévia.

## Uso por agentes

**Recomendado: MCP no Blender aberto.** Ligue *Agent Bridge* na barra lateral e registre o servidor uma vez:

```bash
claude mcp add motionbridge -- python "E:/Motion Bridge/mcp_server/motionbridge_mcp.py"
```

Detalhes e segurança: [mcp_server/README.md](mcp_server/README.md).

Dentro do Blender (scripts, ferramentas que já controlam o Blender):

```python
import importlib, bpy
name = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
mb = importlib.import_module(name + ".api")
mb.execute({"schema_version": "1.0", "command_id": "c1", "operation": "get_capabilities", "payload": {}})
```

Sem interface, com um arquivo de comandos JSON/JSONL:

```bash
blender --background cena.blend --python scripts/mb_cli.py -- --commands examples/agent_session.jsonl --out respostas.json --save-as saida.blend
```

Fluxo recomendado, contrato completo e códigos de erro: [docs/agent_quickstart.md](docs/agent_quickstart.md) e [docs/api_v1.md](docs/api_v1.md).

## Desenvolvimento

```bash
python scripts/run_all_tests.py --ui
```

Roda tudo: verificação das cópias empacotadas, testes unitários e de contrato (sem Blender), os mesmos testes no
Python embutido do Blender, build + instalação do ZIP num perfil **isolado** + testes de integração + desinstalação,
e a passada de interface do roteiro manual (abre uma janela do Blender por uns 20 s). Nada toca nas suas preferências
reais do Blender.

| Comando | O que faz |
|---|---|
| `python -m unittest discover -s tests/unit -t tests/unit` | testes do core (Python 3.11+, sem dependências) |
| `python -m unittest discover -s tests/contracts -t tests/contracts` | contrato JSON com backend em memória |
| `python scripts/test_in_blender.py` | build, instalação isolada, integração no Blender, desinstalação |
| `python scripts/dev_blender.py -- assets/rig_fixture_a.blend` | abre o Blender com o build atual num perfil de desenvolvimento |
| `blender -b --factory-startup --python scripts/make_fixtures.py` | regenera os rigs de teste a partir de `tests/fixtures/rig_specs.py` |
| `blender -b --factory-startup --python scripts/capture_previews.py` | renderiza as prévias dos gestos (`dist/demo/previews`) |
| `python scripts/sync_core.py` | copia `schemas/` → core → `blender_extension/vendor_core` |

Variável `BLENDER_EXE` ou `--blender` escolhem o executável (há detecção automática, inclusive Steam).

## Estrutura

```text
core/motionbridge_core/   motor puro (sem bpy): schema, rig, hands, gestures, curves, timeline, validation, engine
blender_extension/        extensão: manifesto, adaptadores bpy, UI, api.py e vendor_core/ (cópia gerada do core)
schemas/                  contratos JSON Schema 2020-12 (comando, resposta, perfil de rig, visemas M3)
tests/                    unit/, contracts/, integration_blender/, fixtures/
scripts/                  build, fixtures, testes no Blender, CLI, prévias, passada de UI
docs/                     arquitetura, API, perfil, instalação, agentes, ADRs, relatórios
examples/                 comandos JSON e respostas reais
assets/                   rig_fixture_a.blend, rig_fixture_b.blend (gerados por script)
```

## Licença

Projeto de uso próprio por enquanto; a distribuição ainda não foi decidida. O manifesto declara GPL-3.0-or-later
porque o Blender exige o campo, e o tema só será revisto se o plugin for distribuído. As fixtures são geradas pelos
scripts do projeto.
