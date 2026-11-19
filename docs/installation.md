# Instalação

## Versões

| Blender | Estado |
|---|---|
| 5.3.0 (Windows 10) | **suportado e testado** (`blender_version_min = "5.3.0"`): build, validação, instalação, integração (27 testes), passada de UI automatizada, desinstalação |
| 4.5 LTS, 5.0–5.2 | fora do escopo por enquanto (decisão do mantenedor). A API de Actions com slots existe desde o 4.4, mas nada foi testado, então o manifesto recusa a instalação nessas versões |
| Linux / macOS | não testados |

O core (Python puro) também passa nos testes em CPython 3.11.15 e 3.12.10, além do 3.13.13 embutido no Blender 5.3.

## A partir do ZIP

1. `python scripts/build_extension.py` (gera `dist/motionbridge-0.1.0.zip` e `.sha256`; usa o validador oficial
   `blender --command extension validate`).
2. Blender → *Edit → Preferences → Get Extensions* → menu ⌄ → *Install from Disk…* → escolha o ZIP.
3. A aba **MotionBridge** aparece na barra lateral do Viewport 3D (`N`).

Pela linha de comando (instala no repositório local `user_default`):

```bash
blender --command extension install-file -r user_default -e dist/motionbridge-0.1.0.zip
```

## Desinstalação

Preferências → Get Extensions → MotionBridge → *Uninstall*, ou:

```bash
blender --command extension remove motionbridge
```

Desativar a extensão restaura qualquer prévia ativa e remove classes, propriedades e handlers. Arquivos `.blend`
continuam tocando as animações gravadas sem a extensão (são keyframes normais).

## Permissões

O manifesto declara apenas `files` (perfis, comandos JSON e relatórios). Não há acesso à rede nem instalação de
dependências em tempo de execução.

## Perfil isolado para desenvolvimento

`python scripts/dev_blender.py -- <args do blender>` instala o build atual em `build/dev_profile`
(`BLENDER_USER_RESOURCES`) e abre o Blender: suas preferências e extensões reais não são tocadas.
