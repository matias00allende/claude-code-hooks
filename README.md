# Claude Code Hooks

Cinco [hooks de Claude Code](https://docs.claude.com/en/docs/claude-code/hooks)
que agregan avisos deterministas alrededor del agente, según reglas escritas
en código y sin llamar a ningún modelo. Ninguno bloquea: solo agregan
contexto. Son de propósito general, sin dependencias de ningún contexto,
credencial ni dato de una organización específica, y solo usan la biblioteca
estándar de Python 3.9 o superior.

Un hook mal registrado puede dejar a Claude Code sin herramientas. Respalda
`~/.claude/settings.json` antes de registrar cualquiera y prueba cada comando.

## Catálogo

| Hook | Evento | Qué hace |
|---|---|---|
| [`agent_delegation_guard.py`](hooks/agent_delegation_guard.py) | `PreToolUse` (`Agent`) | Revisa el prompt de cada subagente: falta de `model`, rutas relativas, falta de criterio de aceptación y de entregable. Cuenta las delegaciones de la sesión, detecta una misma tarea repetida muchas veces y avisa de dos agentes que escriben el mismo archivo. |
| [`doc_editado_guard.py`](hooks/doc_editado_guard.py) | `PreToolUse` y `PostToolUse` (`Bash`, `PowerShell`) | Avisa antes de ejecutar un script que regenera un DOCX, PPTX o XLSX que alguien editó a mano después de la última generación. |
| [`memory_integrity.py`](hooks/memory_integrity.py) | `SessionStart` | Guarda el SHA-256 de cada archivo de la memoria persistente y avisa al iniciar si alguno cambió por fuera de Claude Code (edición manual, script, sincronización). |
| [`redaccion_prompt.py`](hooks/redaccion_prompt.py) | `UserPromptSubmit` | Cuando el pedido es un texto que otra persona va a leer, recuerda las reglas de la skill `redactar`. No repite el aviso antes de 30 minutos. |
| [`redaccion_lint.py`](hooks/redaccion_lint.py) | `PostToolUse` (`Write`, `Edit`) | Pasa el linter de la skill `redactar` sobre el texto recién escrito y avisa solo si hay hallazgos que valga la pena corregir. |

Los dos hooks de redacción requieren la skill `redactar` de
[`claude-code-skills-toolkit`](https://github.com/matias00allende/claude-code-skills-toolkit)
instalada en `~/.claude/skills/redactar/`.

Los hooks que pertenecen a una sola skill se distribuyen con ella:
[`session-audit-skill`](https://github.com/matias00allende/session-audit-skill)
trae el control antes de compactar y
[`control-escritorio-skill`](https://github.com/matias00allende/control-escritorio-skill)
trae el guardián de Windows-MCP.

`tools/testigo_ejecucion.py` es un script auxiliar: sirve para comprobar que un
modelo externo ejecutó de verdad un comando delegado y no solo leyó el código.
`agent_delegation_guard.py` lo sugiere cuando detecta ese tipo de delegación.

## Instalación

### Como plugin

Desde una sesión de Claude Code:

```
/plugin marketplace add matias00allende/claude-code-skills-toolkit
/plugin install hooks-aviso@matias-allende
```

El plugin registra los cinco hooks al instalarse (`hooks/hooks.json`), sin
editar `settings.json`; se desactivan con `/plugin disable hooks-aviso`. Los
comandos llaman a `python`, que debe estar en el `PATH`. `redaccion_lint.py`
busca el linter en `~/.claude/skills/redactar/scripts`: si `redactar` se instaló
como plugin y no por copia, indica su carpeta `scripts` en la variable de
entorno `REDACCION_LINTER_DIR`; sin ella, ese hook no hace nada.

### Por copia

1. Copia los hooks que quieras a `~/.claude/hooks/`.
2. Respalda `~/.claude/settings.json`.
3. Agrega las entradas del hook a `settings.json`. El archivo
   [`settings-ejemplo.json`](settings-ejemplo.json) trae las cinco; copia solo
   las que uses y, si ya tienes hooks en un evento, agrégalas a la lista
   existente en vez de reemplazarla.
4. Abre una sesión nueva y comprueba que las herramientas siguen funcionando.

En Windows, si `python` no está en el `PATH` del shell que usa Claude Code,
reemplaza `python` por la ruta completa del intérprete.

## Comportamiento ante errores

Los cinco salen siempre con código 0: ante un error propio no hacen nada.

## Límites

- Son heurísticas con falsos positivos posibles; por eso avisan en vez de
  bloquear.
- `doc_editado_guard.py` solo ve documentos nombrados de forma literal en el
  script o en el comando.
- `memory_integrity.py` detecta cambios, no decide si son legítimos.

## Autor

Matías Allende
[LinkedIn](https://www.linkedin.com/in/matiasallende/) · [GitHub](https://github.com/matias00allende)

## Licencia

MIT. Ver [LICENSE](LICENSE).
