"""
Publica el servidor MCP de una instalación sin salida a internet con un túnel
de Cloudflare, para conectarlo a Claude, ChatGPT u otro cliente MCP remoto.

    python manage.py mcp_tunnel                 # servidor ya arrancado en :8000
    python manage.py mcp_tunnel --serve         # arranca también el servidor
    python manage.py mcp_tunnel --port 8010
    python manage.py mcp_tunnel --token <...> --hostname mcp.example.com
    python manage.py mcp_tunnel --config ~/.cloudflared/geoagents.yml --hostname mcp.example.com

Sin `--token` abre un túnel rápido (`*.trycloudflare.com`): no necesita cuenta
de Cloudflare, pero la URL cambia en cada arranque y hay que volver a añadir
el conector. Con un túnel con nombre (su token, o su fichero de configuración
de cloudflared) la URL es fija.

Por la URL del túnel solo se sirve el servidor MCP (ver
agents_mcp.middleware). El acceso sigue pidiendo login y consentimiento.
"""
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
_PROBE_HOST = "geoagents-check.trycloudflare.com"
_METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


def _get(url: str, host: str = "", timeout: float = 5.0):
    """(status, cuerpo) de un GET; status 0 si no hay conexión."""
    request = urllib.request.Request(url, headers={"User-Agent": "geoagents-mcp-tunnel"})
    if host:
        request.add_header("Host", host)
        request.add_header("X-Forwarded-Proto", "https")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, OSError):
        return 0, ""


class Command(BaseCommand):
    help = "Abre un túnel de Cloudflare hacia el servidor MCP y muestra la URL que hay que dar al cliente."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8000, help="Puerto local del servidor (8000).")
        parser.add_argument("--host", default="127.0.0.1", help="Host local del servidor (127.0.0.1).")
        parser.add_argument("--serve", action="store_true",
                            help="Arranca también el servidor de desarrollo, ya preparado para el túnel.")
        parser.add_argument("--token", default=os.getenv("CLOUDFLARE_TUNNEL_TOKEN", ""),
                            help="Token de un túnel con nombre (URL fija). Por defecto, CLOUDFLARE_TUNNEL_TOKEN.")
        parser.add_argument("--config", default="",
                            help="Fichero de configuración de cloudflared de un túnel con nombre (URL fija).")
        parser.add_argument("--hostname", default="",
                            help="Con --token o --config: el dominio público del túnel, para mostrar la URL.")

    def handle(self, *args, **opts):
        if not getattr(settings, "AGENTS_MCP_ENABLED", True):
            raise CommandError("El servidor MCP está desactivado (AGENTS_MCP_ENABLED=false).")
        cloudflared = shutil.which("cloudflared")
        if not cloudflared:
            raise CommandError(
                "cloudflared no está instalado. Instálalo desde "
                "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
            )

        # La URL tiene que verse al momento también con la salida redirigida
        # a un fichero o a un servicio (systemd, docker logs).
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(line_buffering=True)

        local = f"http://{opts['host']}:{opts['port']}"
        named = bool(opts["token"] or opts["config"])
        if opts["config"] and not os.path.isfile(os.path.expanduser(opts["config"])):
            raise CommandError(f"No existe el fichero de configuración: {opts['config']}")
        self.children = []
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            if opts["serve"]:
                self._start_server(opts["host"], opts["port"])
            self._check_local_server(local, named)
            if named:
                self._run_named_tunnel(cloudflared, opts["token"], opts["config"], opts["hostname"])
            else:
                self._run_quick_tunnel(cloudflared, local)
        except KeyboardInterrupt:
            self.stdout.write("\nTúnel cerrado.")
        finally:
            for child in self.children:
                if child.poll() is None:
                    child.terminate()
            for child in self.children:
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()

    # ── Servidor local ────────────────────────────────────────────────────

    def _start_server(self, host, port):
        env = {**os.environ, "AGENTS_MCP_TUNNEL": "true"}
        self.stdout.write(f"Arrancando el servidor en {host}:{port}...")
        server = subprocess.Popen(
            [sys.executable, "manage.py", "runserver", f"{host}:{port}", "--noreload"],
            env=env, cwd=str(settings.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.children.append(server)
        for _ in range(40):
            if server.poll() is not None:
                raise CommandError(f"El servidor no ha arrancado (¿puerto {port} ocupado?).")
            if _get(f"http://{host}:{port}/mcp/health")[0] == 200:
                return
            time.sleep(0.5)
        raise CommandError("El servidor no responde.")

    def _check_local_server(self, local, named):
        status, _ = _get(f"{local}/mcp/health")
        if status == 0:
            raise CommandError(
                f"No hay servidor en {local}. Arráncalo, indica su puerto con --port, o usa --serve."
            )
        if status != 200:
            raise CommandError(f"{local}/mcp/health responde {status}: ¿es GeoAgents con el MCP activado?")
        if named:
            return
        # El servidor tiene que admitir el host del túnel: se prueba con uno.
        status, _ = _get(f"{local}{_METADATA_PATH}", host=_PROBE_HOST)
        if status != 200:
            raise CommandError(
                "El servidor rechaza las peticiones que llegan por el túnel. Arráncalo con "
                "AGENTS_MCP_TUNNEL=true (en .env o en el entorno), o usa --serve para que lo haga este comando."
            )

    # ── Túneles ───────────────────────────────────────────────────────────

    def _run_quick_tunnel(self, cloudflared, local):
        self.stdout.write(f"Abriendo túnel de Cloudflare hacia {local}...")
        tunnel = subprocess.Popen(
            [cloudflared, "tunnel", "--no-autoupdate", "--url", local],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        self.children.append(tunnel)

        found = threading.Event()
        state = {"url": "", "log": []}

        def read_output():
            for line in tunnel.stdout:
                state["log"].append(line.rstrip())
                del state["log"][:-40]
                match = _URL_RE.search(line)
                if match and not state["url"]:
                    state["url"] = match.group(0)
                    found.set()

        threading.Thread(target=read_output, daemon=True).start()
        deadline = time.time() + 45
        while not found.is_set() and time.time() < deadline and tunnel.poll() is None:
            found.wait(0.5)
        if not state["url"]:
            raise CommandError("cloudflared no ha dado una URL pública:\n" + "\n".join(state["log"][-15:]))

        self._announce(state["url"], quick=True)
        self._verify_public(state["url"])
        tunnel.wait()
        raise CommandError("cloudflared se ha cerrado:\n" + "\n".join(state["log"][-10:]))

    def _run_named_tunnel(self, cloudflared, token, config, hostname):
        self.stdout.write("Abriendo el túnel con nombre...")
        if config:
            command = [cloudflared, "tunnel", "--no-autoupdate", "--config", os.path.expanduser(config), "run"]
            env = dict(os.environ)
        else:
            # El token va por el entorno: en la línea de órdenes lo vería
            # cualquier usuario de la máquina con `ps`.
            command = [cloudflared, "tunnel", "--no-autoupdate", "run"]
            env = {**os.environ, "TUNNEL_TOKEN": token}
        tunnel = subprocess.Popen(command, env=env)
        self.children.append(tunnel)
        base = (getattr(settings, "AGENTS_PUBLIC_BASE_URL", "") or "").strip()
        if hostname:
            base = f"https://{hostname.removeprefix('https://').rstrip('/')}"
        if base:
            self._announce(base, quick=False)
        else:
            self.stdout.write(self.style.WARNING(
                "Túnel en marcha. La URL del MCP es https://<tu dominio del túnel>/mcp "
                "(pon AGENTS_PUBLIC_BASE_URL o --hostname para verla aquí)."
            ))
        tunnel.wait()

    # ── Salida ────────────────────────────────────────────────────────────

    def _announce(self, base, quick):
        url = f"{base}/mcp"
        ok = self.style.SUCCESS
        self.stdout.write("")
        self.stdout.write(ok("  Servidor MCP publicado"))
        self.stdout.write(f"  URL del MCP:  {ok(url)}")
        self.stdout.write("")
        self.stdout.write("  Claude (web o escritorio): Ajustes → Conectores → Añadir conector personalizado → pega la URL.")
        self.stdout.write(f"  Claude Code:               claude mcp add --transport http geoagents {url}")
        self.stdout.write("  Al conectar se abre el navegador: entra con tu usuario de GeoAgents y pulsa «Allow».")
        self.stdout.write("")
        if quick:
            self.stdout.write(self.style.WARNING(
                "  Túnel rápido: la URL cambia cada vez que se abre. Para una URL fija, crea un túnel con\n"
                "  nombre en Cloudflare y pásale su token con --token."
            ))
        self.stdout.write("  Por esta URL solo se sirve el MCP. Ctrl+C para cerrar el túnel.")
        self.stdout.write("")

    def _verify_public(self, base):
        # El DNS del túnel tarda unos segundos en propagarse.
        for _ in range(10):
            status, body = _get(f"{base}{_METADATA_PATH}", timeout=8)
            if status == 200 and f"{base}/mcp" in body:
                self.stdout.write(self.style.SUCCESS("  Comprobado: el MCP responde por la URL pública."))
                self.stdout.write("")
                return
            time.sleep(3)
        self.stdout.write(self.style.WARNING(
            "  No se ha podido comprobar la URL pública desde esta máquina (puede tardar un poco\n"
            "  en estar disponible, o esta red no resuelve trycloudflare.com). Prueba a conectar."
        ))
        self.stdout.write("")
