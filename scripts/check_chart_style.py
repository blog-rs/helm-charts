#!/usr/bin/env python3
"""Validate Helm chart templates, schema JSON, and rendered YAML style."""

import json
import pathlib
import subprocess
import sys

import yaml

CHART_DIR = pathlib.Path("charts/blog")
YAMLLINT_CONFIG = pathlib.Path(".yamllint.yaml")
PROFILES = (
    ("default", ()),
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


def _check_rendered_profile(name: str, extra_args: tuple[str, ...]) -> None:
    """Render one Helm values profile and validate YAML + yamllint."""
    rendered = subprocess.check_output(
        ["helm", "template", "demo", str(CHART_DIR), *extra_args],
        text=True,
    )
    docs = [doc for doc in yaml.safe_load_all(rendered) if doc is not None]
    if not docs:
        raise AssertionError(f"{name}: rendered zero Kubernetes documents")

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
    for name, extra_args in PROFILES:
        _check_rendered_profile(name, extra_args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
