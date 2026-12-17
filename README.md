# Test technique : Ingénieur(e) Data Platform Ops

```
test_ops_data_platform/
├── part1_pyinfra/
│   ├── metrics_collector.py        # service HTTP /health
│   ├── metrics-collector.service   # unité systemd
│   ├── deploy.py                   # déploiement PyInfra
│   └── hosts.py                    # inventaire (server1, server2)
└── part2_k8s_clickhouse/
    ├── clickhouse-deployment.yaml  # Namespace + StatefulSet ClickHouse
    ├── clickhouse-service.yaml     # Service ClusterIP (+ headless)
    ├── configmap.yaml              # config ClickHouse, création de la table, identifiants
    └── send_metrics.py             # insertion de 10 lignes aléatoires
```

Prérequis : Python 3, [uv](https://docs.astral.sh/uv/) (ou `pip install pyinfra requests`), un accès SSH par clé aux serveurs, `kubectl` et un cluster local. Les commandes se lancent depuis `test_ops_data_platform/`.

## Partie 1 : service de santé (systemd + PyInfra)

**Choix :**

- `metrics_collector.py` utilise `http.server` (bibliothèque standard) : rien à installer sur les serveurs à part `python3`. `GET /health` renvoie `{"status": "ok"}` sur le port 8080. Les logs partent sur stdout, donc dans journald, et le service s'arrête proprement sur `SIGTERM`.
- `metrics-collector.service` démarre au boot (`WantedBy=multi-user.target`), redémarre en cas de crash (`Restart=always`) et journalise dans journald (`SyslogIdentifier=metrics-collector`). Il tourne sous un utilisateur système dédié, non root, avec quelques options de durcissement.
- `deploy.py` est idempotent : il installe `python3`, crée l'utilisateur, copie les fichiers, puis recharge systemd et redémarre le service **uniquement si un fichier a changé**. Une deuxième exécution ne modifie rien. Il termine par un appel à `/health` pour vérifier le déploiement.
- `hosts.py` cible `server1` et `server2`. Adresses, utilisateur et clé SSH sont réglables par variables d'environnement (`SERVER1_ADDR`, `SERVER2_ADDR`, `DEPLOY_SSH_USER`, `DEPLOY_SSH_KEY`).

**Lancement :**

```bash
uvx pyinfra part1_pyinfra/hosts.py part1_pyinfra/deploy.py --dry   # aperçu
uvx pyinfra part1_pyinfra/hosts.py part1_pyinfra/deploy.py         # déploiement
```

**Vérification sur un serveur :**

```bash
curl -s http://server1:8080/health        # {"status": "ok"}
systemctl status metrics-collector        # active (running), enabled
journalctl -u metrics-collector -f        # logs
```

## Partie 2 : ClickHouse sur Kubernetes

**Choix :**

- **StatefulSet** (1 instance) plutôt que Deployment : ClickHouse est une base de données, il obtient son propre volume persistant (PVC de 5Gi monté sur `/var/lib/clickhouse`). Image figée en `clickhouse/clickhouse-server:24.8` (LTS), avec des sondes sur `/ping` et des limites de ressources.
- **Service ClusterIP** sur les ports 8123 (HTTP) et 9000, accessible depuis un poste via `kubectl port-forward`.
- **ConfigMap** : logs ClickHouse sur la console (visibles avec `kubectl logs`), et création de la table `job_metrics` au premier démarrage avec le DDL du sujet. Un Secret fournit l'utilisateur `ingest` (identifiants de test local uniquement).
- **`send_metrics.py`** génère 10 lignes aléatoires et les insère via HTTP (port 8123) avec `requests` au format `TabSeparated`. Il crée la table si elle manque, affiche le message d'erreur de ClickHouse en cas d'échec, et vérifie le nombre de lignes après l'insertion.

**Lancement :**

```bash
kubectl apply -f part2_k8s_clickhouse/
kubectl -n data-platform rollout status sts/clickhouse

kubectl -n data-platform port-forward svc/clickhouse 8123:8123 &
uv run part2_k8s_clickhouse/send_metrics.py
#  INFO 10 lignes insérées dans default.job_metrics (count 0 -> 10)
```

**Vérification :**

```bash
kubectl -n data-platform exec -it clickhouse-0 -- clickhouse-client \
  --user ingest --password ingest-local-only -q "SELECT * FROM job_metrics"
kubectl -n data-platform logs clickhouse-0   # logs du serveur
```
