# Regressões

Política do plano (18.4): ao corrigir um bug, primeiro adicione aqui (ou na suíte adequada) uma fixture/teste que
reproduza o problema, confirme que falha, e só então aplique a correção.

Casos encontrados no ciclo 1 e já cobertos nas suítes principais:

- Euler com eixo de flexão fora dos eixos principais desviava ~9° entre chaves esparsas →
  `tests/unit/test_timeline.py::test_euler_non_principal_axis_segments_are_refined`.
- `q_angle` perdia precisão perto de zero (acos) → `tests/unit/test_mathutil.py::test_quaternion_matrix_round_trip`.
- Golden file capturava estado de perfil deixado por outro teste → `test_inspect.py` limpa perfis antes de comparar.
