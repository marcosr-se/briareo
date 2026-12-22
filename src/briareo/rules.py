"""Reglas que detectan comandos delicados y explican por qué lo son.

Son patrones de texto: avisan de lo evidente, pero un comando ofuscado puede
esquivarlos. Son una ayuda para mirar mejor, no un aislamiento de seguridad.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

INFO, WARNING, CRITICAL = "info", "aviso", "critico"
_ORDER = {INFO: 0, WARNING: 1, CRITICAL: 2}


@dataclass(frozen=True)
class Rule:
    id: str
    level: str
    pattern: re.Pattern[str]
    why: str


def _rule(id: str, level: str, pattern: str, why: str) -> Rule:
    return Rule(id, level, re.compile(pattern, re.IGNORECASE), why)


_RM_FLAGS = (
    r"\brm\b(?=[^;&|\n]*\s(?:-[a-z]*r|--recursive))"
    r"(?=[^;&|\n]*\s(?:-[a-z]*f|--force))"
)

COMMAND_RULES = (
    _rule("rm-raiz", CRITICAL,
          _RM_FLAGS + r"[^;&|\n]*\s[\"']?(?:/|~/?|\$HOME/?|\$\{HOME\}/?)\*?[\"']?(?=\s|$|[;&|])",
          "Borra sin preguntar tu carpeta personal o el disco entero."),
    _rule("rm-rf", WARNING, _RM_FLAGS,
          "Borrado recursivo sin confirmación: no pasa por la papelera."),
    _rule("descarga-ejecuta", CRITICAL,
          r"\b(?:curl|wget)\b[^;\n]*\|\s*(?:sudo\s+)?(?:env\s+)?(?:ba|z|da)?(?:sh|python[\d.]*|node|perl|ruby)\b",
          "Ejecuta código de internet sin que nadie lo haya leído."),
    _rule("shell-inversa", CRITICAL, r"/dev/(?:tcp|udp)/|\bnc(?:at)?\b[^;|\n]*\s-[a-z]*e\b",
          "Patrón de shell inversa: daría control de tu equipo a otra máquina."),
    _rule("disco", CRITICAL, r"\bmkfs\b|\bdd\b[^;|\n]*\bof=/dev/|\bdiskutil\s+erase",
          "Sobrescribe o formatea un disco."),
    _rule("base64-ejecuta", CRITICAL,
          r"\bbase64\b[^;\n]*(?:-d|--decode)[^;\n]*\|\s*(?:ba|z|da)?sh\b",
          "Ejecuta un comando codificado: es una forma típica de esconderlo."),
    _rule("sudo", WARNING, r"(?:^|[;&|]\s*)sudo\b",
          "Pide permisos de administrador: un error afecta a todo el sistema."),
    _rule("push-forzado", WARNING, r"\bgit\s+push\b[^;&|\n]*\s(?:--force|-f)(?![\w-])",
          "Reescribe el historial remoto y puede perder commits de otros."),
    _rule("git-descarta", WARNING, r"\bgit\s+(?:reset\s+--hard|clean\s+-[a-z]*f)",
          "Descarta cambios sin guardar; no siempre se pueden recuperar."),
    _rule("permisos-777", WARNING, r"\bchmod\b[^;&|\n]*\b0?777\b",
          "Cualquier usuario del equipo podría modificar esos archivos."),
    _rule("persistencia", WARNING, r"\bcrontab\b|\blaunchctl\s+(?:load|bootstrap)\b",
          "Deja algo programado que seguirá ejecutándose después."),
    _rule("sube-datos", WARNING,
          r"\bcurl\b[^;|\n]*\s(?:-d|--data(?:-\w+)?|-F|--form|-T|--upload-file)[\s=]?[\"']?[^\s]*@",
          "Envía el contenido de un archivo a un servidor."),
)

SENSITIVE_PATH = _rule(
    "secretos", WARNING,
    r"(?:^|[/\s\"'=@])(?:\.env(?!\.example|\.sample|\w)|\.ssh/|\.aws/credentials|\.netrc\b|id_(?:rsa|ed25519)\b(?!\.pub))",
    "Toca un archivo que suele guardar contraseñas o claves.",
)


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    why: str


def assess(tool: str, tool_input: dict) -> list[Finding]:
    """Evalúa una llamada a herramienta; lo más grave va primero."""
    if tool == "Bash":
        text = str(tool_input.get("command", ""))
        rules = (*COMMAND_RULES, SENSITIVE_PATH)
    else:
        text = str(tool_input.get("file_path") or tool_input.get("path") or "")
        rules = (SENSITIVE_PATH,)
    found = [Finding(r.id, r.level, r.why) for r in rules if r.pattern.search(text)]
    if any(f.rule == "rm-raiz" for f in found):
        found = [f for f in found if f.rule != "rm-rf"]
    return sorted(found, key=lambda f: -_ORDER[f.level])


_SECRETS = (
    re.compile(r"(?i)(authorization:\s*(?:bearer|basic)\s+)[^\s\"']+"),
    re.compile(r"(?i)(\b[\w-]*(?:token|secret|passw(?:or)?d|api[_-]?key)[\w-]*\s*[=:]\s*)[^\s\"'&;]+"),
    re.compile(r"()\b(?:gh[pousr]_\w{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|AKIA[0-9A-Z]{16})"),
)


def redact(text: str) -> str:
    """Tapa las credenciales reconocibles antes de escribirlas en el registro."""
    for pattern in _SECRETS:
        text = pattern.sub(r"\1[oculto]", text)
    return text
