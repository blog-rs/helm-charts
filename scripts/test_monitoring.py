#!/usr/bin/env python3
"""Check security and functionality of the packaged monitoring release."""

import base64
import json
import pathlib
import subprocess
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


def render(chart="blog-monitoring", *opts):
    """Render one release with optional Helm command-line overrides."""
    result = subprocess.run(
        [
            "helm",
            "template",
            "ops",
            str(ROOT / "charts" / chart),
            "-n",
            "monitoring",
            "--kube-version",
            "1.37.0",
            *opts,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip())
    return [x for x in yaml.safe_load_all(result.stdout) if x]


def pick(docs, kind, name):
    """Select the named manifest, failing the test if absent."""
    return next(
        x for x in docs if x["kind"] == kind and x["metadata"]["name"] == name
    )


class MonitoringTest(unittest.TestCase):
    """Only Grafana may be opted into NodePort; the scraper stays private."""

    @classmethod
    def setUpClass(cls):
        """Reuse the private default release across checks."""
        cls.docs = render()

    def test_private(self):
        """Do not expose monitoring ports by default."""
        ports = {
            s["metadata"]["name"]: s["spec"].get("type", "ClusterIP")
            for s in self.docs
            if s["kind"] == "Service"
        }
        self.assertIn("ops-prometheus", ports)
        self.assertEqual(set(ports.values()), {"ClusterIP"})
        self.assertFalse(any(x["kind"] == "Ingress" for x in self.docs))

    def test_coverage(self):
        """Check severities, telemetry settings, standards and dashboards."""
        data = pick(self.docs, "ConfigMap", "trivy-operator-trivy-config")[
            "data"
        ]
        self.assertEqual(
            set(data["trivy.severity"].split(",")),
            {"UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL"},
        )
        self.assertEqual(
            str(data.get("trivy.ignoreUnfixed", "false")).lower(), "false"
        )
        scan = yaml.safe_load(data["trivy.configFile"])["scan"]
        self.assertIs(scan["disable-telemetry"], True)
        self.assertIs(scan["skip-version-check"], True)
        self.assertGreaterEqual(
            sum(r["kind"] == "ClusterComplianceReport" for r in self.docs), 4
        )
        charts = pick(self.docs, "ConfigMap", "ops-dashboards")["data"]
        boards = {json.loads(doc)["uid"] for doc in charts.values()}
        self.assertIn("blog-security", boards)
        self.assertIn("blog-rs-overview", boards)

    def test_security_filters(self):
        """Check filters, manual review and credential references."""
        boards = pick(self.docs, "ConfigMap", "ops-dashboards")["data"]
        dash = json.loads(boards["security.json"])
        filters = {v["name"]: v for v in dash["templating"]["list"]}
        self.assertEqual(set(filters), {"ns", "repo", "level"})
        for option in filters.values():
            self.assertFalse(option["multi"])
            self.assertTrue(option["includeAll"])
        self.assertEqual(
            set(filters["level"]["query"].split(",")),
            {"Critical", "High", "Medium", "Low", "Unknown"},
        )
        panels = {p["title"]: p["targets"][0]["expr"] for p in dash["panels"]}
        for variable in filters:
            self.assertIn("${" + variable + ":regex}", panels["镜像漏洞清单"])
        self.assertIn("trivy_vulnerability_id", panels["镜像漏洞清单"])
        self.assertIn("trivy_compliance_info", panels["通过的检查项"])
        self.assertIn("trivy_cluster_compliance", panels["待人工复核"])
        self.assertNotIn(
            "datasources.yaml",
            pick(self.docs, "ConfigMap", "ops-monitoring")["data"],
        )
        ds = pick(self.docs, "Secret", "ops-datasource")["data"][
            "datasources.yaml"
        ]
        prop = yaml.safe_load(base64.b64decode(ds))["datasources"][0]
        self.assertEqual(
            prop["secureJsonData"],
            {"basicAuthPassword": "$BLOG_PROMETHEUS_PASSWORD"},
        )
        self.assertEqual(prop["uid"], "blog-prometheus")
        self.assertEqual(prop["url"], "http://ops-prometheus:9090")

    def test_network_and_auth(self):
        """Check authenticated scrapes and opt-in discovery services."""
        docs = render(
            "blog-monitoring",
            "--set",
            "blog.enabled=true,grafana.nodePort=30030",
        )
        for name in ("prometheus", "pushgateway", "alertmanager", "grafana"):
            spec = pick(docs, "Service", "ops-" + name)["spec"]
            if name == "grafana":
                self.assertEqual(spec["ports"][0]["nodePort"], 30030)
            else:
                self.assertEqual(spec["type"], "ClusterIP")
                self.assertNotIn("nodePort", spec["ports"][0])
                pick(docs, "NetworkPolicy", "ops-" + name)
            pod = pick(docs, "StatefulSet", "ops-" + name)["spec"]["template"][
                "spec"
            ]
            self.assertFalse(pod["automountServiceAccountToken"])
            self.assertTrue(pod["securityContext"]["runAsNonRoot"])
            self.assertTrue(
                pod["containers"][0]["securityContext"][
                    "readOnlyRootFilesystem"
                ]
            )
        config = pick(docs, "ConfigMap", "ops-monitoring")["data"]
        jobs = yaml.safe_load(config["prometheus.yml"])["scrape_configs"]
        self.assertEqual(len(jobs), 6)
        for job in jobs:
            if job["job_name"] in ("blog-backend", "blog-gateway"):
                self.assertFalse(job["follow_redirects"])
                self.assertEqual(
                    job["authorization"]["credentials_file"],
                    "/etc/blog-auth/metrics-token",
                )
                self.assertIn(job["dns_sd_configs"][0]["port"], (9464, 9465))
        prom = pick(docs, "StatefulSet", "ops-prometheus")
        args = prom["spec"]["template"]["spec"]["containers"][0]["args"]
        self.assertIn("--query.lookback-delta=90s", args)
        self.assertNotIn("webhook_configs", config["alertmanager.yml"])
        rules = yaml.safe_load(config["security.rules.yml"])["groups"]
        self.assertIn(
            "BlogMetricsMissing",
            {r["alert"] for g in rules for r in g["rules"]},
        )

    def test_pod_inventory(self):
        """Only the opt-in read-only collector can list and watch pods."""
        self.assertFalse(
            any(
                x["kind"] == "Deployment"
                and x["metadata"]["name"] == "ops-pods"
                for x in self.docs
            )
        )
        docs = render(
            "blog-monitoring",
            "--set",
            "podInventory.enabled=true,blog.enabled=true",
        )
        role = pick(docs, "ClusterRole", "ops-pods.monitoring")
        self.assertEqual(
            role["rules"],
            [
                {
                    "apiGroups": [""],
                    "resources": ["pods"],
                    "verbs": ["list", "watch"],
                }
            ],
        )
        binding = pick(docs, "ClusterRoleBinding", "ops-pods.monitoring")
        self.assertEqual(
            binding["subjects"],
            [
                {
                    "kind": "ServiceAccount",
                    "name": "ops-pods",
                    "namespace": "monitoring",
                }
            ],
        )
        self.assertEqual(binding["roleRef"]["name"], role["metadata"]["name"])
        pod = pick(docs, "Deployment", "ops-pods")["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "ops-pods")
        args = pod["containers"][0]["args"]
        self.assertIn("--resources=pods", args)
        self.assertIn(
            "kube_pod_init_container_info",
            next(k for k in args if k.startswith("--metric-allowlist=")),
        )
        self.assertTrue(
            pod["containers"][0]["securityContext"]["readOnlyRootFilesystem"]
        )
        service = pick(docs, "Service", "ops-pods")["spec"]
        self.assertEqual(service["type"], "ClusterIP")
        self.assertEqual(len(service["ports"]), 1)
        ingress = pick(docs, "NetworkPolicy", "ops-pods")["spec"]["ingress"]
        self.assertEqual(len(ingress), 1)
        self.assertEqual(
            ingress[0]["from"][0]["podSelector"]["matchLabels"][
                "app.kubernetes.io/name"
            ],
            "prometheus",
        )
        config = pick(docs, "ConfigMap", "ops-monitoring")["data"]
        self.assertIn(
            "blog-pods",
            [
                j["job_name"]
                for j in yaml.safe_load(config["prometheus.yml"])[
                    "scrape_configs"
                ]
            ],
        )
        self.assertIn("PodInventoryUnavailable", config["security.rules.yml"])
        self.assertNotIn(
            "PodInventoryUnavailable",
            pick(self.docs, "ConfigMap", "ops-monitoring")["data"][
                "security.rules.yml"
            ],
        )
        boards = pick(docs, "ConfigMap", "ops-dashboards")["data"]
        self.assertEqual(json.loads(boards["pods.json"])["uid"], "blog-pods")
        self.assertNotIn(
            "pods.json", pick(self.docs, "ConfigMap", "ops-dashboards")["data"]
        )
        dashboard = json.loads(boards["security.json"])
        self.assertIn("/d/blog-pods", [x["url"] for x in dashboard["links"]])
        self.assertIn(
            "trivy:report_scope",
            next(
                p for p in dashboard["panels"] if p["title"] == "镜像漏洞清单"
            )["targets"][0]["expr"],
        )

    def test_privacy(self):
        """Guard server, operator, scan jobs and Grafana independently."""
        private = pick(self.docs, "ConfigMap", "trivy-private-settings")["data"]
        deploy = pick(self.docs, "Deployment", "trivy-operator")
        operator = deploy["spec"]["template"]["spec"]["containers"][0]
        labels = {
            "app.kubernetes.io/managed-by": "trivy-operator",
            "vulnerabilityReport.scanner": "Trivy",
        }
        name = "trivy-privacy.ops.monitoring"
        policy = pick(self.docs, "MutatingAdmissionPolicy", name)["spec"]
        match = policy["matchConstraints"]
        self.assertEqual(match["objectSelector"]["matchLabels"], labels)
        self.assertEqual(
            match["namespaceSelector"]["matchLabels"][
                "kubernetes.io/metadata.name"
            ],
            "monitoring",
        )
        self.assertEqual(match["resourceRules"][0]["operations"], ["CREATE"])
        self.assertEqual(
            pick(self.docs, "ValidatingAdmissionPolicyBinding", name)["spec"][
                "validationActions"
            ],
            ["Deny"],
        )
        for key in ("TRIVY_SKIP_VERSION_CHECK", "TRIVY_DISABLE_TELEMETRY"):
            self.assertIn({"name": key, "value": "true"}, operator["env"])
            self.assertEqual(private[key], "true")
            for field in ("containers", "initContainers"):
                self.assertIn(
                    "Object.spec." + field + '.env{name: "' + key + '"',
                    policy["mutations"][0]["applyConfiguration"]["expression"],
                )
        server = pick(self.docs, "StatefulSet", "trivy-server")["spec"][
            "template"
        ]["spec"]
        self.assertIn(
            {"configMapRef": {"name": "trivy-private-settings"}},
            server["containers"][0]["envFrom"],
        )
        grafana = pick(self.docs, "StatefulSet", "ops-grafana")["spec"][
            "template"
        ]["spec"]
        env = grafana["containers"][0]["env"]
        for key in (
            "ENABLED",
            "REPORTING_ENABLED",
            "CHECK_FOR_UPDATES",
            "CHECK_FOR_PLUGIN_UPDATES",
        ):
            self.assertIn(
                {"name": "GF_ANALYTICS_" + key, "value": "false"}, env
            )

    def test_reject_unsafe_values(self):
        """Reject settings that silently disable controls or expose services."""
        for setting in (
            "prometheus.nodePort=30090",
            "grafana.nodePort=9090",
            "trivy-operator.operator.namespace=elsewhere",
            "trivy-operator.operator.metricsVulnIdEnabled=false",
            "trivy-operator.operator.accessGlobalSecretsAndServiceAccount=true",
            "trivy-operator.trivy.ignoreUnfixed=true",
            "trivy-operator.trivy.configFile.scan.disable-telemetry=false",
            "trivy-operator.trivy.valuesFromConfigMap=elsewhere",
            "trivy-operator.extraEnv[0].name=TRIVY_DISABLE_TELEMETRY,trivy-operator.extraEnv[0].value=false",
            "trivy-operator.trivy.severity=CRITICAL",
            "trivy-operator.compliance.reportType=all",
            "trivy-operator.service.type=NodePort",
            "trivy-operator.trivyOperator.skipInitContainers=true",
            "blog.site=bad;site",
        ):
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                render("blog-monitoring", "--set", setting)

    def test_blog_gateway(self):
        """Check application metrics discovery and the opt-in VM gateway."""
        docs = render(
            "blog",
            "--set",
            "monitoring.enabled=true,monitoring.headlessServices=true,ingress.enabled=false,frontend.nodePort=30080",
        )
        self.assertEqual(
            pick(docs, "Service", "ops-frontend")["spec"]["ports"][0][
                "nodePort"
            ],
            30080,
        )
        for component, port in (("backend", 9464), ("frontend", 9465)):
            metrics = pick(docs, "Service", "ops-" + component + "-metrics")[
                "spec"
            ]
            self.assertEqual(metrics["clusterIP"], "None")
            self.assertEqual(
                metrics["ports"],
                [{"name": "metrics", "port": port, "targetPort": "metrics"}],
            )
        for opts in (
            "monitoring.headlessServices=true",
            "networkPolicy.enabled=false,monitoring.enabled=true,monitoring.headlessServices=true",
            "frontend.nodePort=30080",
        ):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                render("blog", "--set", opts)

    def test_arm64_and_job_defaults(self):
        """Check ARM64 manifest selection and implicit SBOM configuration."""
        docs = render(
            "blog-monitoring",
            "-f",
            str(ROOT / "charts/blog-monitoring/values-arm64.yaml"),
        )
        values = pick(docs, "ConfigMap", "trivy-operator-trivy-config")["data"]
        config = yaml.safe_load(values["trivy.configFile"])
        self.assertEqual(config["image"]["platform"], "linux/arm64")
        self.assertTrue(config["scan"]["disable-telemetry"])
        spec = pick(docs, "ConfigMap", "trivy-operator")["data"]
        volume = json.loads(spec["scanJob.customVolumes"])[0]
        mount = json.loads(spec["scanJob.customVolumesMount"])[0]
        self.assertEqual(volume["name"], mount["name"])
        self.assertEqual(mount["mountPath"], "/trivy.yaml")
        self.assertTrue(mount["readOnly"])
        self.assertEqual(
            volume["configMap"]["items"][0]["key"], "trivy.configFile"
        )
        hook = pick(docs, "Pod", "ops-verify")
        self.assertEqual(
            hook["metadata"]["annotations"]["helm.sh/hook"], "test"
        )
        self.assertFalse(hook["spec"]["automountServiceAccountToken"])
        self.assertFalse(
            any("secret" in vol for vol in hook["spec"]["volumes"])
        )

    def test_optional_webhook(self):
        """Pass an optional webhook by file, never by embedding a URL."""
        docs = render(
            "blog-monitoring", "--set", "alertmanager.webhookSecret=notify"
        )
        data = pick(docs, "ConfigMap", "ops-monitoring")["data"]
        route = yaml.safe_load(data["alertmanager.yml"])["receivers"][0]
        self.assertEqual(
            route["webhook_configs"][0]["url_file"], "/etc/blog-webhook/url"
        )
        spec = pick(docs, "StatefulSet", "ops-alertmanager")["spec"][
            "template"
        ]["spec"]
        self.assertIn(
            "notify",
            [v.get("secret", {}).get("secretName") for v in spec["volumes"]],
        )
