#!/usr/bin/env python3
"""
memory_integrity.py - SessionStart hook: verifica integridad de archivos de memoria.

Implementa Context Integrity Validation del framework Zero Trust for AI Agents.
Detecta modificaciones no autorizadas en los archivos de memoria persistente
comparando hashes SHA-256 actuales contra el registro.

Comportamiento:
  - Primera ejecucion: genera el registro de hashes (baseline).
  - Ejecuciones posteriores: compara hashes actuales contra baseline.
  - Si hay discrepancias: imprime advertencia con lista de archivos modificados.
  - No bloquea (exit 0 siempre): la memoria puede cambiar legitimamente durante una sesion.
    El objetivo es detectar cambios externos (poisoning) no cambios del propio Claude.

Cambios del propio Claude: un hook PostToolUse (Write|Edit) propio puede llamar a
record_write() cada vez que Claude escribe un .md de memoria, y eso actualiza el hash
de ese archivo en el registro. Sin ese hook, cada inicio de sesion lista como cambio
externo lo que Claude escribio en la sesion anterior y luego lo acepta como linea base.
Con el, lo que se alerta es lo que NO paso por Write/Edit: scripts por Bash, ediciones
manuales, sincronizacion desde otro equipo.

El registro se guarda en: <memory_dir>/integrity.json
Los archivos monitoreados: todos los *.md en el directorio memory/ de la
sesion ACTIVA. El directorio se resuelve con la misma precedencia que usa
Claude Code para autoMemoryDirectory: settings.json del proyecto local
(<cwd>/.claude/settings.json), settings.json global (~/.claude/settings.json),
y solo si ninguno lo define, el namespace por defecto derivado del cwd - no
un namespace fijo, para no mezclar memoria de equipos distintos. Sin esto, un workspace con
autoMemoryDirectory propio queda monitoreando un directorio vacio en silencio,
indistinguible de "sin cambios".
"""
import sys
import json
import hashlib
import os
import glob

INTEGRITY_NAME = "integrity.json"


def _sanitize_cwd(cwd):
    return cwd.replace(":", "-").replace("\\", "-").replace("/", "-")


def _read_auto_memory_dir(settings_path):
    try:
        with open(settings_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        value = data.get("autoMemoryDirectory")
        if value:
            return os.path.normpath(value)
    except Exception:
        pass
    return None


def _resolve_memory_dir():
    for settings_path in (
        os.path.join(os.getcwd(), ".claude", "settings.json"),
        os.path.join(os.path.expanduser("~"), ".claude", "settings.json"),
    ):
        found = _read_auto_memory_dir(settings_path)
        if found:
            return found
    return os.path.join(
        os.path.expanduser("~"), ".claude", "projects", _sanitize_cwd(os.getcwd()), "memory"
    )


def sha256_file(path):
    """Calcula SHA-256 de un archivo."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def scan_memory_files(memory_dir):
    """Retorna dict {filename: sha256} de todos los .md en memory/."""
    result = {}
    for filepath in glob.glob(os.path.join(memory_dir, "*.md")):
        h = sha256_file(filepath)
        if h:
            result[os.path.basename(filepath)] = h
    return result


def load_baseline(integrity_file):
    """Carga el registro de hashes previo. Retorna None si no existe o esta corrupto."""
    try:
        with open(integrity_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_baseline(integrity_file, hashes):
    """Guarda el registro. Escritura atomica con temporal propio de cada proceso."""
    try:
        os.makedirs(os.path.dirname(integrity_file), exist_ok=True)
        data = {"hashes": hashes, "files_count": len(hashes)}
        tmp = "{}.{}.tmp".format(integrity_file, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, integrity_file)
    except Exception:
        pass


def record_write(file_path):
    """
    Registra en integrity.json el hash de un archivo de memoria que Claude acaba de
    escribir con Write o Edit. Lo puede llamar un hook PostToolUse propio. Solo actua si el archivo
    es un .md ubicado directamente en una carpeta que ya tiene integrity.json (es
    decir, una carpeta de memoria ya monitoreada). Nunca crea un registro nuevo y
    nunca propaga errores. Retorna True si actualizo el registro.
    """
    try:
        if not file_path or not file_path.lower().endswith(".md"):
            return False
        directory = os.path.dirname(os.path.abspath(file_path))
        integrity_file = os.path.join(directory, INTEGRITY_NAME)
        if not os.path.isfile(integrity_file):
            return False
        baseline = load_baseline(integrity_file)
        if baseline is None:
            return False
        hashes = baseline.get("hashes", {})
        if not isinstance(hashes, dict):
            return False
        name = os.path.basename(file_path)
        current = sha256_file(file_path)
        if current is None:
            hashes.pop(name, None)  # el archivo ya no existe
        else:
            hashes[name] = current
        save_baseline(integrity_file, hashes)
        return True
    except Exception:
        return False


def main():
    memory_dir = _resolve_memory_dir()
    integrity_file = os.path.join(memory_dir, INTEGRITY_NAME)
    current = scan_memory_files(memory_dir)
    baseline_data = load_baseline(integrity_file)

    if not current and not os.path.isdir(memory_dir):
        # Directorio inexistente: no es "sin cambios", es que no hay nada que
        # mirar. Silencioso aqui se lee como integridad OK cuando en realidad
        # no se inspecciono nada.
        print(f"[MEMORY-INTEGRITY] Sin archivos que monitorear: {memory_dir} no existe.")

    if baseline_data is None:
        # Primera ejecucion: establecer baseline
        save_baseline(integrity_file, current)
        print(
            f"[MEMORY-INTEGRITY] Baseline establecido: {len(current)} archivos monitoreados "
            f"en {memory_dir}"
        )
        return

    prev = baseline_data.get("hashes", {})
    alerts = []

    # Archivos modificados fuera de Write/Edit
    for fname, current_hash in current.items():
        if fname in prev and prev[fname] != current_hash:
            alerts.append(f"  MODIFICADO fuera de Write/Edit: {fname}")

    # Archivos eliminados
    for fname in prev:
        if fname not in current:
            alerts.append(f"  ELIMINADO: {fname}")

    # Archivos nuevos (puede ser normal - Claude los crea)
    new_files = [f for f in current if f not in prev]

    if alerts:
        print(f"\n{'='*65}")
        print("  MEMORY-INTEGRITY: CAMBIOS NO REGISTRADOS EN LA MEMORIA")
        print(f"{'='*65}")
        for a in alerts:
            print(a)
        if new_files:
            print(f"  Archivos nuevos (esperado si Claude los creo): {', '.join(new_files)}")
        print("  Origen posible: script por Bash, edicion manual o sincronizacion desde otro equipo.")
        print("  Si no los reconoces, revisa el contenido antes de usarlo. El registro se actualiza ahora.")
        print(f"{'='*65}\n")

    # Actualizar baseline para incluir nuevos archivos y hashes actuales
    save_baseline(integrity_file, current)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass  # El hook nunca debe bloquear a Claude por error interno
    sys.exit(0)
