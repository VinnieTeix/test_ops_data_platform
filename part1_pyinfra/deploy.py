"""Déploiement de metrics-collector en tant que service systemd.

Utilisation (depuis test_ops_data_platform/) :
    uvx pyinfra part1_pyinfra/hosts.py part1_pyinfra/deploy.py --dry   # aperçu
    uvx pyinfra part1_pyinfra/hosts.py part1_pyinfra/deploy.py         # application

Idempotence : chaque étape décrit un état souhaité. À la deuxième exécution,
rien ne change et le service n'est PAS redémarré ; il ne l'est que si le code
ou le fichier d'unité a réellement changé. Le contrôle de santé final est un
test de fumée en lecture seule (il s'exécute à chaque déploiement, comme tout
contrôle).
"""

from pathlib import Path

from pyinfra.operations import files, server, systemd
from pyinfra.operations.util import any_changed

SERVICE = "metrics-collector"
APP_DIR = f"/opt/{SERVICE}"
UNIT_PATH = f"/etc/systemd/system/{SERVICE}.service"
PORT = 8080
HERE = Path(__file__).parent

# Toutes les opérations ci-dessous nécessitent root sur la cible.
SUDO = {"_sudo": True}

# 1. Runtime : le service n'a besoin que du python3 système (bibliothèque standard).
server.packages(
    name="Vérifier que python3 est installé",
    packages=["python3"],
    **SUDO,
)

# 2. Compte système dédié sans privilèges (pas de shell de connexion, pas de home).
server.user(
    name=f"Vérifier l'utilisateur système {SERVICE}",
    user=SERVICE,
    system=True,
    shell="/usr/sbin/nologin",
    home=APP_DIR,
    ensure_home=False,
    **SUDO,
)

# 3. Fichiers applicatifs. Propriété de root et en lecture seule pour
#    l'utilisateur du service : un processus compromis ne peut pas réécrire son code.
files.directory(
    name=f"Vérifier que {APP_DIR} existe",
    path=APP_DIR,
    user="root",
    group="root",
    mode="755",
    **SUDO,
)

code = files.put(
    name="Copier metrics_collector.py",
    src=str(HERE / "metrics_collector.py"),
    dest=f"{APP_DIR}/metrics_collector.py",
    user="root",
    group="root",
    mode="755",
    **SUDO,
)

unit = files.put(
    name=f"Installer l'unité {SERVICE}.service",
    src=str(HERE / f"{SERVICE}.service"),
    dest=UNIT_PATH,
    user="root",
    group="root",
    mode="644",
    **SUDO,
)

# 4. systemd : recharger seulement si l'unité a changé, redémarrer seulement si
#    quelque chose a changé, et toujours converger vers « activé au boot + démarré ».
systemd.daemon_reload(
    name="Recharger systemd (fichier d'unité modifié)",
    _if=unit.did_change,
    **SUDO,
)

systemd.service(
    name=f"Redémarrer {SERVICE} (code ou unité modifié)",
    service=f"{SERVICE}.service",
    running=True,
    restarted=True,
    _if=any_changed(code, unit),
    **SUDO,
)

systemd.service(
    name=f"Vérifier que {SERVICE} est activé et démarré",
    service=f"{SERVICE}.service",
    running=True,
    enabled=True,
    **SUDO,
)

# 5. Test de fumée : le déploiement échoue pour cet hôte si /health ne répond
#    pas en ~10 s. Utilise python3 (garanti ci-dessus) plutôt que curl.
server.shell(
    name=f"Test de fumée : GET http://127.0.0.1:{PORT}/health",
    commands=[
        "for i in $(seq 1 10); do "
        "python3 -c \"import json,urllib.request as u; "
        f"r=json.load(u.urlopen('http://127.0.0.1:{PORT}/health', timeout=2)); "
        "assert r == {'status': 'ok'}, r\" && exit 0; "
        "sleep 1; done; "
        f"echo 'échec du contrôle de santé, voir : journalctl -u {SERVICE} -n 50' >&2; exit 1",
    ],
)
