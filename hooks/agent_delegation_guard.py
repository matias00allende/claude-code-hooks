#!/usr/bin/env python3
"""
agent_delegation_guard.py - PreToolUse hook (matcher: "Agent")

Controles (la numeracion conserva la del diseno original; todos son avisos):

  2. Conteo de invocaciones Agent por sesion, con alerta en 100/150 y advertencia
     persistente desde ~190 (limite duro real de Claude Code: 200/sesion).
  3. Heuristica de granularidad: advierte (NUNCA bloquea) si el prompt del
     subagente es corto y sin estructura de pasos multiples, sugiriendo ejecutar
     directo con Bash/Read/Grep en vez de delegar.
  4. Deteccion de campana estancada (agregado 2026-08-24): advierte si la misma
     descripcion de tarea (campo "description" de la llamada Agent) se repite
     muchas veces en pocas horas dentro de la misma sesion - senal de una
     campana de troubleshooting que no converge (caso real: 140 llamadas Agent en 11
     dias sin resolver ninguno de los problemas que la motivaron). Es generico: se activa
     por repeticion de descripcion, sin importar el proyecto, servidor o sistema
     concreto - no depende de que se delegue nada sobre un caso especifico.

Patron de salida moderno (2026): SIEMPRE sys.exit(0). Para agregar contexto sin
bloquear, se imprime a stdout un JSON con hookSpecificOutput.additionalContext, sin
permissionDecision. Hasta el 2026-11-25 enviaba permissionDecision "allow", que es
una decision de permiso y no corresponde a un hook informativo: la autorizacion de
la llamada Agent queda en el flujo normal de permisos. Este hook NUNCA usa "deny": ambos
controles son puramente informativos por diseno explicito - una heuristica de
granularidad con falsos positivos esperables no debe poder bloquear un Agent real.

Fail-open total: cualquier error de lectura/escritura del archivo de estado se
traga en silencio. El limite duro de 200 lo impone Claude Code, no este hook -
este hook solo avisa antes de llegar ahi.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

STATE_DIR = os.path.join(os.path.expanduser("~"), ".claude", "state")
STATE_FILE = os.path.join(STATE_DIR, "agent_delegation_counts.json")

TIER1 = 100
TIER2 = 150
TIER3 = 190
HARD_LIMIT = 200

GRANULARITY_MIN_CHARS = 350
LIST_MARKER_RE = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+")

CAMPAIGN_REPEAT_THRESHOLD = 5
CAMPAIGN_WINDOW_HOURS = 3
WHITESPACE_RE = re.compile(r"\s+")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        # Fallo abierto: estado ilegible/inexistente -> arrancar limpio.
        return {}


def save_state(state):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp_path = STATE_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp_path, STATE_FILE)  # rename atomico (Windows y POSIX)
    except Exception:
        # Nunca romper la sesion por un error de disco/permisos.
        pass


def count_alert_message(entry):
    """Muta entry['last_alert_tier'] cuando corresponde. Retorna str o None."""
    count = entry["count"]
    tier = entry.get("last_alert_tier", 0)

    if count >= TIER3:
        # Persistente: se emite en CADA llamada desde ~190, a diferencia de los
        # tiers 1/2 que se emiten una sola vez al cruzar el umbral. Desactivar el
        # hook y seguir igual no resuelve el limite: este aviso empuja a cerrar la
        # sesion y continuar en una nueva.
        entry["last_alert_tier"] = 3
        return (
            "[LIMITE AGENT] {}/{} subagentes en esta sesion. Quedan {} antes del "
            "limite duro. No conviene 'destrabar y seguir igual'. "
            "Recomendado: crear checkpoint ahora y continuar en sesion nueva."
        ).format(count, HARD_LIMIT, max(HARD_LIMIT - count, 0))

    if count >= TIER2 and tier < 2:
        entry["last_alert_tier"] = 2
        return (
            "[AVISO] {}/{} subagentes en esta sesion (umbral 150). Considera "
            "consolidar las tareas restantes o planificar un checkpoint pronto."
        ).format(count, HARD_LIMIT)

    if count >= TIER1 and tier < 1:
        entry["last_alert_tier"] = 1
        return (
            "[AVISO] {}/{} subagentes en esta sesion (umbral 100). Revisa si cada "
            "delegacion es necesaria o conviene agrupar pasos en un solo subagente."
        ).format(count, HARD_LIMIT)

    return None


def granularity_warning(tool_input):
    prompt = (tool_input or {}).get("prompt", "") or ""
    stripped = prompt.strip()
    if len(stripped) >= GRANULARITY_MIN_CHARS:
        return None
    if LIST_MARKER_RE.search(stripped):
        return None
    return (
        "[GRANULARIDAD] El prompt de este subagente es corto ({} caracteres) y no "
        "muestra pasos multiples (sin bullets/numeracion). Podria ser una sola "
        "invocacion de herramienta (Bash/Read/Grep) ejecutable directo, sin levantar "
        "un subagente completo. Es una heuristica con falsos positivos esperables: "
        "evalua, no es un bloqueo."
    ).format(len(stripped))


ABS_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|~[\\/]|(?<![\w.])/(?:home|usr|etc|var|opt|mnt)/)")
RETURN_HINT_RE = re.compile(
    r"(?i)\b(retorn|devuelv|devolv|entreg|report|responde|resum|lista|inform|return|output|salida|formato)"
)


ACCEPT_HINT_RE = re.compile(
    r"(?i)(criterio|aceptaci[oó]n|verific|comprueb|evidenc|cita\b|citas\b|con cita|prueba[s]? |demuestr|acceptance|verify)"
)
LIMIT_HINT_RE = re.compile(
    r"(?i)(no modifi|solo lectura|s[oó]lo lectura|restricci|no toques|no edites|no ejecut|no instal|no escrib|"
    r"l[ií]mite|unicamente|[uú]nicamente|read-only|do not modify|sin modificar|no uses)"
)
BUILTIN_SIN_MODELO = {"explore", "plan"}


def prompt_quality_warning(tool_input):
    """Control 5 (2026-11-10, origen: Prompt Engineering Playbook GovTech, CO-STAR:
    contexto y formato de respuesta explicitos). Verifica de forma determinista las
    reglas basicas para delegar: model explicito, rutas absolutas y que se
    indique que debe retornar el subagente. Solo avisa; nunca bloquea."""
    ti = tool_input or {}
    prompt = (ti.get("prompt", "") or "").strip()
    if not prompt:
        return None
    issues = []
    model = (ti.get("model", "") or "").strip().lower()
    # Un fork hereda siempre el modelo del padre y descarta el parametro 'model'.
    is_fork = (ti.get("subagent_type", "") or "").strip().lower() == "fork"
    tipo = (ti.get("subagent_type", "") or "").strip().lower()
    if not model and tipo in BUILTIN_SIN_MODELO:
        issues.append(
            "subagente integrado '{}' sin 'model': los integrados Explore y Plan pueden usar su propio modelo "
            "(incluso el de mayor costo) y no respetar CLAUDE_CODE_SUBAGENT_MODEL; pasar model explicito (haiku o sonnet)".format(tipo)
        )
    elif not model and not is_fork:
        issues.append(
            "falta el parametro 'model' (conviene fijarlo en cada subagente; "
            "haiku para lo mecanico, sonnet para analisis/codigo, opus para arquitectura; "
            "si se omite decide la definicion del agente o el modelo heredado)"
        )
    elif "fable" in model:
        issues.append(
            "model 'fable': es el modelo de mayor costo; usarlo en un subagente solo si el usuario lo pidio de forma explicita"
        )
    # Los prompts muy cortos ya los cubre el control de granularidad.
    if len(prompt) >= GRANULARITY_MIN_CHARS:
        if not ABS_PATH_RE.search(prompt):
            issues.append(
                "el prompt no contiene rutas absolutas (el subagente no ve la conversacion; "
                "si no trabaja con archivos, ignorar)"
            )
        if not RETURN_HINT_RE.search(prompt):
            issues.append(
                "el prompt no dice que debe retornar el subagente (formato y contenido de "
                "la respuesta); sin eso la verificacion del resultado es mas dificil"
            )
        # Control 10 (2026-11-30): contrato de delegacion.
        if not ACCEPT_HINT_RE.search(prompt):
            issues.append(
                "el contrato no trae criterio de aceptacion ni la evidencia exigida (como sabra el "
                "subagente que termino y como lo comprobaras tu)"
            )
        if not LIMIT_HINT_RE.search(prompt):
            issues.append(
                "el contrato no fija limites (que no puede modificar, ejecutar o instalar; solo lectura "
                "si corresponde); la prosa sola no basta para acciones riesgosas: restringe herramientas"
            )
    if not issues:
        return None
    return (
        "[PROMPT-SUBAGENTE] Revisar antes de delegar: " + "; ".join(issues) + ". "
        "Heuristica con falsos positivos posibles: es un aviso, no un bloqueo."
    )


def normalize_description(description):
    return WHITESPACE_RE.sub(" ", (description or "").strip().lower())


def campaign_warning(entry, tool_input, now):
    """Muta entry['campaigns'][desc_norm] con timestamps recientes (podados al
    ultimo CAMPAIGN_WINDOW_HOURS). Retorna un str si la misma descripcion de
    tarea se repitio CAMPAIGN_REPEAT_THRESHOLD veces o mas dentro de esa
    ventana, o None si no hay descripcion o no se alcanza el umbral."""
    desc_norm = normalize_description((tool_input or {}).get("description", ""))
    if not desc_norm:
        return None

    campaigns = entry.setdefault("campaigns", {})
    timestamps = campaigns.get(desc_norm, [])
    timestamps.append(now.isoformat())

    cutoff = now.timestamp() - CAMPAIGN_WINDOW_HOURS * 3600
    kept = []
    for ts in timestamps:
        try:
            if datetime.fromisoformat(ts).timestamp() >= cutoff:
                kept.append(ts)
        except Exception:
            continue

    if kept:
        campaigns[desc_norm] = kept
    else:
        campaigns.pop(desc_norm, None)

    if len(kept) < CAMPAIGN_REPEAT_THRESHOLD:
        return None

    return (
        "[CAMPANA] La descripcion de este subagente ('{}') se repite {} veces "
        "en las ultimas {}h de esta sesion. Puede ser una campana estancada "
        "(troubleshooting largo que no converge, terminando en reemplazo del "
        "sistema sin resolver nada). Fija un criterio de corte medible "
        "(maximo de intentos/horas) antes de escalar a decision humana, en vez "
        "de seguir reintentando igual."
    ).format(desc_norm, len(kept), CAMPAIGN_WINDOW_HOURS)


CONFLICT_WINDOW_MIN = 30
WRITE_HINT_RE = re.compile(
    r"(?i)\b(escrib\w+|guard\w+|cre[ae]\w*|gener\w+|edit\w+|modific\w+|actualiz\w+|entregable|deja\w*|"
    r"write|save|create|edit|update|output)\b")
FILE_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|~[\\/]|\.{0,2}/)?[\w\-.\\/]+\.(?:md|json|jsonl|py|txt|html|css|js|ts|csv|ya?ml|sh|ps1|toml|docx|xlsx|pptx)\b")


def write_targets(prompt):
    """Rutas de archivo que el prompt pide escribir: las que comparten linea con un verbo de escritura."""
    out = set()
    for linea in (prompt or "").splitlines():
        if not WRITE_HINT_RE.search(linea):
            continue
        for m in FILE_PATH_RE.finditer(linea):
            ruta = m.group(0).replace("\\", "/").lower().rstrip(".")
            if "/" in ruta or ruta.count(".") == 1:
                out.add(ruta)
    return out


def misma_ruta(a, b):
    """True si dos rutas normalizadas nombran el mismo archivo: iguales, o una es el final de la otra en un limite
    de carpeta (relativa frente a absoluta). Un nombre suelto sin carpeta solo coincide consigo mismo."""
    a, b = (a[2:] if a.startswith("./") else a), (b[2:] if b.startswith("./") else b)
    if a == b:
        return True
    corta, larga = (a, b) if len(a) < len(b) else (b, a)
    return "/" in corta and larga.endswith("/" + corta)


EJECUTAR_RE = re.compile(
    r"\b(?:ejecut\w+|corr[ea]\w*|run|execute|lanza\w*)\b[^\n]{0,60}"
    r"(?:\.py\b|\.sh\b|\.js\b|script|comando|command|prueba|test|suite|build|npm|pytest)", re.I)


def testigo_warning(tool_input):
    """Aviso al delegar a un modelo externo (Codex por MCP) una tarea que exige ejecutar algo sin el testigo."""
    prompt = str((tool_input or {}).get("prompt", ""))
    if not EJECUTAR_RE.search(prompt) or re.search(r"(?i)testigo|calcular\.py", prompt):
        return None
    return ("[TESTIGO] Se delega a un modelo externo una tarea que exige ejecutar algo. Un modelo externo puede afirmar "
            "que ejecuto cuando solo leyo el codigo. Preparar el testigo antes de delegar: "
            "python tools/testigo_ejecucion.py preparar <carpeta> <archivo_esperado> (script del repo claude-code-hooks), pedir "
            "en el prompt la linea TESTIGO= y aceptar la respuesta solo si `verificar` termina en 0.")


def conflict_warning(entry, tool_input, now):
    """Muta entry['escrituras'][ruta] con la marca de tiempo del ultimo subagente al que se le pidio escribirla.
    Retorna un str si otro subagente de la misma sesion recibio la misma ruta hace menos de CONFLICT_WINDOW_MIN
    minutos y este lanzamiento no usa isolation: worktree."""
    ti = tool_input or {}
    rutas = write_targets(ti.get("prompt", ""))
    if not rutas:
        return None
    escrituras = entry.setdefault("escrituras", {})
    cutoff = now.timestamp() - CONFLICT_WINDOW_MIN * 60
    for r in list(escrituras):
        try:
            if datetime.fromisoformat(escrituras[r]).timestamp() < cutoff:
                del escrituras[r]
        except Exception:
            del escrituras[r]
    repetidas = sorted(r for r in rutas if any(misma_ruta(r, e) for e in escrituras))
    for r in rutas:
        escrituras[r] = now.isoformat()
    if not repetidas or str(ti.get("isolation", "")).lower() == "worktree":
        return None
    return (
        "[CONFLICTO] Otro subagente de esta sesion recibio hace menos de {} minutos el mismo archivo de salida "
        "({}). Dos agentes escribiendo el mismo archivo se pisan sin aviso. Si el anterior sigue en ejecucion: "
        "dar a cada uno un archivo propio, lanzarlos en secuencia o usar isolation: \"worktree\". Si ya termino "
        "y esto es un relanzamiento, ignorar este aviso."
    ).format(CONFLICT_WINDOW_MIN, ", ".join(repetidas[:3]))


STATE_RETENTION_DAYS = 30


def prune_old_sessions(state, now):
    """Elimina del estado las sesiones sin actividad en STATE_RETENTION_DAYS dias.
    El archivo crecia sin limite (una entrada por sesion historica)."""
    cutoff = now.timestamp() - STATE_RETENTION_DAYS * 86400
    for sid in list(state.keys()):
        try:
            last = state[sid].get("last_seen")
            if last and datetime.fromisoformat(last).timestamp() < cutoff:
                del state[sid]
        except Exception:
            continue


def bump_and_check(session_id, tool_input):
    state = load_state()
    entry = state.get(session_id, {"count": 0, "last_alert_tier": 0})
    entry["count"] = int(entry.get("count", 0)) + 1
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    entry.setdefault("first_seen", now)
    entry["last_seen"] = now

    messages = []
    try:
        count_msg = count_alert_message(entry)
        if count_msg:
            messages.append(count_msg)
    except Exception:
        pass  # el control de conteo nunca debe bloquear ni crashear

    try:
        c_msg = campaign_warning(entry, tool_input, now_dt)
        if c_msg:
            messages.append(c_msg)
    except Exception:
        pass  # el control de campana estancada nunca debe bloquear ni crashear

    try:
        x_msg = conflict_warning(entry, tool_input, now_dt)
        if x_msg:
            messages.append(x_msg)
    except Exception:
        pass  # el aviso de conflicto de escritura nunca debe bloquear ni crashear

    try:
        prune_old_sessions(state, now_dt)
    except Exception:
        pass
    state[session_id] = entry
    save_state(state)

    try:
        g_msg = granularity_warning(tool_input)
        if g_msg:
            messages.append(g_msg)
    except Exception:
        pass

    try:
        p_msg = prompt_quality_warning(tool_input)
        if p_msg:
            messages.append(p_msg)
    except Exception:
        pass

    return messages


def build_output(messages):
    if not messages:
        return None
    context = "\n".join(messages)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": context,
        }
    }


def main():
    try:
        data = json.loads(sys.stdin.read())
    except Exception:
        sys.exit(0)

    if str(data.get("tool_name", "")).startswith("mcp__codex__"):
        try:
            aviso = testigo_warning(data.get("tool_input"))
        except Exception:
            aviso = None
        salida = build_output([aviso] if aviso else [])
        if salida:
            print(json.dumps(salida))
        sys.exit(0)
    if data.get("tool_name") != "Agent":
        sys.exit(0)

    session_id = data.get("session_id", "unknown-session")
    tool_input = data.get("tool_input", {}) or {}

    try:
        messages = bump_and_check(session_id, tool_input)
    except Exception:
        messages = []  # fallo total del hook: nunca bloquear la sesion

    output = build_output(messages)
    if output:
        print(json.dumps(output))
    sys.exit(0)


if __name__ == "__main__":
    main()
