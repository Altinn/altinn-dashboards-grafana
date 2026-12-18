#!/usr/bin/env python3
"""Validate that every dashboard JSON is wired into a ConfigMap + GrafanaDashboard CR.

Covers three layouts:
  * platform dashboards  -- dashboards/<group>/*.json, wired in dashboards/kustomization.yaml
                            with the CRs in dashboards/dashboards.yaml
  * product dashboards   -- products/<product>/dashboards/*.json, wired in that directory's
                            own kustomization.yaml with the CRs alongside it
  * public dashboards    -- public/dashboards/<group>/*.json, wired in public/kustomization.yaml
                            with the CRs in public/dashboards.yaml

Enforces a 1:1:1 correspondence (JSON <-> configMapGenerator entry <-> GrafanaDashboard CR),
that each CR's folderRef resolves to a GrafanaFolder somewhere in the repo, and that every
product dashboard overlay is registered in the repo-root kustomization.yaml. Public CRs must
pin a publicSharing.accessToken, resync every minute and use only public folders, and only
public/ may target the public-grafana instance.

Apps-cluster dashboards (apps-clusters/<folder>/*.json) are wired the same way in
apps-clusters/kustomization.yaml and apps-clusters/dashboards.yaml, against the folders in
apps-clusters/folders.yaml. The apps clusters apply that folder by path, so it must stay out of
the repo-root kustomization, and its UIDs must be unique.

Product folders (products/<product>/, except the platform-owned datasources/) are reviewed by
the product team alone, so they may only hold dashboards, folders, alert rules, contact points
and notification templates for the central instance, in namespace grafana and in the product's
own folders. Exits non-zero listing every problem.
"""
import os
import sys
import glob
import json
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DASH = os.path.join(ROOT, "dashboards")
PRODUCTS = os.path.join(ROOT, "products")
PUBLIC = os.path.join(ROOT, "public")
APPS = os.path.join(ROOT, "apps-clusters")
PUBLIC_INSTANCE = "public-grafana"
PUBLIC_RESYNC = "1m"
CENTRAL_SELECTOR = {"matchLabels": {"dashboards": "external-grafana"}}
PRODUCT_KINDS = {"GrafanaFolder", "GrafanaDashboard", "GrafanaAlertRuleGroup",
                 "GrafanaContactPoint", "GrafanaNotificationTemplate"}
# Platform-owned paths inside a product folder (see CODEOWNERS).
PLATFORM_DIRS = {"datasources"}
PLATFORM_FILES = {"alerting/external-secret.yaml": {"ExternalSecret"}}
KUSTOMIZATION_KEYS = {"apiVersion", "kind", "namespace", "resources",
                      "configMapGenerator", "generatorOptions"}


def load_all(path):
    with open(path) as f:
        return [d for d in yaml.safe_load_all(f) if d]


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def known_folders():
    """GrafanaFolder names from the platform folders file and every product overlay."""
    names = set()
    sources = [os.path.join(DASH, "folders.yaml")]
    sources += glob.glob(os.path.join(PRODUCTS, "*", "alerting", "*.yaml"))
    for src in sources:
        if not os.path.exists(src):
            continue
        for doc in load_all(src):
            if doc.get("kind") == "GrafanaFolder":
                names.add(doc.get("metadata", {}).get("name"))
    return names


def collect_crs(paths):
    """configMapRef.name -> (cr name, key, folderRef) for every GrafanaDashboard found."""
    out = {}
    for path in paths:
        for doc in load_all(path):
            if doc.get("kind") != "GrafanaDashboard":
                continue
            spec = doc.get("spec", {})
            ref = spec.get("configMapRef") or {}
            out[ref.get("name")] = (
                doc.get("metadata", {}).get("name"), ref.get("key"), spec.get("folderRef"))
    return out


def check_set(label, json_files, kust_path, cr_paths, folders, hint, errors):
    """json_files are paths relative to the kustomization file's directory."""
    kust = load_all(kust_path)[0]
    file_to_cm, cm_to_file = {}, {}
    for g in kust.get("configMapGenerator", []) or []:
        name = g.get("name")
        for fp in g.get("files", []) or []:
            file_to_cm[fp] = name
            cm_to_file[name] = fp

    ref_to_cr = collect_crs(cr_paths)

    # (a) every JSON is wired into a configMapGenerator
    for jf in json_files:
        if jf not in file_to_cm:
            errors.append(f"{label}: {jf} is not wired into a ConfigMap.\n{hint(jf)}")

    # (b) every configMapGenerator file exists on disk
    for fp, name in file_to_cm.items():
        if fp not in json_files:
            errors.append(
                f"{label}: {rel(kust_path)}: configMapGenerator '{name}' "
                f"references missing file '{fp}'.")

    # (c) every ConfigMap has a GrafanaDashboard CR
    for name in sorted(cm_to_file):
        if name not in ref_to_cr:
            errors.append(
                f"{label}: ConfigMap '{name}' has no GrafanaDashboard CR "
                f"(spec.configMapRef.name) in {', '.join(rel(p) for p in cr_paths)}.")

    # (d) every CR points at a real ConfigMap, with the right key + an existing folder
    for ref, (crname, key, folderref) in ref_to_cr.items():
        if ref not in cm_to_file:
            errors.append(
                f"{label}: GrafanaDashboard '{crname}' references ConfigMap '{ref}' that no "
                f"configMapGenerator produces.")
        else:
            want_key = os.path.basename(cm_to_file[ref])
            if key != want_key:
                errors.append(
                    f"{label}: GrafanaDashboard '{crname}': spec.configMapRef.key is '{key}' "
                    f"but ConfigMap '{ref}' contains '{want_key}'.")
        if folderref not in folders:
            errors.append(
                f"{label}: GrafanaDashboard '{crname}': folderRef '{folderref}' has no "
                f"GrafanaFolder in dashboards/folders.yaml or products/*/alerting/.")

    return len(json_files)


def platform_hint(jf):
    cat, fname = jf.split("/", 1)
    base = fname[:-5]
    return (f"    Add to dashboards/kustomization.yaml:\n"
            f"      - name: dashboard-{cat}-{base}\n"
            f"        files:\n"
            f"          - {jf}\n"
            f"    and a GrafanaDashboard CR in dashboards/dashboards.yaml "
            f"(name external-grafana-{cat}-{base}, folderRef external-grafana-{cat}, "
            f"configMapRef name dashboard-{cat}-{base} key {fname}).")


def product_hint(product):
    def _hint(jf):
        base = jf[:-5]
        return (f"    Add to products/{product}/dashboards/kustomization.yaml:\n"
                f"      - name: dashboard-{product}-{base}\n"
                f"        files:\n"
                f"          - {jf}\n"
                f"    and a GrafanaDashboard CR in that directory "
                f"(name external-grafana-{product}-{base}, "
                f"folderRef external-grafana-{product}, "
                f"configMapRef name dashboard-{product}-{base} key {jf}).")
    return _hint


def check_product_kustomization(path, errors):
    kust = load_all(path)[0]
    where = rel(path)
    for key in sorted(set(kust) - KUSTOMIZATION_KEYS):
        errors.append(f"{where}: '{key}' is not allowed in a product kustomization.")
    if kust.get("namespace", "grafana") != "grafana":
        errors.append(f"{where}: namespace must be grafana.")
    local = lambda f: isinstance(f, str) and "/" not in f and f not in (".", "..")
    for res in kust.get("resources", []) or []:
        if not local(res) or not os.path.isfile(os.path.join(os.path.dirname(path), res)):
            errors.append(f"{where}: resource '{res}' must be a file in the same directory.")
    for gen in kust.get("configMapGenerator", []) or []:
        for key in sorted(set(gen) - {"name", "files"}):
            errors.append(f"{where}: configMapGenerator '{gen.get('name')}': '{key}' is not allowed.")
        for f in gen.get("files", []) or []:
            if not local(f):
                errors.append(f"{where}: configMapGenerator file '{f}' must be in the same directory.")
    for key in sorted(set(kust.get("generatorOptions") or {}) - {"disableNameSuffixHash"}):
        errors.append(f"{where}: generatorOptions '{key}' is not allowed.")


def check_product(pdir, errors):
    """Everything a product team can merge on its own review stays in its lane."""
    product = os.path.basename(pdir)
    prefix = f"external-grafana-{product}"
    docs = []
    for dirpath, dirnames, filenames in os.walk(pdir):
        if dirpath == pdir:
            dirnames[:] = [d for d in dirnames if d not in PLATFORM_DIRS]
        for fname in filenames:
            path = os.path.join(dirpath, fname)
            sub = os.path.relpath(path, pdir).replace(os.sep, "/")
            if os.path.islink(path):
                errors.append(f"{rel(path)}: symlinks are not allowed in product folders.")
                continue
            if not fname.endswith((".yaml", ".yml")):
                continue
            if fname == "kustomization.yaml":
                check_product_kustomization(path, errors)
                continue
            for doc in load_all(path):
                docs.append((sub, path, doc))

    own_folders = {d.get("metadata", {}).get("name")
                   for _, _, d in docs if isinstance(d, dict) and d.get("kind") == "GrafanaFolder"}

    for sub, path, doc in docs:
        if not isinstance(doc, dict):
            errors.append(f"{rel(path)}: not a Kubernetes object.")
            continue
        kind = doc.get("kind")
        meta = doc.get("metadata") or {}
        spec = doc.get("spec") or {}
        what = f"{rel(path)}: {kind} '{meta.get('name')}'"
        if kind not in PRODUCT_KINDS | PLATFORM_FILES.get(sub, set()):
            errors.append(f"{what}: kind {kind} is not allowed in a product folder; ask the "
                          f"platform team.")
            continue
        if meta.get("namespace") != "grafana":
            errors.append(f"{what}: metadata.namespace must be grafana.")
        if kind not in PRODUCT_KINDS:
            continue
        if spec.get("instanceSelector") != CENTRAL_SELECTOR:
            errors.append(f"{what}: spec.instanceSelector must be exactly "
                          f"matchLabels: {{dashboards: external-grafana}}.")
        if spec.get("allowCrossNamespaceImport"):
            errors.append(f"{what}: spec.allowCrossNamespaceImport is not allowed.")
        if kind == "GrafanaFolder":
            name = meta.get("name") or ""
            if name != prefix and not name.startswith(prefix + "-"):
                errors.append(f"{what}: folder name must be {prefix} or start with {prefix}-.")
            if "parentFolderUID" in spec:
                errors.append(f"{what}: use parentFolderRef, not parentFolderUID.")
            if "parentFolderRef" in spec and spec["parentFolderRef"] not in own_folders:
                errors.append(f"{what}: parentFolderRef '{spec['parentFolderRef']}' is not "
                              f"one of this product's folders.")
        elif kind in ("GrafanaDashboard", "GrafanaAlertRuleGroup"):
            if "folderUID" in spec:
                errors.append(f"{what}: use folderRef, not folderUID.")
            if spec.get("folderRef") not in own_folders:
                errors.append(f"{what}: folderRef '{spec.get('folderRef')}' is not one of "
                              f"this product's folders ({', '.join(sorted(own_folders)) or 'none'}).")


def main():
    errors = []
    for pdir in sorted(glob.glob(os.path.join(PRODUCTS, "*"))):
        if os.path.isdir(pdir):
            check_product(pdir, errors)

    folders = known_folders()
    total = 0

    # ---- platform dashboards ------------------------------------------------
    platform_files = sorted(
        os.path.relpath(p, DASH).replace(os.sep, "/")
        for p in glob.glob(os.path.join(DASH, "*", "*.json")))
    total += check_set(
        "platform", platform_files,
        os.path.join(DASH, "kustomization.yaml"),
        [os.path.join(DASH, "dashboards.yaml")],
        folders, platform_hint, errors)

    # ---- product dashboards -------------------------------------------------
    root_kust = load_all(os.path.join(ROOT, "kustomization.yaml"))[0]
    registered = set(root_kust.get("resources", []) or [])

    for pdir in sorted(glob.glob(os.path.join(PRODUCTS, "*", "dashboards"))):
        product = os.path.basename(os.path.dirname(pdir))
        json_files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(pdir, "*.json")))
        if not json_files:
            continue

        kust_path = os.path.join(pdir, "kustomization.yaml")
        if not os.path.exists(kust_path):
            errors.append(
                f"product/{product}: {rel(pdir)} holds dashboard JSON but has no "
                f"kustomization.yaml, so nothing is generated.")
            continue

        overlay = f"products/{product}/dashboards"
        if overlay not in registered:
            errors.append(
                f"product/{product}: overlay '{overlay}' is not listed in the repo-root "
                f"kustomization.yaml, so it is never published in the OCI artifact.")

        cr_paths = [p for p in sorted(glob.glob(os.path.join(pdir, "*.yaml")))
                    if os.path.basename(p) != "kustomization.yaml"]
        total += check_set(
            f"product/{product}", json_files, kust_path, cr_paths,
            folders, product_hint(product), errors)

    # ---- public dashboards --------------------------------------------------
    public_files = sorted(
        os.path.relpath(p, PUBLIC).replace(os.sep, "/")
        for p in glob.glob(os.path.join(PUBLIC, "dashboards", "*", "*.json")))
    if public_files:
        if "public" not in registered:
            errors.append(
                "public: overlay 'public' is not listed in the repo-root kustomization.yaml, "
                "so it is never published in the OCI artifact.")
        public_folders = {
            d.get("metadata", {}).get("name")
            for d in load_all(os.path.join(PUBLIC, "folders.yaml"))
            if d.get("kind") == "GrafanaFolder"}
        public_crs = os.path.join(PUBLIC, "dashboards.yaml")
        total += check_set(
            "public", public_files, os.path.join(PUBLIC, "kustomization.yaml"), [public_crs],
            public_folders,
            lambda jf: "    Add it to SOURCES in scripts/build-public-dashboards.py, then wire "
                       "it in public/kustomization.yaml and public/dashboards.yaml.",
            errors)
        for doc in load_all(public_crs) + load_all(os.path.join(PUBLIC, "folders.yaml")):
            kind = doc.get("kind")
            name = doc.get("metadata", {}).get("name")
            spec = doc.get("spec", {})
            if spec.get("resyncPeriod") != PUBLIC_RESYNC:
                errors.append(
                    f"public: {kind} '{name}' needs spec.resyncPeriod: {PUBLIC_RESYNC}; the "
                    f"instance comes back empty after a restart and is only refilled on resync.")
            if kind == "GrafanaDashboard" and not (spec.get("publicSharing") or {}).get("accessToken"):
                errors.append(
                    f"public: GrafanaDashboard '{name}' has no spec.publicSharing.accessToken; "
                    f"without a pinned token the public link changes when the pod restarts.")

    # ---- apps-cluster dashboards --------------------------------------------
    # Applied by every apps cluster from the same artifact with path ./apps-clusters; must never
    # reach the central Grafana through the repo-root aggregate.
    apps_files = sorted(
        os.path.relpath(p, APPS).replace(os.sep, "/")
        for p in glob.glob(os.path.join(APPS, "*", "*.json")))
    apps_count = 0
    if apps_files:
        if "apps-clusters" in registered:
            errors.append(
                "apps-clusters: must not be listed in the repo-root kustomization.yaml; these "
                "dashboards are applied by the apps clusters with path ./apps-clusters, not by central.")
        apps_folders = {
            d.get("metadata", {}).get("name")
            for d in load_all(os.path.join(APPS, "folders.yaml"))
            if d.get("kind") == "GrafanaFolder"}
        apps_count = check_set(
            "apps-clusters", apps_files, os.path.join(APPS, "kustomization.yaml"),
            [os.path.join(APPS, "dashboards.yaml")], apps_folders,
            lambda jf: "    Add it to apps-clusters/kustomization.yaml and a GrafanaDashboard "
                       "CR to apps-clusters/dashboards.yaml.",
            errors)
        uids = {}
        for jf in apps_files:
            path = os.path.join(APPS, jf)
            try:
                with open(path) as f:
                    uid = json.load(f).get("uid")
            except ValueError as e:
                errors.append(f"apps-clusters: {rel(path)} is not valid JSON: {e}")
                continue
            if not uid:
                errors.append(f"apps-clusters: {rel(path)} has no uid.")
            elif uid in uids:
                errors.append(f"apps-clusters: {rel(path)} reuses uid '{uid}' from {uids[uid]}.")
            else:
                uids[uid] = rel(path)

    # Only public/ may target the public instance, so a mislabelled CR cannot publish an
    # internal dashboard.
    for path in glob.glob(os.path.join(ROOT, "**", "*.yaml"), recursive=True):
        if path.startswith(PUBLIC + os.sep) or "/examples/" in path or "/.github/" in path:
            continue
        for doc in load_all(path):
            if not isinstance(doc, dict):
                continue
            selector = (doc.get("spec") or {}).get("instanceSelector") or {}
            if (selector.get("matchLabels") or {}).get("dashboards") == PUBLIC_INSTANCE:
                errors.append(
                    f"{rel(path)}: {doc.get('kind')} '{doc.get('metadata', {}).get('name')}' "
                    f"targets the {PUBLIC_INSTANCE} instance outside public/.")

    if errors:
        print(f"FAIL: dashboard wiring validation ({len(errors)} problem(s)):\n")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    print(f"OK: {total} central and {apps_count} apps-cluster dashboard JSON <-> ConfigMap <-> "
          f"GrafanaDashboard, all folderRefs resolve.")


if __name__ == "__main__":
    main()
