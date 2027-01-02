#!/usr/bin/env bash
# 开通“登录 + 训练记录”（一次性设置，可重复运行；只改服务配置，不重新构建镜像）。
#
#   PROJECT_ID=my-project ./deploy/accounts.sh
#
# 它会：
#   1. 开启 Firestore 和 Secret Manager，创建 Firestore 的 (default) 数据库（每个项目只有它享受免费额度）
#   2. 生成签名密钥存进 Secret Manager（weiyu-secret；已存在就不动，换了它所有人要重新登录）
#   3. 给 Cloud Run 的运行账号授权读写 Firestore、读取这些密钥
#   4. 更新服务：WEIYU_STORE=firestore、WEIYU_PUBLIC_URL、密钥以环境变量形式注入
#
# 开通 Google 登录（先在 Google Cloud 控制台建好 OAuth 客户端，步骤见 README）后再运行一次，并带上：
#   GOOGLE_CLIENT_ID=xxx.apps.googleusercontent.com   客户端 ID。客户端密钥会提示你粘贴，不会显示、不进命令历史
#   GOOGLE_SECRET_UPDATE=1   已经存过客户端密钥、需要换新的时候加上
#
# 以后拿到微信服务号，再运行一次并带上：
#   WECHAT_APPID=wx...       服务号（或接口测试号）的 AppID。AppSecret 会提示你粘贴，不会显示、不进命令历史
#   WECHAT_SECRET_UPDATE=1   已经存过 AppSecret、需要换新的时候加上
#   WECHAT_VERIFY=xxxx       微信后台配置“网页授权域名”时下载的 MP_verify_xxxx.txt 里的内容
#
# 可选：REGION（默认 us-east4）、SERVICE（默认 weiyu）、FIRESTORE_LOCATION（默认与 REGION 相同）
#
# 费用：Firestore 免费额度为每天 5 万次读、2 万次写、1 GiB 存储；Secret Manager 每个结算账号每月
# 6 个活跃密钥版本、1 万次访问免费。本项目用 2–3 个密钥，每次实例启动读一次。
set -euo pipefail
cd "$(dirname "$0")/.."

: "${PROJECT_ID:?请设置 PROJECT_ID，例如 PROJECT_ID=my-project ./deploy/accounts.sh}"
REGION="${REGION:-us-east4}"
SERVICE="${SERVICE:-weiyu}"
FIRESTORE_LOCATION="${FIRESTORE_LOCATION:-$REGION}"

gcloud config set project "${PROJECT_ID}" >/dev/null
echo "==> 开启 Firestore、Secret Manager"
gcloud services enable firestore.googleapis.com secretmanager.googleapis.com

if gcloud firestore databases describe --database="(default)" >/dev/null 2>&1; then
  echo "==> Firestore (default) 数据库已存在"
else
  echo "==> 创建 Firestore (default) 数据库（${FIRESTORE_LOCATION}）"
  gcloud firestore databases create --database="(default)" --location="${FIRESTORE_LOCATION}" --type=firestore-native
fi

URL="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --format 'value(status.url)' 2>/dev/null || true)"
if [ -z "${URL}" ]; then
  echo "没找到服务 ${SERVICE}（${REGION}），请先部署一次：./deploy/cloudrun.sh" >&2
  exit 1
fi

SA="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --format 'value(spec.template.spec.serviceAccountName)')"
if [ -z "${SA}" ]; then
  PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format 'value(projectNumber)')"
  SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
fi
echo "==> 运行账号 ${SA}：授权读写 Firestore"
gcloud projects add-iam-policy-binding "${PROJECT_ID}" --member "serviceAccount:${SA}" \
  --role roles/datastore.user --condition=None >/dev/null

ensure_secret() {  # 创建空密钥（若不存在）并授权运行账号读取
  gcloud secrets describe "$1" >/dev/null 2>&1 || gcloud secrets create "$1" --replication-policy=automatic >/dev/null
  gcloud secrets add-iam-policy-binding "$1" --member "serviceAccount:${SA}" \
    --role roles/secretmanager.secretAccessor >/dev/null
}
has_version() { [ -n "$(gcloud secrets versions list "$1" --filter='state=ENABLED' --format='value(name)' --limit=1)" ]; }

echo "==> 签名密钥 weiyu-secret"
ensure_secret weiyu-secret
if ! has_version weiyu-secret; then
  head -c 32 /dev/urandom | base64 | tr -d '\n' | gcloud secrets versions add weiyu-secret --data-file=- >/dev/null
  echo "    已生成（内容不显示）"
fi

ENVS="WEIYU_STORE=firestore,WEIYU_PUBLIC_URL=${URL}"
SECRETS="WEIYU_SECRET=weiyu-secret:latest"

if [ -n "${GOOGLE_CLIENT_ID:-}" ]; then
  echo "==> Google 客户端密钥（google-client-secret）"
  ensure_secret google-client-secret
  if ! has_version google-client-secret || [ "${GOOGLE_SECRET_UPDATE:-}" = "1" ]; then
    read -r -s -p "    粘贴 OAuth 客户端密钥（不会显示）：" G_SECRET; echo
    [ -n "${G_SECRET}" ] || { echo "没有输入客户端密钥" >&2; exit 1; }
    printf '%s' "${G_SECRET}" | gcloud secrets versions add google-client-secret --data-file=- >/dev/null
    unset G_SECRET
  fi
  ENVS="${ENVS},WEIYU_GOOGLE_CLIENT_ID=${GOOGLE_CLIENT_ID}"
  SECRETS="${SECRETS},WEIYU_GOOGLE_CLIENT_SECRET=google-client-secret:latest"
fi

if [ -n "${WECHAT_APPID:-}" ]; then
  echo "==> 微信 AppSecret（wechat-secret）"
  ensure_secret wechat-secret
  if ! has_version wechat-secret || [ "${WECHAT_SECRET_UPDATE:-}" = "1" ]; then
    read -r -s -p "    粘贴服务号的 AppSecret（不会显示）：" WX_SECRET; echo
    [ -n "${WX_SECRET}" ] || { echo "没有输入 AppSecret" >&2; exit 1; }
    printf '%s' "${WX_SECRET}" | gcloud secrets versions add wechat-secret --data-file=- >/dev/null
    unset WX_SECRET
  fi
  ENVS="${ENVS},WEIYU_WECHAT_APPID=${WECHAT_APPID}"
  SECRETS="${SECRETS},WEIYU_WECHAT_SECRET=wechat-secret:latest"
fi
if [ -n "${WECHAT_VERIFY:-}" ]; then
  ENVS="${ENVS},WEIYU_WECHAT_VERIFY=${WECHAT_VERIFY}"
fi

echo "==> 更新服务配置（会生成一个新修订版本，不重新构建）"
gcloud run services update "${SERVICE}" --region "${REGION}" \
  --update-env-vars "${ENVS}" --update-secrets "${SECRETS}" >/dev/null

echo
echo "完成：${URL}"
echo "Google OAuth 客户端的“已获授权的重定向 URI”填：${URL}/auth/google/callback"
if [ -n "${WECHAT_APPID:-}" ]; then
  echo "微信后台“网页授权域名”填：${URL#https://}"
fi
if [ -z "${GOOGLE_CLIENT_ID:-}${WECHAT_APPID:-}" ]; then
  echo "还没配置登录方式：登录按钮暂不显示，分析功能不受影响。建好 Google OAuth 客户端后带上 GOOGLE_CLIENT_ID=... 再运行一次。"
fi
