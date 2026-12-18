#!/usr/bin/env python3
"""Initializes the blog through kubectl on a single-node k3s cluster."""

import argparse
from collections import abc
import contextlib
import getpass
import http.client
import json
import subprocess


@contextlib.contextmanager
def _forward_gateway(
    namespace: str, release: str
) -> abc.Iterator[http.client.HTTPConnection]:
    """Yields a loopback connection while the gateway tunnel is running."""
    # kubectl 选择空闲端口，凭据不经过公网入口或命令行。
    with subprocess.Popen(
        [
            "kubectl",
            "-n",
            namespace,
            "port-forward",
            "--address=127.0.0.1",
            f"service/{release}-frontend",
            ":80",
        ],
        text=True,
        stdout=subprocess.PIPE,
    ) as forward:
        try:
            line = forward.stdout.readline()
            if not line.startswith("Forwarding from 127.0.0.1:"):
                raise SystemExit("无法建立端口转发。")
            port = int(line.split(":")[1].split()[0])
            connection = http.client.HTTPConnection(
                "127.0.0.1", port, timeout=30
            )
            try:
                yield connection
            finally:
                connection.close()
        finally:
            forward.terminate()


def _read_token(namespace: str, release: str, image: str) -> str:
    """Reads the bootstrap token through a temporary read-only pod."""

    def kubectl(*args, body=None):
        return subprocess.run(
            ["kubectl", "-n", namespace, *args],
            input=json.dumps(body) if body is not None else None,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()

    # Distroless 镜像没有 cat。用临时 Pod 只读挂载同一个 RWO 卷。
    reader = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"generateName": "blog-setup-"},
        "spec": {
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "activeDeadlineSeconds": 90,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 10001,
                "runAsGroup": 10001,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "reader",
                    "image": image,
                    "command": ["sleep", "80"],
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "volumeMounts": [
                        {
                            "name": "run",
                            "mountPath": "/run/blog",
                            "readOnly": True,
                        }
                    ],
                }
            ],
            "volumes": [
                {
                    "name": "run",
                    "persistentVolumeClaim": {
                        "claimName": release + "-backend",
                        "readOnly": True,
                    },
                }
            ],
        },
    }
    pod = kubectl("create", "-f", "-", "-o", "name", body=reader)
    try:
        kubectl("wait", "--for=condition=Ready", "--timeout=60s", pod)
        return kubectl("exec", pod, "--", "cat", "/run/blog/bootstrap-token")
    finally:
        kubectl("delete", pod, "--wait=false")


def _setup(
    namespace: str, release: str, username: str, email: str, image: str
) -> None:
    """Creates the first administrator via the selected gateway."""
    with _forward_gateway(namespace, release) as conn:
        conn.request("GET", "/api/v1/setup")
        status = conn.getresponse()
        if status.status != 200:
            raise SystemExit(f"无法查询站点状态，HTTP {status.status}。")
        if json.load(status)["data"]["setup_completed"]:
            raise SystemExit("站点已初始化，无需重复执行。")

        password = getpass.getpass("管理员密码（至少 12 个字符）: ")
        if len(password) < 12 or password != getpass.getpass("再次输入密码: "):
            raise SystemExit("密码长度不足或两次输入不一致。")

        origin = subprocess.check_output(
            [
                "kubectl",
                "-n",
                namespace,
                "get",
                "deployment",
                release + "-backend",
                "-o",
                "jsonpath={.spec.template.spec.containers[0].env"
                '[?(@.name=="BLOG_PUBLIC_BASE_URL")].value}',
            ],
            text=True,
        ).strip()
        token = _read_token(namespace, release, image)
        conn.close()  # 等待密码输入期间网关可能已关闭空闲连接。
        conn.request(
            "POST",
            "/api/v1/setup",
            json.dumps(
                {
                    "username": username,
                    "email": email,
                    "password": password,
                    "token": token,
                }
            ),
            {
                "Content-Type": "application/json",
                "Origin": origin,
                "Sec-Fetch-Site": "same-origin",
            },
        )
        response = conn.getresponse()
        if response.status != 201:
            raise SystemExit(
                f"初始化失败，HTTP {response.status}。请检查账号及令牌。"
            )
        print("站点初始化成功。请登录后台并绑定两步验证。")


def main() -> None:
    """Parses command-line options and initializes the selected release."""
    parser = argparse.ArgumentParser(
        description="通过当前 kubectl 上下文初始化博客，适用于本地单节点 k3s。"
    )
    parser.add_argument("namespace")
    parser.add_argument("release")
    parser.add_argument("username")
    parser.add_argument("email")
    parser.add_argument("--image", default="busybox:1.37.0")
    try:
        _setup(**vars(parser.parse_args()))
    except subprocess.CalledProcessError as error:
        raise SystemExit((error.stderr or "").strip() or str(error)) from None


if __name__ == "__main__":
    main()
