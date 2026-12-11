#!/usr/bin/env python3
"""
redaccion_lint.py - hook PostToolUse (matcher Write|Edit) de Claude Code.

Pasa el linter editorial de la skill `redactar` (scripts/linter_redaccion.py) sobre el texto que
Claude acaba de escribir cuando es un documento para otra persona:
  - .md .txt .html .htm .eml: el contenido escrito (Write) o el new_string (Edit).
  - .py que genera PPTX o DOCX (importa pptx o docx): las cadenas largas del script.

Solo avisa si hay algo que valga la pena corregir (ver debe_avisar en el linter):
un hallazgo critico, dos altos, o cinco entre altos y medios. Los avisos de raya larga
se omiten aqui. Nunca bloquea.

Excluye archivos que no son prosa para lectores: memoria, configuracion, CLAUDE.md,
SKILL.md, README, el catalogo de redaccion (contiene ejemplos malos a proposito) y
rutas temporales.

Busca el linter en ~/.claude/skills/redactar/scripts; otra ruta se indica con la
variable de entorno REDACCION_LINTER_DIR. Si no lo encuentra, no hace nada.
"""
import ast
import json
import os
import sys

RUTA_LINTER = os.environ.get("REDACCION_LINTER_DIR") or os.path.join(
    os.path.expanduser("~"), ".claude", "skills", "redactar", "scripts")
MIN_PALABRAS = 40
MAX_BYTES = 2 * 1024 * 1024
MOSTRAR = 6

EXT_TEXTO = {".md", ".txt", ".html", ".htm", ".eml"}
OMITIR_PARTES = ("/node_modules/", "/.git/", "/temp/", "/__pycache__/", "/memory/", "/.claude/",
                 "/redaccion/", "/skills/")
OMITIR_NOMBRES = {"claude.md", "skill.md", "memory.md", "readme.md", "wip.md", "changelog.md", "codex.md"}


def _cadenas_de_python(codigo):
    """Cadenas largas de un script que genera PPTX/DOCX (el texto que ira al documento)."""
    if "pptx" not in codigo and "docx" not in codigo:
        return ""
    try:
        arbol = ast.parse(codigo)
    except SyntaxError:
        return ""
    partes = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str):
            v = nodo.value.strip()
            if len(v.split()) >= 12 and " " in v and "\\" not in v[:3]:
                partes.append(v)
    return "\n\n".join(partes)


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    if data.get("tool_name") not in ("Write", "Edit"):
        return
    ti = data.get("tool_input", {}) or {}
    ruta = ti.get("file_path", "")
    if not ruta:
        return
    norm = ruta.replace("\\", "/").lower()
    if any(p in norm for p in OMITIR_PARTES) or os.path.basename(norm) in OMITIR_NOMBRES:
        return
    ext = os.path.splitext(norm)[1]
    escrito = ti.get("content", "") if data.get("tool_name") == "Write" else ti.get("new_string", "")
    if not escrito or len(escrito) > MAX_BYTES:
        return
    if ext in EXT_TEXTO:
        texto = escrito
    elif ext == ".py":
        texto = _cadenas_de_python(escrito)
    else:
        return
    if len(texto.split()) < MIN_PALABRAS:
        return

    sys.path.insert(0, RUTA_LINTER)
    try:
        import linter_redaccion as lr
    except Exception:
        return
    res = lr.analizar(texto, "auto", sin_guiones=True, ext=ext)
    if not lr.debe_avisar(res):
        return

    c = res["conteo"]
    lineas = ["[REDACCION] {}: {} critica, {} alta, {} media (genero {}).".format(
        os.path.basename(ruta), c["critica"], c["alta"], c["media"], res["genero"])]
    for h in res["hallazgos"][:MOSTRAR]:
        lineas.append("- [{}] {}: \"{}\" -> {}".format(h["id"], h["severidad"], h["fragmento"][:90], h["accion"]))
    if len(res["hallazgos"]) > MOSTRAR:
        lineas.append("- ... {} mas (linter_redaccion.py analizar <archivo>).".format(
            len(res["hallazgos"]) - MOSTRAR))
    lineas.append("Corregir lo critico y lo alto sin perder ni inventar datos; lo medio, con criterio segun el lector. "
                  "Es una revision de calidad, no de autoria. Revision completa: /redactar.")
    sys.stdout.write(json.dumps({
        "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "\n".join(lineas)}
    }, ensure_ascii=True))


try:
    main()
except Exception:
    pass  # El hook nunca debe bloquear a Claude
sys.exit(0)
