# Apps-cluster dashboards

Dashboards for the Grafana instances that run **in each Altinn apps cluster**. Every apps
cluster loads the same files, so they look the same in all of them.

These are **not** for the central Grafana. Nothing in this folder belongs to the repo-root
kustomize aggregate or the `monitoring/grafana` OCI artifact, and there are no
`GrafanaDashboard` CRs here. The apps clusters fetch each JSON file by URL from `main`:

```
https://raw.githubusercontent.com/Altinn/altinn-dashboards-grafana/main/apps-clusters/<file>.json
```

| File | Dashboard | UID |
|---|---|---|
| `blackbox-exporter.json` | Prometheus Blackbox Exporter | `pS6ZuGV7z` |
| `pod-console-error-logs.json` | Pod Console Error Logs | `ae1906c2hbjeoe` |
| `publicip.json` | Public IPs | `de1a1z1zluwaod` |
| `traefik-official.json` | Traefik Dashboard | `traefik-dashboard` |

## Rules

- **The path is the contract.** Renaming or moving a file breaks it in every apps cluster
  (they get a 404). These files used to live in `dashboards/altinn/`, and moving them on
  2026-10-09 (#43) broke the apps clusters. To add a dashboard, add a file here and
  reference its URL from the apps clusters.
- **Merging to `main` publishes the change.** Every apps cluster picks it up on its next fetch.
- **Keep the UIDs.** Links and bookmarks in the apps clusters point to `/d/<uid>`.
- **Keep the Prometheus datasource templated.** Each apps-cluster Grafana has its own
  datasources, so the Prometheus dashboards use a `DS_PROMETHEUS` variable. Do not pin the
  central instance's UIDs (`admin-prod-obs-amw` and so on) here. Pod Console Error Logs
  uses `azure-monitor-oob`.
- The dashboards in `dashboards/dis-core/` with the same titles are **different**. They were
  rebuilt for dis-core and only list dis-core workspaces. Do not copy one over the other.

`scripts/validate-dashboards.py` (CI) checks that every file here parses, has a title, and
has a UID that no other apps-cluster dashboard uses.
