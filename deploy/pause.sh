#!/usr/bin/env bash
# 紧急停用 / 恢复对外服务（不删服务，不产生计算费用）。
#
#   PROJECT_ID=my-project ./deploy/pause.sh          停用：外网访问全部被拒
#   PROJECT_ID=my-project ./deploy/pause.sh resume   恢复
set -euo pipefail
: "${PROJECT_ID:?请设置 PROJECT_ID}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-weiyu}"
if [ "${1:-pause}" = "resume" ]; then
  gcloud run services update "${SERVICE}" --project "${PROJECT_ID}" --region "${REGION}" --ingress all
  echo "已恢复对外访问。"
else
  gcloud run services update "${SERVICE}" --project "${PROJECT_ID}" --region "${REGION}" --ingress internal
  echo "已停用：外网请求会被拒绝，不再产生计算费用。恢复：./deploy/pause.sh resume"
fi
