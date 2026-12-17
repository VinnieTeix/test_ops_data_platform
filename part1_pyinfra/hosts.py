"""Inventaire PyInfra : les deux serveurs cibles.

On suppose l'accès SSH par clé déjà configuré (comme indiqué dans le sujet).
Les noms d'hôtes sont résolus par DNS / ~/.ssh/config ; on peut les surcharger
par variables d'environnement pour viser de vraies adresses sans modifier le
fichier, par exemple :

    SERVER1_ADDR=10.0.0.11 SERVER2_ADDR=10.0.0.12 DEPLOY_SSH_KEY=~/.ssh/id_ed25519 \
        uvx pyinfra part1_pyinfra/hosts.py part1_pyinfra/deploy.py
"""

import os

_ssh = {"ssh_user": os.environ.get("DEPLOY_SSH_USER", "deploy")}
# Clé privée explicite si besoin (sinon : agent SSH / ~/.ssh/config).
if os.environ.get("DEPLOY_SSH_KEY"):
    _ssh["ssh_key"] = os.environ["DEPLOY_SSH_KEY"]

# Le nom du groupe (« collectors ») est utilisable avec `--limit collectors`.
collectors = [
    (os.environ.get("SERVER1_ADDR", "server1"), dict(_ssh)),
    (os.environ.get("SERVER2_ADDR", "server2"), dict(_ssh)),
]
