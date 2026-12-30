# blog-rs Helm Charts

> **blog-rs 采用源码可用（Source Available）许可证，不是开源软件。**
> 项目采用 [MIT + NO CLAUDE 许可证（MITNC-1.0）](LICENSE)。第 2 条明确排除 Anthropic 及其关联方，因此不符合 [OSI 开源定义第 5 条](https://opensource.org/osd)。第三方组件和素材保留各自的许可证。

[blog Chart](charts/blog) 部署 Pingora 前端网关、Axum 后端、PostgreSQL 和 Valkey。默认仅前端网关接收外部请求。安装前请阅读[部署说明](charts/blog/README.md)并核对 [values.yaml](charts/blog/values.yaml) 中的镜像、存储与入口配置。

[blog-monitoring Chart](charts/blog-monitoring/README.md) 独立部署 Prometheus、Alertmanager、Pushgateway、Grafana 和 Trivy Operator。可选 Pod 清单提供第三套容器与扫描覆盖看板。默认全内网，按集群安装一次，支持 ARM64、逐条漏洞清单、四套合规基准和 `helm test` 规则回归。CI 将包含锁定依赖的归档作为单独的 `monitoring-chart-package` 交付。

## 离线检查

从本仓库根目录执行。以下检查只需要 Helm 和 Bash，无需连接集群。

```bash
helm lint --strict charts/blog
bash scripts/test_helm_routing.sh
```

## 部署准备

1. 在[应用仓库](https://github.com/blog-rs/blog-rs)构建前后端镜像，或提供集群可拉取的已有镜像。并列克隆时，构建脚本位于 `../blog-rs/scripts/build_images.sh`。
2. 按[部署说明](charts/blog/README.md)选择 Ingress 或 Envoy Gateway，确认目标集群和命名空间后再安装。
3. 首次安装后使用[初始化脚本](scripts/helm_setup.py)创建站点管理员。脚本需要 Python 3 和 kubectl。

请将生产凭据保存在集群 Secret 中，避免提交本地配置、渲染结果或 kubeconfig。

## GHCR 发布审批

PR 只运行检查。合并到 `dev` 或 `main` 后，在 [Helm Chart CI](https://github.com/blog-rs/helm-charts/actions/workflows/ci.yml) 核对提交与打包结果。指定管理员选择 **Review deployments**，批准 `public-packages` 后，流水线自动发布到 `oci://ghcr.io/blog-rs/charts/blog` 并匿名拉取比对。拒绝审批会阻止推送。

版本标签需要与 Chart 版本一致。已发布版本的内容不能覆盖，修改 Chart 时请更新版本号。应用 Release 会使用对应 Helm Release 的原始归档。管理员变更时同步更新仓库环境的必需审核人。
