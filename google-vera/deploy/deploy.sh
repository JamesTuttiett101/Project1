#!/usr/bin/env bash
# Deploy the Vera Financial demo service to Cloud Run (London), for the page at
# jamestuttiett.uk/google-vera/. Run from the google-vera folder after setup/setup.sh:
#   bash deploy/deploy.sh
set -euo pipefail

ENV_FILE="vera_agent/.env"
[[ -f "$ENV_FILE" ]] || { echo "Run setup/setup.sh first (it writes $ENV_FILE)."; exit 1; }
set -a; source "$ENV_FILE"; set +a

PROJECT_ID="${GOOGLE_CLOUD_PROJECT}"
REGION="${REGION:-europe-west2}"
SERVICE="${SERVICE:-vera-demo}"
SA_NAME="vera-demo-run"
SA="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

if [[ -z "${DEMO_PASSCODE:-}" ]]; then
  read -r -s -p "Choose a passcode for the demo page (can be the same as YeYo's): " DEMO_PASSCODE; echo
fi
[[ ${#DEMO_PASSCODE} -ge 6 ]] || { echo "Use at least 6 characters."; exit 1; }

echo "1/4 Enabling Cloud Run and Cloud Build"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  --project "$PROJECT_ID"

echo "2/4 Service account with only what the demo needs"
gcloud iam service-accounts create "$SA_NAME" --project "$PROJECT_ID" \
  --display-name "Vera demo (Cloud Run)" 2>/dev/null || echo "   service account already exists"
for ROLE in roles/aiplatform.user roles/bigquery.jobUser roles/bigquery.dataEditor roles/modelarmor.user; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$SA" \
    --role "$ROLE" --condition=None --quiet >/dev/null
done
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member "serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role roles/run.builder --condition=None --quiet >/dev/null 2>&1 || true

BUCKET="${PROJECT_ID}-vera-assets"
gcloud storage buckets create "gs://${BUCKET}" --project "$PROJECT_ID" --location "$REGION" \
  --uniform-bucket-level-access 2>/dev/null || echo "   image bucket already exists"
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" --member "serviceAccount:$SA" \
  --role roles/storage.objectAdmin --quiet >/dev/null

echo "3/4 Writing service settings"
ENV_YAML=$(mktemp)
cat > "$ENV_YAML" <<YAML
GOOGLE_GENAI_USE_VERTEXAI: "TRUE"
GOOGLE_CLOUD_PROJECT: "${PROJECT_ID}"
GOOGLE_CLOUD_LOCATION: "global"
VERA_MODEL: "${VERA_MODEL}"
VERA_DATASET: "${VERA_DATASET}"
MODEL_ARMOR_TEMPLATE: "${MODEL_ARMOR_TEMPLATE}"
ASSET_BUCKET: "${BUCKET}"
DEMO_PASSCODE: "${DEMO_PASSCODE}"
REGION: "${REGION}"
ALLOWED_ORIGINS: "https://jamestuttiett.uk,https://jamestuttiett101.github.io,http://localhost:8000"
YAML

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
echo "Open https://jamestuttiett.uk/google-vera/ , press Connect, paste the service URL and your passcode."
echo "First time only: Setup > Create persona images."
echo "Interview day:  gcloud run services update $SERVICE --region $REGION --min-instances 1"
echo "Afterwards:     gcloud run services update $SERVICE --region $REGION --min-instances 0"
