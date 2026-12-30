#!/usr/bin/env python3
"""Validate Helm chart templates, schema JSON, and rendered YAML style."""

import json
import pathlib
import subprocess
import sys

import yaml

CHART_DIR = pathlib.Path("charts/blog")
YAMLLINT_CONFIG = pathlib.Path(".yamllint.yaml")
CI_DIGEST = "ab" * 32
PROFILES = (
    ("default", ()),
    (
        "monitoring",
        (
            "--set",
            "monitoring.enabled=true,monitoring.podMonitor=true",
            "--set",
            "monitoring.prometheusNamespace=observability",
            "--set",
            "monitoring.pushgatewayURL=http://pushgateway:9091",
        ),
    ),
    (
        "ci-reads",
        (
            "--set-string",
            f"ciReads.tokenSha256={CI_DIGEST}",
            "--set",
            "ciReads.perMinute=720",
        ),
    ),
    ("chickun", ("-f", str(CHART_DIR / "values-chickun.yaml"))),
    ("ingress-controller", ("--set", "ingress.controller.enabled=true")),
    (
        "envoy-tls",
        (
            "--set",
            "ingress.enabled=false",
            "--set",
            "envoyGateway.enabled=true",
            "--set",
            "envoyGateway.createGatewayClass=true",
            "--set",
            "publicUrl=https://blog.test",
            "--set",
            "envoyGateway.tlsSecretName=blog-tls",
        ),
    ),
    (
        "envoy-expose-backend",
        (
            "--set",
            "ingress.enabled=false",
            "--set",
            "envoyGateway.enabled=true",
            "--set",
            "envoyGateway.existingGateway.name=shared",
            "--set",
            "envoyGateway.exposeBackend=true",
            "--set",
            "envoyGateway.backendHostname=api.blog.test",
        ),
    ),
)


def _check_schema_and_templates() -> None:
    """Validate schema JSON and template whitespace hygiene."""
    schema_path = CHART_DIR / "values.schema.json"
    json.loads(schema_path.read_text(encoding="utf8"))

    templates_dir = CHART_DIR / "templates"
    for path in sorted(templates_dir.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf8")
        if "\t" in text:
            raise AssertionError(f"{path}: contains tab characters")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if line != line.rstrip(" "):
                raise AssertionError(f"{path}:{lineno}: trailing whitespace")


def _check_ci_reads(name: str, docs: list[dict]) -> None:
    """Verify that both services use the same public URL and CI budget."""
    expected = {"BLOG_PUBLIC_BASE_URL": "http://blog.test"}
    if name == "ci-reads":
        expected["BLOG_CI_TOKEN_SHA256"] = CI_DIGEST
        expected["BLOG_CI_READS_PER_MINUTE"] = "720"
    for service in ("demo-backend", "demo-frontend"):
        deployment = next(
            doc
            for doc in docs
            if doc["kind"] == "Deployment"
            and doc["metadata"]["name"] == service
        )
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        values = {
            env["name"]: env.get("value")
            for env in container["env"]
            if env["name"].startswith("BLOG_CI_")
            or env["name"] == "BLOG_PUBLIC_BASE_URL"
        }
        if values != expected:
            raise AssertionError(
                f"{service}: unexpected build credentials or origin"
            )


def _reject_invalid_ci_reads() -> None:
    """Check that malformed or unbounded CI quotas fail during rendering."""
    for value in (
        "perMinute=0",
        "perMinute=60001",
        "tokenSha256=bad",
        "token=raw",
    ):
        result = subprocess.run(
            [
                "helm",
                "template",
                "demo",
                str(CHART_DIR),
                "--set",
                f"ciReads.{value}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0 or "ciReads" not in result.stderr:
            raise AssertionError(
                f"expected schema rejection for ciReads.{value}"
            )


def _check_monitoring(name: str, docs: list[dict]) -> None:
    """Keep scrapes opt-in, separate from all public HTTP services."""
    enabled = name == "monitoring"
    monitors = [d for d in docs if d["kind"] == "PodMonitor"]
    if len(monitors) != (2 if enabled else 0):
        raise AssertionError(f"{name}: unexpected PodMonitor count")
    for monitor in monitors:
        endpoint = monitor["spec"]["podMetricsEndpoints"][0]
        cred = endpoint["authorization"]["credentials"]
        assert cred == {"name": "demo-credentials", "key": "metrics-token"}
        assert endpoint["port"] == "metrics"
        assert endpoint["followRedirects"] is False
    for doc in docs:
        if doc["kind"] == "Service":
            for port in doc["spec"]["ports"]:
                assert port["targetPort"] not in ["metrics", 9464, 9465]
        if doc["kind"] != "Deployment":
            continue
        component = doc["metadata"]["name"]
        if component not in ("demo-backend", "demo-frontend"):
            continue
        container = doc["spec"]["template"]["spec"]["containers"][0]
        ports = {p["name"]: p["containerPort"] for p in container["ports"]}
        env = {e["name"]: e for e in container["env"]}
        backend = component == "demo-backend"
        bind = "BLOG_METRICS_BIND" if backend else "BLOG_GATEWAY_METRICS_BIND"
        assert ("metrics" in ports) == enabled
        assert (bind in env) == enabled
        assert ("BLOG_METRICS_TOKEN" in env) == (enabled or backend)
        assert ("BLOG_EOL_PUSHGATEWAY_URL" in env) == (enabled and backend)
        if enabled:
            port = 9464 if backend else 9465
            assert ports["metrics"] == port
            assert env[bind]["value"] == f"0.0.0.0:{port}"
            token = env["BLOG_METRICS_TOKEN"]["valueFrom"]["secretKeyRef"]
            assert token["key"] == "metrics-token"
            _check_scrape_policy(docs, port)


def _check_scrape_policy(docs: list[dict], port: int) -> None:
    """Check the metrics-only network policy rule and scraper identity."""
    rules = [
        rule
        for doc in docs
        if doc["kind"] == "NetworkPolicy"
        for rule in doc["spec"]["ingress"]
        if any(p["port"] == port for p in rule.get("ports", []))
    ]
    assert len(rules) == 1
    peer = rules[0]["from"][0]
    assert peer["namespaceSelector"]["matchLabels"] == {
        "kubernetes.io/metadata.name": "observability"
    }
    assert peer["podSelector"]["matchLabels"] == {
        "app.kubernetes.io/name": "prometheus"
    }


def _check_rendered_profile(name: str, extra_args: tuple[str, ...]) -> None:
    """Render one Helm values profile and validate YAML + yamllint."""
    rendered = subprocess.check_output(
        ["helm", "template", "demo", str(CHART_DIR), *extra_args],
        text=True,
    )
    docs = [doc for doc in yaml.safe_load_all(rendered) if doc is not None]
    if not docs:
        raise AssertionError(f"{name}: rendered zero Kubernetes documents")

    _check_monitoring(name, docs)
    if name in ("default", "ci-reads"):
        _check_ci_reads(name, docs)
    normalized = rendered.rstrip("\n") + "\n"
    lint = subprocess.run(
        ["yamllint", "--strict", "-c", str(YAMLLINT_CONFIG), "-"],
        input=normalized,
        text=True,
        capture_output=True,
        check=False,
    )
    if lint.returncode != 0:
        raise AssertionError(
            f"{name}: yamllint failed\n{lint.stdout}{lint.stderr}"
        )
    print(f"{name}: {len(docs)} documents valid")


def main() -> int:
    """Run static template checks and rendered YAML style validation."""
    _check_schema_and_templates()
    _reject_invalid_ci_reads()
    for name, extra_args in PROFILES:
        _check_rendered_profile(name, extra_args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
