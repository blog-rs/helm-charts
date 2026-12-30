#!/usr/bin/env python3
"""Run Trivy against rendered Kubernetes objects, including the dependency."""

import json
import pathlib
import subprocess
import tempfile

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
SWITCHES = {
    "OPERATOR_ACCESS_GLOBAL_SECRETS_SERVICE_ACCOUNTS": "false",
    "OPERATOR_EXPOSED_SECRET_SCANNER_ENABLED": "true",
    "OPERATOR_METRICS_EXPOSED_SECRET_INFO_ENABLED": "false",
    "OPERATOR_PRIVATE_REGISTRY_SCAN_SECRETS_NAMES": "{}",
}
MESSAGE = (
    "ConfigMap 'trivy-operator-config' in 'monitoring' namespace stores"
    " secrets in key(s) or value(s) '{"
    + ", ".join(json.dumps(k) for k in SWITCHES)
    + "}'"
)


def is_operator_switches(docs, issue):
    """Accept only the known upstream flag names, object and exact values."""
    if (
        issue["ID"] != "KSV-0109"
        or issue.get("Query") != "data.builtin.kubernetes.KSV0109.deny"
        or issue["Severity"] != "HIGH"
        or issue["Message"] != MESSAGE
    ):
        return False
    matches = [
        doc
        for doc in docs
        if doc["kind"] == "ConfigMap"
        and doc["metadata"]["name"] == "trivy-operator-config"
        and doc["metadata"].get("namespace") == "monitoring"
    ]
    return len(matches) == 1 and all(
        matches[0]["data"].get(k) == v for k, v in SWITCHES.items()
    )


def check(docs, report):
    """Fail closed on a skipped scan or any other high or critical finding."""
    results = report.get("Results") or []
    if not any(
        r.get("Type") == "kubernetes"
        and r.get("MisconfSummary", {}).get("Successes")
        for r in results
    ):
        raise ValueError("Trivy did not check Kubernetes manifests")
    problems = []
    for result in results:
        for item in result.get("Misconfigurations") or []:
            if is_operator_switches(docs, item):
                print("KSV-0109: verified the four non-secret operator flags")
                continue
            print(item["Severity"], item["ID"], item["Title"])
            if item["Severity"] in {"HIGH", "CRITICAL"}:
                problems.append(item["ID"])
    if problems:
        raise ValueError(f"Blocking Kubernetes findings: {problems}")


def main():
    """Check both the private default and an integrated installation."""
    for profile in [
        "blog.enabled=false",
        "blog.enabled=true,podInventory.enabled=true,grafana.nodePort=30030,alertmanager.webhookSecret=notify",
    ]:
        print("Validating", profile, flush=True)
        with tempfile.TemporaryDirectory() as base:
            path = pathlib.Path(base) / "rendered.yaml"
            rendered = subprocess.check_output(
                [
                    "helm",
                    "template",
                    "ops",
                    str(ROOT / "charts/blog-monitoring"),
                    "-n",
                    "monitoring",
                    "--kube-version",
                    "1.37.0",
                    "--set",
                    profile,
                ]
            )
            path.write_bytes(rendered)
            report = subprocess.check_output(
                [
                    "trivy",
                    "config",
                    "--disable-telemetry",
                    "--skip-version-check",
                    "--format",
                    "json",
                    str(path),
                ]
            )
            check(
                [doc for doc in yaml.safe_load_all(rendered) if doc],
                json.loads(report),
            )


if __name__ == "__main__":
    main()
