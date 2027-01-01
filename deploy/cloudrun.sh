#!/usr/bin/env bash
# 一条命令部署到 Google Cloud Run（免费额度内运行，带防意外扣费设置）。
#
#   PROJECT_ID=my-project ./deploy/cloudrun.sh
#
# 可选环境变量：
#   REGION=us-central1     区域（Tier 1 区域按最低价计免费额度，建议 us-central1 / us-east1 / us-west1）
#   SERVICE=weiyu          服务名
#   ACCESS_CODE=羽毛球      设置访问口令；ACCESS_CODE=- 表示取消口令；不设则保持现状
#
# 防扣费措施（都在这里设好）：
#   --max-instances 1   最多 1 个实例，被刷也只有 1 个实例在跑
#   --min-instances 0   没人用时缩到 0，不产生费用
#   --cpu-throttling    只在处理请求时分配 CPU（按请求计费，免费额度最大）
#   镜像仓库清理策略     只保留最近 2 个镜像，避免超过 0.5 GB 免费存储
# 预算告警另见 deploy/budget.sh，紧急停用见 deploy/pause.sh。
set -euo pipefail
cd "$(dirname "$0")/.."

: "${PROJECT_ID:?请设置 PROJECT_ID，例如 PROJECT_ID=my-project ./deploy/cloudrun.sh}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-weiyu}"

echo "==> 项目 ${PROJECT_ID}，区域 ${REGION}，服务 ${SERVICE}"
gcloud config set project "${PROJECT_ID}" >/dev/null
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

ENV_ARGS=()
if [ "${ACCESS_CODE:-}" = "-" ]; then
  ENV_ARGS=(--remove-env-vars WEIYU_ACCESS_CODE)
elif [ -n "${ACCESS_CODE:-}" ]; then
  ENV_ARGS=(--update-env-vars "WEIYU_ACCESS_CODE=${ACCESS_CODE}")
fi

echo "==> 构建并部署（首次约 5–8 分钟）"
gcloud run deploy "${SERVICE}" \
  --source . \
  --region "${REGION}" \
  --allow-unauthenticated \
  --port 8080 \
  --cpu 1 \
  --memory 2Gi \
  --cpu-throttling \
  --concurrency 4 \
  --min-instances 0 \
  --max-instances 1 \
  --timeout 300 \
  ${ENV_ARGS[@]+"${ENV_ARGS[@]}"}

echo "==> 设置镜像仓库清理策略（只保留最近 2 个镜像）"
if gcloud artifacts repositories describe cloud-run-source-deploy --location "${REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories set-cleanup-policies cloud-run-source-deploy \
    --location "${REGION}" \
    --policy deploy/artifact-cleanup-policy.json \
    --no-dry-run
fi

URL="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --format 'value(status.url)')"
echo
echo "部署完成：${URL}"
echo "健康检查：curl ${URL}/api/health"
echo "提醒：如果还没设预算告警，运行 BILLING_ACCOUNT=xxxx ./deploy/budget.sh"
