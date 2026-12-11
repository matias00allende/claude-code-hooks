#!/usr/bin/env python3
"""
doc_editado_guard.py - hook PreToolUse y PostToolUse de Bash y PowerShell.

Problema: un script generador (python-pptx, python-docx, openpyxl, xlsxwriter) vuelve a escribir un
DOCX, PPTX o XLSX que el usuario edito a mano despues de la ultima generacion, y esos cambios se pierden.

Que hace:
  - PostToolUse: si el comando ejecuto un script generador, guarda el SHA-256 de cada documento de salida
    que existe. Ese es el "ultimo estado generado".
  - PreToolUse: si el comando va a ejecutar un script generador y un documento de salida existe con un
    SHA distinto del ultimo generado (o sin registro), avisa y recomienda trabajar sobre una copia.

Garantias: nunca bloquea (solo additionalContext, sin permissionDecision), nunca falla (ante cualquier
error sale con codigo 0 y sin salida) y no lee el contenido de los documentos mas alla de calcular su hash.
Limite: solo ve documentos nombrados como literal en el script o en el comando; una ruta construida en
tiempo de ejecucion no se detecta.
"""
import hashlib
import json
import os
import re
import sys

ESTADO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state", "doc_generados.json")
SCRIPT_RE = re.compile(r"""(?:^|[\s;&|(])(?:python[\d.]*|py|node)(?:\.exe)?\s+(?:-[A-Za-z]+\s+)*["']?([^\s"';&|]+\.(?:py|js|mjs))""", re.I)
LIBS_RE = re.compile(r"\b(?:pptx|docx|openpyxl|xlsxwriter|pptxgenjs|exceljs)\b", re.I)
ESCRIBE_RE = re.compile(r"\.save\(|\.writeFile\(|\.write\(|\.close\(\)|Workbook\(")
DOC_RE = re.compile(r"""["']([^"'\n]{1,240}\.(?:docx|pptx|xlsx))["']""", re.I)
ARG_RE = re.compile(r"""([^\s"';&|]+\.(?:docx|pptx|xlsx))""", re.I)
MAX_SCRIPT = 400_000


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def cargar():
    try:
        with open(ESTADO, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def guardar(d):
    os.makedirs(os.path.dirname(ESTADO), exist_ok=True)
    tmp = "%s.%d.tmp" % (ESTADO, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, ESTADO)


def a_ruta(p):
    """Convierte /c/Users/... (Git Bash) a C:/Users/..."""
    m = re.match(r"^/([A-Za-z])/(.*)$", p)
    return (m.group(1).upper() + ":/" + m.group(2)) if m else p


def documentos(cmd, cwd):
    """Documentos de salida existentes que un script generador del comando podria reescribir."""
    out = {}
    m = re.search(r"(?:^|[;&]\s*)cd\s+[\"']?([^\"';&|\n]+)", cmd)
    base = a_ruta(m.group(1).strip()) if m else cwd
    if not os.path.isabs(base):
        base = os.path.join(cwd, base)
    for s in SCRIPT_RE.findall(cmd):
        ruta = a_ruta(s)
        ruta = ruta if os.path.isabs(ruta) else os.path.join(base, ruta)
        if not os.path.isfile(ruta) or os.path.getsize(ruta) > MAX_SCRIPT:
            continue
        with open(ruta, encoding="utf-8", errors="ignore") as f:
            txt = f.read()
        if not (LIBS_RE.search(txt) and ESCRIBE_RE.search(txt)):
            continue
        nombres = DOC_RE.findall(txt) + ARG_RE.findall(cmd)
        for n in nombres:
            n = a_ruta(n)
            for cand in ([n] if os.path.isabs(n) else [os.path.join(base, n), os.path.join(os.path.dirname(ruta), n)]):
                if os.path.isfile(cand):
                    out[os.path.normcase(os.path.abspath(cand))] = os.path.basename(ruta)
                    break
    return out


def main():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    if data.get("tool_name") not in ("Bash", "PowerShell"):
        return
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if not cmd or len(cmd) > 20000 or not SCRIPT_RE.search(cmd):
        return
    docs = documentos(cmd, data.get("cwd") or os.getcwd())
    if not docs:
        return
    estado = cargar()
    if data.get("hook_event_name") == "PostToolUse":
        for p in docs:
            estado[p] = sha(p)
        guardar(estado)
        return
    cambiados = [(p, g) for p, g in docs.items() if estado.get(p) != sha(p)]
    if not cambiados:
        return
    lineas = []
    for p, g in cambiados[:5]:
        motivo = "cambio desde la ultima generacion registrada" if p in estado else "existe y no hay registro de que lo haya generado un script"
        lineas.append("- %s (%s; lo reescribiria %s)" % (p.replace("\\", "/"), motivo, g))
    aviso = ("[DOCUMENTO EDITADO] Este comando ejecuta un generador que puede sobrescribir un documento que pudo ser "
             "editado a mano:\n" + "\n".join(lineas) + "\nAntes de continuar: confirmar con el usuario si ese archivo tiene "
             "cambios manuales; si los tiene o hay duda, generar hacia una copia o hacia otro nombre y no sobre el original "
             "(regla: no ejecutar generadores sobre documentos editados a mano).")
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": aviso}}, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass  # El hook nunca debe bloquear ni romper una herramienta
    sys.exit(0)
