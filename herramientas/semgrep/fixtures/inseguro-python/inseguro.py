"""Fixture deliberadamente inseguro para la prueba negativa de Semgrep (H09-1).

Ninguna de estas funciones debe copiarse a una herramienta real. El job
`sast-semgrep` ejecuta las reglas de `herramientas/semgrep/nexum.yml` contra este
directorio y exige que las cuatro reglas Python detecten su patron.
"""

from __future__ import annotations

import os
import subprocess

import requests
import yaml


def ejecutar_con_shell(comando: str) -> int:
    """subprocess con shell=True: inyeccion de comandos si `comando` es externo."""
    return subprocess.run(comando, shell=True, check=False).returncode


def ejecutar_con_os_system(comando: str) -> int:
    """os.system tambien pasa el texto por el interprete de comandos."""
    return os.system(comando)


def evaluar_expresion(expresion: str) -> object:
    """eval ejecuta codigo arbitrario."""
    return eval(expresion)


def ejecutar_codigo(codigo: str) -> None:
    """exec ejecuta codigo arbitrario."""
    exec(codigo)


def cargar_yaml(texto: str) -> object:
    """yaml.load sin SafeLoader permite instanciar objetos arbitrarios."""
    return yaml.load(texto)


def cargar_yaml_full(texto: str) -> object:
    """FullLoader sigue siendo inseguro para entradas no confiables."""
    return yaml.load(texto, Loader=yaml.FullLoader)


def descargar(url: str) -> str:
    """requests sin timeout: un servidor lento bloquea el proceso."""
    return requests.get(url).text


def enviar(url: str, datos: dict) -> int:
    """requests.post sin timeout."""
    return requests.post(url, json=datos).status_code
