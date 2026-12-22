# Briareo

Consola para manejar varios agentes de Claude Code a la vez y ver qué comandos ejecuta cada uno.

- Cada agente corre en su propia terminal. La lista indica si trabaja, si espera tu permiso o si está en reposo.
- Registro en vivo de las herramientas que usa cada agente.
- Los comandos delicados se señalan con una explicación de por qué lo son. Los críticos (`curl … | bash`, `rm -rf ~`…) siempre piden confirmación.

En la mitología griega, Briareo era un gigante de cien brazos y cincuenta cabezas: muchos trabajando a la vez.

## Uso

Necesita macOS o Linux, [uv](https://docs.astral.sh/uv/) y Claude Code.

```sh
uv run briareo ~/proyecto-a ~/proyecto-b
```

Pulsa `ctrl+b` y luego: `c` nuevo agente, `n`/`p` cambiar, `1-9` ir a uno, `l` registro, `x` cerrar, `q` salir.

## Cómo funciona

| Archivo | Qué hace |
|---|---|
| `pty_session.py` | Abre la pseudoterminal y emula su pantalla con pyte |
| `terminal.py` | Pinta esa pantalla y le envía el teclado |
| `events.py` | Hooks de Claude Code: registran cada acción en un archivo JSONL |
| `rules.py` | Reglas que clasifican los comandos |
| `app.py` | La interfaz, con Textual |

Los hooks se pasan con `claude --settings`, sin modificar tu configuración. Los registros se guardan en `~/.local/state/briareo`.

## Límites

Las reglas son patrones de texto: un comando ofuscado puede esquivarlas. No sustituyen a los permisos de Claude Code ni a un sandbox. El registro tapa las credenciales más reconocibles, pero no puede garantizar que las detecte todas.

## Pruebas

```sh
uv run pytest
```
