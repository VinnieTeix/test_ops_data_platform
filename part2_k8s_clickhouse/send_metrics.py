#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]
# ///
"""Génère des métriques de jobs batch aléatoires et les insère dans ClickHouse via HTTP.

- Construit N lignes aléatoires (10 par défaut) pour ``job_metrics``.
- Les sérialise en TabSeparated et les envoie en POST à l'interface HTTP (port 8123)
  avec ``requests``.
- Crée d'abord la table si elle manque (``CREATE TABLE IF NOT EXISTS``), pour que le
  script fonctionne aussi sur une base où le script d'init n'a pas été exécuté.
- Relance les erreurs de connexion transitoires, affiche le message d'erreur de
  ClickHouse en cas d'échec et vérifie le nombre de lignes après l'insertion.

Utilisation :
    kubectl -n data-platform port-forward svc/clickhouse 8123:8123 &
    uv run part2_k8s_clickhouse/send_metrics.py
    uv run part2_k8s_clickhouse/send_metrics.py --rows 50 --dry-run   # affiche le TSV seulement

Les paramètres de connexion viennent des options ou des variables d'environnement
(CLICKHOUSE_URL, CLICKHOUSE_USER, CLICKHOUSE_PASSWORD, CLICKHOUSE_DB).
"""

from __future__ import annotations

import argparse
import logging
import os
import random
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger("send_metrics")

TABLE = "job_metrics"
JOB_IDS = ["etl_orders", "etl_customers", "agg_daily_kpis", "export_dwh", "ml_scoring"]

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS {db}.{table}
(
    job_id       String,
    timestamp    DateTime,
    duration_sec UInt32,
    success      Bool
)
ENGINE = MergeTree
ORDER BY (job_id, timestamp)
"""


@dataclass(frozen=True)
class JobMetric:
    job_id: str
    timestamp: datetime  # UTC, identique au fuseau du serveur dans le conteneur
    duration_sec: int
    success: bool


def generate_rows(n: int, rng: random.Random) -> list[JobMetric]:
    """Métriques aléatoires mais plausibles sur les dernières 24 h (~90 % de succès)."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    return [
        JobMetric(
            job_id=rng.choice(JOB_IDS),
            timestamp=now - timedelta(seconds=rng.randint(0, 24 * 3600)),
            duration_sec=rng.randint(1, 3600),
            success=rng.random() < 0.9,
        )
        for _ in range(n)
    ]


def _tsv_escape(value: str) -> str:
    # Règles d'échappement TabSeparated : antislash, tabulation et retour à la ligne.
    return value.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def to_tsv(rows: list[JobMetric]) -> str:
    lines = (
        "\t".join(
            (
                _tsv_escape(r.job_id),
                r.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                str(r.duration_sec),
                "true" if r.success else "false",
            )
        )
        for r in rows
    )
    return "\n".join(lines) + "\n"


class ClickHouseHTTP:
    """Petite surcouche de l'interface HTTP de ClickHouse."""

    def __init__(self, url: str, user: str, password: str, timeout: float = 10.0):
        self.url = url.rstrip("/") + "/"
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"X-ClickHouse-User": user, "X-ClickHouse-Key": password})
        # On ne relance que les échecs où la requête n'a jamais atteint le serveur
        # (pod qui redémarre, coupure du port-forward). Pas de relance sur erreur de
        # lecture / 5xx : un MergeTree simple ne déduplique pas les insertions, un
        # INSERT renvoyé pourrait donc dupliquer des lignes.
        retry = Retry(
            total=3,
            connect=3,
            read=0,
            status=0,
            other=0,
            allowed_methods=None,  # POST inclus : sans risque, seules les erreurs de connexion sont relancées
            backoff_factor=0.5,
        )
        self.session.mount("http://", HTTPAdapter(max_retries=retry))
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def query(self, sql: str, data: str | None = None) -> str:
        """Exécute ``sql`` ; avec ``data``, le SQL part dans l'URL et les données dans le corps."""
        if data is None:
            resp = self.session.post(self.url, data=sql.encode(), timeout=self.timeout)
        else:
            resp = self.session.post(
                self.url, params={"query": sql}, data=data.encode(), timeout=self.timeout
            )
        if not resp.ok:
            # ClickHouse renvoie le texte de l'exception dans le corps : on le remonte.
            raise RuntimeError(f"ClickHouse HTTP {resp.status_code} : {resp.text.strip()}")
        return resp.text


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--url", default=os.environ.get("CLICKHOUSE_URL", "http://localhost:8123"))
    p.add_argument("--user", default=os.environ.get("CLICKHOUSE_USER", "ingest"))
    p.add_argument("--password", default=os.environ.get("CLICKHOUSE_PASSWORD", "ingest-local-only"))
    p.add_argument("--database", default=os.environ.get("CLICKHOUSE_DB", "default"))
    p.add_argument("--rows", type=int, default=10, help="nombre de lignes à générer (10 par défaut)")
    p.add_argument("--seed", type=int, help="graine aléatoire, pour des données reproductibles")
    p.add_argument("--dry-run", action="store_true", help="affiche le TSV sans rien envoyer")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if args.rows < 1:
        log.error("--rows doit être >= 1")
        return 2

    rows = generate_rows(args.rows, random.Random(args.seed))
    payload = to_tsv(rows)
    if args.dry_run:
        sys.stdout.buffer.write(payload.encode())  # octets bruts : garde \n même sous Windows
        return 0

    table = f"{args.database}.{TABLE}"
    ch = ClickHouseHTTP(args.url, args.user, args.password)
    try:
        log.info("ClickHouse %s sur %s", ch.query("SELECT version()").strip(), args.url)
        ch.query(CREATE_TABLE_SQL.format(db=args.database, table=TABLE))
        before = int(ch.query(f"SELECT count() FROM {table}"))
        ch.query(f"INSERT INTO {table} FORMAT TabSeparated", data=payload)
        after = int(ch.query(f"SELECT count() FROM {table}"))
    except (requests.RequestException, RuntimeError) as exc:
        log.error("échec de l'ingestion : %s", exc)
        return 1

    log.info("%d lignes insérées dans %s (count %d -> %d)", len(rows), table, before, after)
    if after - before != len(rows):
        # Possible en cas d'écritures concurrentes : à signaler, sans être bloquant.
        log.warning("l'écart de comptage (%d) diffère du nombre de lignes envoyées (%d)", after - before, len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
