# Apps-cluster dashboards

Dashboards for the Grafana that runs **in each Altinn apps cluster**. They ship in the same
Flux OCI artifact as everything else in this repo,

```
oci://altinncr.azurecr.io/monitoring/grafana:main
```

pushed by `.github/workflows/publish-grafana-artifact.yml` on every push to `main`. The
artifact holds the whole repo directory, so each consumer chooses what to apply with its Flux
Kustomization `path`: the central Grafana applies the repo root, and every apps cluster applies
**`./apps-clusters`**. All apps clusters therefore have the same dashboards. The CRs go in
namespace `grafana` and select `dashboards: external-grafana`.

They are **not** for the central Grafana: `apps-clusters/` is not in the repo-root
`kustomization.yaml`, and `scripts/validate-dashboards.py` fails if it is ever added.

```
apps-clusters/
├── kustomization.yaml    # configMapGenerator (one ConfigMap per JSON) + the two files below
├── folders.yaml          # GrafanaFolder per subdirectory: Altinn, Fluxcd, Linkerd
├── dashboards.yaml       # GrafanaDashboard per JSON, configMapRef → its ConfigMap
├── altinn/               # Blackbox Exporter, Pod Console Error Logs, Public IPs, Traefik
├── fluxcd/               # Flux Cluster Stats, Flux Control Plane, GitOps Flux deployments
└── linkerd/              # Linkerd DaemonSet, Linkerd Deployment
```

## Rules

- **Keep the CR names and UIDs.** The CRs use the same names the apps clusters ran when they
  loaded these dashboards by URL (`external-grafana-<folder>-<file>`), so the switch to this
  artifact path updates the objects in place. Renaming a CR deletes and recreates the dashboard, and
  changing a `uid`, a `folderRef` or the `instanceSelector` blocks the whole artifact until the
  live objects are deleted. The `no immutable CR field changed` CI job checks this folder too.
- **These are independent copies.** `fluxcd/` started as a copy of `dashboards/fluxcd/`, and
  `altinn/publicip.json` and `altinn/traefik-official.json` are the originals that
  `dashboards/dis-core/` rebuilt for dis-core. Changing one does not change the other, and
  dis-core versions do not work here (their datasource dropdowns only list dis-core
  workspaces).
- **Keep the datasources as they are.** This folder only carries dashboards. The Prometheus
  dashboards use a `DS_PROMETHEUS` datasource variable, and the Azure ones use
  `azure-monitor-oob`, which each apps-cluster Grafana provides itself.
- **Add a dashboard** by putting the JSON in a subdirectory, adding a `configMapGenerator`
  entry to `kustomization.yaml` and a `GrafanaDashboard` to `dashboards.yaml`. A new
  subdirectory needs a `GrafanaFolder` in `folders.yaml`. `scripts/validate-dashboards.py`
  checks the wiring and that UIDs are unique.

## History

Until December 2026 the apps clusters loaded these dashboards by raw GitHub URL from
`dashboards/altinn/`, `dashboards/linkerd/` and `dashboards/fluxcd/`. #43 (2026-10-09) moved
or deleted the Altinn and Linkerd files for the central Grafana, and the apps clusters got
404s. Shipping them in the artifact as CRs means a file move in this repo can no longer break
the clusters without CI noticing.
