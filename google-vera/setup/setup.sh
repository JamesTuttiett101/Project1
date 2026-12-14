#!/usr/bin/env bash
# Vera Financial demo: one-off setup in your Google Cloud project (the same one as YeYo is fine).
# Run from the google-vera folder in Cloud Shell:   bash setup/setup.sh
# Safe to re-run: it rebuilds the synthetic data. Takes about 5 minutes.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
ARMOR_LOCATION="${ARMOR_LOCATION:-europe-west2}"
ARMOR_TEMPLATE="${ARMOR_TEMPLATE:-vera-guard}"
[[ -n "${PROJECT_ID}" ]] || { echo "Set a project first: gcloud config set project YOUR_PROJECT_ID"; exit 1; }
echo "Project: ${PROJECT_ID}"

echo "1/4 Enabling APIs"
gcloud services enable aiplatform.googleapis.com bigquery.googleapis.com modelarmor.googleapis.com \
  storage.googleapis.com --project "${PROJECT_ID}"

echo "2/4 Installing Python packages"
pip install --quiet --user google-cloud-bigquery

echo "3/4 Building Vera's synthetic bank in BigQuery (EU): 220 branches, 50,000 customers, 12 weeks of referrals"
python3 setup/build_data.py --project "${PROJECT_ID}"

echo "4/4 Creating the Model Armor template '${ARMOR_TEMPLATE}' in ${ARMOR_LOCATION}"
create_template() {
  gcloud model-armor templates create "${ARMOR_TEMPLATE}" \
    --project="${PROJECT_ID}" --location="$1" \
    --pi-and-jailbreak-filter-settings-enforcement=enabled \
    --pi-and-jailbreak-filter-settings-confidence-level=medium-and-above \
    --malicious-uri-filter-settings-enforcement=enabled \
    --basic-config-filter-enforcement=enabled \
    --rai-settings-filters='[{"filterType":"HATE_SPEECH","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"HARASSMENT","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"DANGEROUS","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"SEXUALLY_EXPLICIT","confidenceLevel":"MEDIUM_AND_ABOVE"}]'
}
if ! create_template "${ARMOR_LOCATION}"; then
  if gcloud model-armor templates describe "${ARMOR_TEMPLATE}" --project="${PROJECT_ID}" --location="${ARMOR_LOCATION}" >/dev/null 2>&1; then
    echo "   template already exists in ${ARMOR_LOCATION}"
  else
    echo "   ${ARMOR_LOCATION} didn't work; trying europe-west4, then us-central1"
    ARMOR_LOCATION=europe-west4
    create_template "${ARMOR_LOCATION}" || { ARMOR_LOCATION=us-central1; create_template "${ARMOR_LOCATION}" || echo "   (it may already exist)"; }
  fi
fi

mkdir -p vera_agent
cat > vera_agent/.env <<ENV
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
VERA_MODEL=gemini-3-flash-preview
VERA_DATASET=${PROJECT_ID}.vera
MODEL_ARMOR_TEMPLATE=projects/${PROJECT_ID}/locations/${ARMOR_LOCATION}/templates/${ARMOR_TEMPLATE}
ENV

echo
echo "Done. Demo customers at the Harrogate branch: Margaret Ellison (V-1001), Frank Whitaker (V-1002, support needs)."
echo "App customer: Jordan Reid (V-1003). Settings written to vera_agent/.env"
echo "Next: bash deploy/deploy.sh"
