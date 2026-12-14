#!/usr/bin/env bash
# Deploy the YeYo live demo service to Cloud Run (London), for the pages at
# jamestuttiett.uk/google-yeyo/shop/ and /google-yeyo/agents/.
# Run from the google-yeyo folder in Cloud Shell, after setup/setup.sh:
#   bash deploy/deploy.sh
set -euo pipefail

ENV_FILE="agent/yeyo_agent/.env"
[[ -f "$ENV_FILE" ]] || { echo "Run setup/setup.sh first (it writes $ENV_FILE)."; exit 1; }
set -a; source "$ENV_FILE"; set +a

PROJECT_ID="${GOOGLE_CLOUD_PROJECT}"
REGION="${REGION:-europe-west2}"
SERVICE="${SERVICE:-yeyo-agent}"
SA_NAME="yeyo-demo-run"
SA="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

if [[ -z "${DEMO_PASSCODE:-}" ]]; then
  read -r -s -p "Choose a passcode for the demo page (you'll type it on the website): " DEMO_PASSCODE; echo
fi
[[ ${#DEMO_PASSCODE} -ge 6 ]] || { echo "Use at least 6 characters."; exit 1; }

echo "1/4 Enabling Cloud Run and Cloud Build"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  --project "$PROJECT_ID"

echo "2/4 Service account with only what the demo needs"
gcloud iam service-accounts create "$SA_NAME" --project "$PROJECT_ID" \
  --display-name "YeYo demo (Cloud Run)" 2>/dev/null || echo "   service account already exists"
for ROLE in roles/aiplatform.user roles/bigquery.jobUser roles/bigquery.dataEditor \
            roles/bigquery.connectionUser roles/modelarmor.user; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$SA" \
    --role "$ROLE" --condition=None --quiet >/dev/null
done
# New projects build source deploys with the default compute service account
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member "serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role roles/run.builder --condition=None --quiet >/dev/null 2>&1 || true

echo "   image bucket for the storefront's product shots"
BUCKET="${PROJECT_ID}-yeyo-assets"
gcloud storage buckets create "gs://${BUCKET}" --project "$PROJECT_ID" --location "$REGION" \
  --uniform-bucket-level-access 2>/dev/null || echo "   bucket already exists"
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" --member "serviceAccount:$SA" \
  --role roles/storage.objectAdmin --quiet >/dev/null
MANDATE_SECRET="${MANDATE_SECRET:-$(python3 -c 'import secrets; print(secrets.token_hex(16))')}"

echo "3/4 Writing service settings"
ENV_YAML=$(mktemp)
cat > "$ENV_YAML" <<EOF
GOOGLE_GENAI_USE_VERTEXAI: "TRUE"
GOOGLE_CLOUD_PROJECT: "${PROJECT_ID}"
GOOGLE_CLOUD_LOCATION: "global"
YEYO_MODEL: "${YEYO_MODEL}"
YEYO_DATASET: "${YEYO_DATASET}"
YEYO_MEMBER_ID: "${YEYO_MEMBER_ID}"
YEYO_HOLD_LIMIT: "${YEYO_HOLD_LIMIT}"
ASSET_BUCKET: "${BUCKET}"
MANDATE_SECRET: "${MANDATE_SECRET}"
MODEL_ARMOR_TEMPLATE: "${MODEL_ARMOR_TEMPLATE}"
DEMO_PASSCODE: "${DEMO_PASSCODE}"
REGION: "${REGION}"
ALLOWED_ORIGINS: "https://jamestuttiett.uk,https://jamestuttiett101.github.io,http://localhost:8000"
EOF

echo "4/4 Building and deploying to Cloud Run in ${REGION} (about 3 to 5 minutes)"
gcloud run deploy "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --source . \
  --service-account "$SA" --allow-unauthenticated \
  --max-instances 1 --min-instances 0 --cpu 2 --memory 2Gi --timeout 600 --concurrency 40 \
  --env-vars-file "$ENV_YAML" --quiet
rm -f "$ENV_YAML"

URL=$(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')
echo
echo "Live service: $URL"
echo "Check it:     curl -s $URL/healthz"
echo
echo "Open https://jamestuttiett.uk/google-yeyo/shop/ (or jamestuttiett101.github.io/Project1/google-yeyo/shop/),"
echo "paste the service URL and your passcode, and press Connect. The agent-to-agent finale is at .../google-yeyo/agents/"
echo "First time only: on the shop page, open Under the hood > Catalogue and press 'Create product images'."
echo
echo "On interview day, keep one instance warm so the first answer is instant:"
echo "  gcloud run services update $SERVICE --region $REGION --min-instances 1"
echo "and afterwards, to stop paying for it:"
echo "  gcloud run services update $SERVICE --region $REGION --min-instances 0"
