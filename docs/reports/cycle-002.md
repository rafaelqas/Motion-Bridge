# Relatório do ciclo 2 (modelo do item 24.3 do plano)

**Ciclo / commit:** ciclo 2, branch `cycle-2`: fechamento do M1 (`71d9d0f`, tag `v0.1.0`) e M2 completo (tag `v0.2.0`).

**Blender e SO testados:** Blender 5.3.0 (Python 3.13.13) em Windows 10 Pro 10.0.19045. Core também em CPython
3.12.10. Linux e macOS não foram testados.

## Requisitos RF cobertos

| RF | Situação | Evidência |
|---|---|---|
| RF-013 spread, oposição do polegar, relaxamento | **ok** | spread lateral sem sair do plano da palma nos rigs A/B/C e nos dois lados; oposição monotônica; pinça a 1,1 mm (1,3 % do indicador) medida na cena do Blender |
| RF-014 calibração assistida de rig alternativo | **ok** | mesmo JSON nos rigs A (T-pose), B (Mixamo, A-pose, Euler) e C (**Rigify** gerado pelo Blender, controles FK); assistente na UI |
| RF-015 edição/substituição por `operation_id` | **ok** | idempotência também para operações com várias batidas (`count`, `wave_fingers`); remoção da operação inteira |
| RF-016 camadas e colisão lógica de canais | **ok** | `blend` (com peso) e `schedule_after`, nos commits e dentro de um plano |
| DoD M2: cross-rig, migração de perfil, conflitos | **ok** | `test_m2_demo.py` (3 rigs), perfil 1.0 real da v0.1.0 estendido com backup, testes de conflito |

## Testes executados

| Comando | Resultado |
|---|---|
| `python scripts/run_all_tests.py --ui` | todas as suítes **PASS** ([resumo](cycle-002/test-summary.json)) |
| ↳ unit (CPython 3.12.10) | 77/77 |
| ↳ contratos | 37/37 |
| ↳ core no Python do Blender 3.13.13 | 114/114 |
| ↳ integração no Blender 5.3.0 (ZIP instalado em perfil isolado) | 35/35 + desinstalação limpa |
| ↳ passada de UI numa janela real | 22/22 passos ([resumo](cycle-002/summary.json)) |
| `mb_cli.py` com `examples/m2_agent_session.jsonl` | 8/8 (contrato 1.1) |
| `mb_cli.py` com `examples/agent_session.jsonl` (comandos 1.0) | 11/11 no motor 0.2.0 |

### Métricas (Blender 5.3.0)

| Medida | Valor |
|---|---|
| Pinça na cena (rig A) | 1,07 mm entre as pontas (1,26 % do indicador) |
| Contato ajustado no Rigify | 6,2 % do indicador (só ossos, sem malha) |
| Ponta deformante do indicador no punho (Rigify, `DEF-f_index.03.L`) | move 11,6 cm |
| Fidelidade das chaves, demo M2 nos 3 rigs | ≤ 1,70° (tolerância 2,5°) |
| Maior passo angular por frame na demo M2 | 17,9° (limite 30°) |
| Calibração completa | 1,7–2,6 s na primeira vez; 0,2–0,5 s com cache |
| Sessão M2 (26 clips, 9 operações) | 2052 chaves em 60 F-curves |

### Evidência visual

Rig A e Rigify, colunas: spread, relaxed, pinch, ok, peace, grip. Linha de cima: palma; de baixo: lado do polegar. No
Rigify a malha segue os ossos `DEF-`, ou seja, o que se vê é o rig de controle funcionando.

![rig A](cycle-002/contact_sheet_m2_rig_fixture_a.png)
![Rigify](cycle-002/contact_sheet_m2_rig_fixture_c.png)

UI: oferta de upgrade de um perfil 0.1.0, sliders de spread e preset de pinça.

![upgrade](cycle-002/01_upgrade_offer.png)
![spread](cycle-002/09_spread_sliders.png)
![pinça](cycle-002/11_preset_pinch.png)

## Artefato instalável

`dist/motionbridge-0.2.0.zip` (gerado por `python scripts/build_extension.py`, com `.sha256`). Demos em `dist/demo/`
(`motionbridge_m2_demo_rig_fixture_{a,b,c}.blend`).

## Limitações reais

- A passada de UI é automatizada. Ninguém avaliou a interface com olhos de usuário (o controle de tela não foi
  autorizado nesta sessão).
- Contato e oposição são medidos nas pontas dos ossos, não na malha; oposição com confiança `medium`.
- Do Rigify, só os controles FK são usados (não o "master" de curl por escala). Auto-Rig Pro e outros rigs comerciais
  não foram testados.
- `count` muito rápido passa do limite de continuidade (a validação aponta, como deve).
- Sobreposições com `blend` e janelas diferentes (stagger × relax) aumentam a contagem de chaves.
- Strings novas da UI só em inglês (tradução pt-BR parcial).

## Problemas em aberto por severidade

- **Média:** avaliação humana da UI do M2 (assistente de mapeamento e presets).
- **Baixa:** desempenho do commit com muitas operações (0,2–0,3 s por commit na demo M2, porque tudo é rebakeado).
- **Baixa:** tradução pt-BR das strings novas.

## Próxima tarefa mais curta, com critério de aceite

**MB-004 — iniciar o M4 (ponte para agentes).** Botão *Start Agent Bridge* com servidor só em loopback, token por
sessão e fila consumida na thread principal; sidecar MCP fora do Blender traduzindo ferramentas para os comandos 1.1.
Aceite: um agente externo roda o fluxo C7 (`examples/m2_agent_session.jsonl`) ponta a ponta sem acessar `bpy`, e a
desativação da extensão fecha o servidor sem deixar threads.
