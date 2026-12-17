# JobSearch on Kubernetes

[jobsearch.yaml](jobsearch.yaml) runs the public Linux AMD64 image with a ClusterIP
Service and TLS Ingress. This is a standalone installation for one trusted operator.
For an existing GitOps deployment, update the image in your current source of truth
instead of installing a second stack.

## Install

1. Use a fresh namespace, a Linux AMD64 node, and a default storage class that
   supports SQLite file locking and a volume writable by UID/GID 10001. Prefer
   local or block storage. Adjust `storageClassName` and capacity if needed.
2. Point DNS at your ingress controller. Use a certificate manager to provide the
   `jobsearch-tls` TLS Secret in the new namespace. Configure the controller
   to redirect HTTP to HTTPS or accept HTTPS only. Preserve the original Host.
3. From the repository root, replace `jobs.example.org` below with your DNS name.
   Change `traefik` to your ingress class. Keep the rendered file in your own
   deployment repository.

```sh
host=jobs.example.org
ingress_class=traefik
kubectl create namespace jobsearch
# Provision jobsearch-tls in jobsearch before opening the site.
sed -e "s/jobs\\.example\\.org/$host/g" \
    -e "s/ingressClassName: traefik/ingressClassName: $ingress_class/" \
    deploy/kubernetes/jobsearch.yaml > jobsearch-site.yaml
kubectl -n jobsearch apply --dry-run=server -f jobsearch-site.yaml
kubectl -n jobsearch apply -f jobsearch-site.yaml
kubectl -n jobsearch rollout status deployment/jobsearch --timeout=6m
kubectl -n jobsearch exec -it deployment/jobsearch -- python manage.py createsuperuser
```

Open `https://jobs.example.org/login/` and try **Rehearse**. Set each
[extension](../../docs/extension.md) to the same HTTPS origin. If the rollout
stalls, inspect `kubectl -n jobsearch get pods,pvc` and the pod events. The
image migrates the database and collects static files before serving traffic.

## Upgrades and recovery

Keep one replica and `Recreate` so two web pods never run migrations against
the same database during a rollout. Expect brief downtime. The claim holds the
database, session secret and local snapshots. Deleting the namespace or applying
`kubectl delete -f` to the whole file can destroy the data.

Pause imports and edits. Before changing the image, export a verified snapshot:

```sh
umask 077
snapshot=$(kubectl -n jobsearch exec deployment/jobsearch -- python manage.py backup)
kubectl -n jobsearch exec deployment/jobsearch -- python manage.py backup --check "$snapshot"
kubectl -n jobsearch exec deployment/jobsearch -- cat "$snapshot" > "$HOME/${snapshot##*/}"
```

Keep a protected off-cluster copy. Review [release notes](https://github.com/flaccid/jobsearch/releases)
and pin the new version and SHA-256 digest. Update any refresh jobs using the
same app image. Apply the change or sync through GitOps, wait for rollout and
verify sign-in and history. If a migration needs reverting, stop writers,
restore the verified snapshot as `inbox.sqlite3` on a fresh volume owned by
10001:10001, and restore the matching image and claim reference. Keep the
original volume until recovery is verified.
