#!/usr/bin/env python3
"""Service minimal de santé « metrics-collector ».

Expose ``GET /health`` -> ``{"status": "ok"}`` (HTTP 200, application/json).

Choix de conception :
- Bibliothèque standard uniquement (http.server) : rien à installer sur les
  serveurs cibles à part python3, l'unité systemd appelle directement
  l'interpréteur système.
- Les logs partent sur stdout/stderr ; sous systemd ils arrivent dans le
  journal (``journalctl -u metrics-collector``).
- SIGTERM (envoyé par ``systemctl stop``) déclenche un arrêt propre.
- L'adresse et le port d'écoute sont surchargeables par variables
  d'environnement, mais la valeur par défaut est 0.0.0.0:8080 comme demandé.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.environ.get("METRICS_COLLECTOR_HOST", "0.0.0.0")
PORT = int(os.environ.get("METRICS_COLLECTOR_PORT", "8080"))
LOG_LEVEL = os.environ.get("METRICS_COLLECTOR_LOG_LEVEL", "INFO").upper()

log = logging.getLogger("metrics-collector")


class HealthHandler(BaseHTTPRequestHandler):
    server_version = "metrics-collector/1.0"

    def _send_json(self, status: HTTPStatus, payload: dict, body: bool = True) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(data)

    def _route(self, body: bool) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"}, body)
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"}, body)

    def do_GET(self) -> None:  # noqa: N802 (nommage imposé par http.server)
        self._route(body=True)

    def do_HEAD(self) -> None:  # noqa: N802
        self._route(body=False)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # Les logs d'accès passent par logging plutôt que directement sur stderr.
        log.info("%s - %s", self.address_string(), format % args)


def main() -> int:
    logging.basicConfig(
        level=LOG_LEVEL,
        # Pas d'horodatage : journald horodate déjà chaque ligne.
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )

    try:
        httpd = ThreadingHTTPServer((HOST, PORT), HealthHandler)
    except OSError as exc:
        log.error("impossible d'écouter sur %s:%d : %s", HOST, PORT, exc)
        return 1  # code non nul -> systemd journalise l'échec et redémarre le service

    def _shutdown(signum, _frame) -> None:
        log.info("signal %s reçu, arrêt en cours", signal.Signals(signum).name)
        # shutdown() bloque jusqu'à la fin de serve_forever() : l'appeler depuis un autre thread.
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    log.info("en écoute sur http://%s:%d (GET /health)", HOST, PORT)
    with httpd:
        httpd.serve_forever()
    log.info("arrêté")
    return 0


if __name__ == "__main__":
    sys.exit(main())
