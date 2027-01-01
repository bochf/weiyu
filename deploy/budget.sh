#!/usr/bin/env bash
# 给项目建一个预算告警（默认每月 1 美元，花到 50% / 90% / 100% 以及预测会超出时发邮件）。
#
#   BILLING_ACCOUNT=XXXXXX-XXXXXX-XXXXXX PROJECT_ID=my-project ./deploy/budget.sh
#
# 结算账号 ID 可用 `gcloud billing accounts list` 查看。
# 注意：预算告警只“通知”不“封顶”。真正的封顶靠 cloudrun.sh 里的最大实例数 1 和应用内限流；
# 收到告警后如需立刻停止对外服务，运行 ./deploy/pause.sh。
set -euo pipefail
: "${BILLING_ACCOUNT:?请设置 BILLING_ACCOUNT（gcloud billing accounts list 查看）}"
: "${PROJECT_ID:?请设置 PROJECT_ID}"
BUDGET_USD="${BUDGET_USD:-1}"

gcloud services enable billingbudgets.googleapis.com --project "${PROJECT_ID}"
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format 'value(projectNumber)')"

gcloud billing budgets create \
  --billing-account "${BILLING_ACCOUNT}" \
  --display-name "微羽 ${PROJECT_ID} 防扣费" \
  --budget-amount "${BUDGET_USD}USD" \
  --filter-projects "projects/${PROJECT_NUMBER}" \
  --threshold-rule percent=0.5 \
  --threshold-rule percent=0.9 \
  --threshold-rule percent=1.0 \
  --threshold-rule percent=1.0,basis=forecasted-spend

echo "预算告警已创建：每月 ${BUDGET_USD} 美元，邮件发给结算账号管理员。"
