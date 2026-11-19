# Relatório do ciclo 3 (modelo do item 24.3 do plano)

**Ciclo / commit:** ciclo 3, no `master`: teste em personagem real e M4 (ponte para agentes), versão 0.3.0.

**Blender e SO testados:** Blender 5.3.0 em Windows 10 Pro 10.0.19045.

## Teste num personagem real

Modelo enviado pelo mantenedor: `cat-hatsune-miku.zip`, um GLB com esqueleto humanoide VRM de 110 ossos. Ele foi
importado num `.blend` de trabalho (`build/models/`, fora do repositório) e o original não foi tocado.

| Achado | Resultado |
|---|---|
| Detecção | 10/10 dedos certos, incluindo `little_*` como mínimo, e mão = `hand.L/R` |
| Nomes `proximal/intermediate/distal` não contavam como numeração (todos `medium`) | **corrigido**: dedos longos `high` |
| O modelo veio com animação própria (`ArmatureAction`, 60 frames, dedos incluídos) | o MotionBridge **recusou** sobrescrever (`CHANNEL_CONFLICT`), como deve; o teste usou uma cópia sem essa animação |
| 10 gestos gravados e validados | fidelidade 1,9°, sem violações |
| Oposição do polegar | confiança `low` (o polegar alcança só 19 % do indicador). Ainda assim a pinça visual fecha na malha |

![Miku](cycle-003/contact_sheet_miku.png)

## Requisitos cobertos (M4)

| RF / tarefa do plano | Situação | Evidência |
|---|---|---|
| RF-021 servidor MCP local com operações tipadas; agente externo faz o C7 | **ok** | `scripts/e2e_mcp.py`: 21/21 no Blender real |
| Ponte com sessão/token e fila thread-safe | **ok** | `test_bridge.py` (9) e o passo de UI `agent_bridge_ui_timer` |
| Dry-run, prévia e commit pelas ferramentas | **ok** | e2e |
| Relatórios geométricos | **ok** | `motionbridge_validate_animation` (limites, continuidade, tempo, fidelidade) |
| Captura de frames sob demanda | **ok** | `motionbridge_capture_frame` devolve PNG |
| Entradas inválidas, reentrância e limites | **ok** | token errado, argumentos inválidos, comando bruto inválido, fila, timeout, 1 MiB |
| Fechamento limpo ao desativar | **ok** | porta fechada e arquivo de conexão removido |
| Guia de uso por agentes | **ok** | [mcp_server/README.md](../../mcp_server/README.md), [agent_quickstart](../agent_quickstart.md) |

## Testes executados

`python scripts/run_all_tests.py --ui`: todas as suítes **PASS**. 88 unitários, 37 de contrato, 125 do core no
Python do Blender, 35 de integração, 21 verificações MCP de ponta a ponta e 23 passos de UI. Primeira chamada pela
ponte: 0,04 s; captura de 256 px: cerca de 1 s.

## Limitações reais

- A interface continua testada só por automação.
- Personagens que já têm animação nos dedos não aceitam o MotionBridge nesses canais (proteção do plano). Hoje é
  preciso tirar ou desativar essa animação à mão; uma opção explícita de "camada por cima" seria trabalho futuro.
- No personagem real, a oposição do polegar ficou `low`.
- A ponte não salva o arquivo; salvar continua sendo decisão da pessoa.
- Servidor MCP testado por um cliente programático que fala o protocolo, não por um cliente Claude real nesta sessão.

## Próxima tarefa mais curta, com critério de aceite

**MB-005 — usar a ponte com um cliente MCP real.** Registrar o servidor no Claude Code
(`claude mcp add motionbridge -- python "E:/Motion Bridge/mcp_server/motionbridge_mcp.py"`), ligar a ponte no
Blender com um personagem e pedir uma sequência de gestos em linguagem natural. Aceite: o agente conclui sem scripts,
confere o resultado por `capture_frame`, e a pessoa aprova a animação no Blender.
