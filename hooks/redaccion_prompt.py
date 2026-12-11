#!/usr/bin/env python3
"""
redaccion_prompt.py - hook UserPromptSubmit de Claude Code.

Cuando el usuario pide redactar, preparar, corregir o responder un texto que otra
persona va a leer (informe, presentacion, correo, mensaje, oficio, minuta, etc.),
inyecta un recordatorio breve de las reglas de redaccion (skill /redactar).

Condicion: el prompt menciona un tipo de documento Y un verbo de trabajo sobre texto.
Para no repetir ruido en una sesion larga, solo reinyecta si pasaron mas de 30 minutos
desde el ultimo aviso de esa sesion.

Nunca bloquea: ante cualquier error sale en silencio con codigo 0.
Requiere la skill `redactar` (repo claude-code-skills-toolkit).
"""
import json
import os
import re
import sys
import tempfile
import time

VENTANA_SEGUNDOS = 30 * 60

DOCUMENTO = re.compile(
    r"\b(informes?|presentaci[oó]n(?:es)?|diapositivas?|slides?|pptx?|correos?|e-?mails?|mails?|mensajes?|oficios?|"
    r"memo(?:rando|randos)?|minutas?|actas?|comunicados?|cartas?|borradores?|borrador|whitepapers?|papers?|propuestas?|"
    r"res[uú]menes|resumen|gui[oó]n(?:es)?|posts?|publicaci[oó]n(?:es)?|linkedin|whatsapp|respuestas?|textos?|"
    r"documentos?|discursos?|speech|notas?\s+de\s+prensa|art[ií]culos?)\b", re.I)
# Documentacion tecnica de proyecto: la cubre la skill /doc, no /redactar.
DOC_TECNICA = re.compile(r"\breadme\b|\bdocumenta(?:r|me|lo|la)?\b|documentaci[oó]n t[eé]cnica|knowledge\.md", re.I)
ACCION = re.compile(
    r"\b(redact\w*|escrib\w*|prepar\w*|genera\w*|cre[ae]\w*|arm[ae]\w*|mejor\w*|revis\w*|corrig\w*|respond\w*|"
    r"resum\w*|elabor\w*|reescrib\w*|ajust\w*|pul[ei]\w*|traduc\w*|haz|hazme|dame|necesito|quiero|borrador|"
    r"contest\w*|propon\w*|sugi\w*)\b", re.I)

RECORDATORIO = (
    "[REDACCION] Este pedido produce un texto que otra persona va a leer. OBLIGATORIO: la primera accion de esta "
    "respuesta es invocar la skill redactar con la herramienta Skill; "
    "sus instrucciones traen el flujo completo. Resumen de sus reglas:\n"
    "1) Partir por la decision, el pedido o el hallazgo; no anunciar lo que se va a decir.\n"
    "2) Cada afirmacion con dato, responsable, fecha o fuente. Si falta informacion, preguntar o marcar "
    "'por confirmar'; nunca inventar cifras, citas, experiencias ni causas.\n"
    "3) Sin relleno: preambulos, 'cabe destacar', contrastes 'no solo X sino Y', triadas, elogios, "
    "cierres que repiten, adjetivos de importancia sin cifra.\n"
    "4) Registro segun el lector: correo breve y directo; informe con evidencia y limites; una idea por diapositiva.\n"
    "5) Tildes y enie correctas; solo guion simple '-'.\n"
    "6) Antes de entregar: pasar el linter de la skill (`scripts/linter_redaccion.py analizar <archivo>`) y, si se edita "
    "un texto existente, `linter_redaccion.py fidelidad <original> <editado>`.\n"
    "El linter mide calidad e integridad; nunca afirmar ni insinuar si un texto es humano o de IA, ni intentar "
    "'pasar detectores'."
)


def _estado(session_id):
    seguro = re.sub(r"[^A-Za-z0-9_-]", "", session_id or "sin_sesion")[:64] or "sin_sesion"
    return os.path.join(tempfile.gettempdir(), "claude_redaccion_" + seguro)


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    prompt = data.get("prompt") or ""
    if not prompt or len(prompt) > 20000:
        return
    _ini = prompt.lstrip()[:400].lower()
    if (_ini.startswith("another claude session sent a message") or "<agent-message" in _ini or "<cross-session-message" in _ini
            or _ini.startswith("[system notification") or "<task-notification" in _ini):
        return  # informe de un subagente o notificacion automatica: no es un pedido del usuario
    if DOC_TECNICA.search(prompt):
        return
    if not (DOCUMENTO.search(prompt) and ACCION.search(prompt)):
        return
    marca = _estado(data.get("session_id"))
    ahora = time.time()
    try:
        if ahora - os.path.getmtime(marca) < VENTANA_SEGUNDOS:
            return
    except OSError:
        pass
    try:
        with open(marca, "w") as f:
            f.write(str(int(ahora)))
    except OSError:
        pass
    sys.stdout.write(json.dumps({
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                               "additionalContext": RECORDATORIO}
    }, ensure_ascii=True))


try:
    main()
except Exception:
    pass  # El hook nunca debe bloquear a Claude
sys.exit(0)
