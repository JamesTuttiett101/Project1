#!/usr/bin/env bash
# YeYo demo: one-off setup for a personal Google Cloud project.
# Run from the google-yeyo folder in Cloud Shell:   bash setup/setup.sh
# Safe to re-run (it rebuilds the demo data). Takes about 10 minutes.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
EMBEDDING_ENDPOINT="${EMBEDDING_ENDPOINT:-text-embedding-005}"   # or gemini-embedding-001
ARMOR_LOCATION="${ARMOR_LOCATION:-us-central1}"
ARMOR_TEMPLATE="${ARMOR_TEMPLATE:-yeyo-guard}"

[[ -n "${PROJECT_ID}" ]] || { echo "Set a project first: gcloud config set project YOUR_PROJECT_ID"; exit 1; }
echo "Project: ${PROJECT_ID}"

echo "1/7 Enabling APIs"
gcloud services enable aiplatform.googleapis.com bigquery.googleapis.com \
  bigqueryconnection.googleapis.com modelarmor.googleapis.com --project "${PROJECT_ID}"

echo "2/7 Installing Python packages"
pip install --quiet --user -r agent/requirements.txt

echo "3/7 Building YeYo's catalogue, members and orders in BigQuery"
python3 setup/build_data.py --project "${PROJECT_ID}"

echo "4/7 Rendering SQL with your project ID into sql/rendered/"
mkdir -p sql/rendered
for f in sql/0*.sql; do
  sed -e "s/\${PROJECT_ID}/${PROJECT_ID}/g" \
      -e "s/\${EMBEDDING_ENDPOINT}/${EMBEDDING_ENDPOINT}/g" "$f" > "sql/rendered/$(basename "$f")"
done

echo "5/7 Creating the BigQuery to Vertex AI connection"
bq mk --connection --project_id="${PROJECT_ID}" --location=US \
  --connection_type=CLOUD_RESOURCE yeyo_vertex 2>/dev/null || echo "   connection already exists"
CONN_SA=$(bq show --format=json --connection "${PROJECT_ID}.us.yeyo_vertex" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["cloudResource"]["serviceAccountId"])')
gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${CONN_SA}" --role="roles/aiplatform.user" --condition=None --quiet >/dev/null
echo "   granted Vertex AI access to ${CONN_SA}; waiting 60s for it to take effect"
sleep 60

echo "6/7 Generating product embeddings in BigQuery"
bq query --project_id="${PROJECT_ID}" --use_legacy_sql=false --location=US < sql/rendered/02_embeddings.sql

echo "7/7 Creating the Model Armor template '${ARMOR_TEMPLATE}' in ${ARMOR_LOCATION}"
gcloud model-armor templates create "${ARMOR_TEMPLATE}" \
  --project="${PROJECT_ID}" --location="${ARMOR_LOCATION}" \
  --pi-and-jailbreak-filter-settings-enforcement=enabled \
  --pi-and-jailbreak-filter-settings-confidence-level=medium-and-above \
  --malicious-uri-filter-settings-enforcement=enabled \
  --basic-config-filter-enforcement=enabled \
  --rai-settings-filters='[{"filterType":"HATE_SPEECH","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"HARASSMENT","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"DANGEROUS","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"SEXUALLY_EXPLICIT","confidenceLevel":"MEDIUM_AND_ABOVE"}]' \
  || echo "   template not created (it may already exist; see the message above)"

cat > agent/yeyo_agent/.env <<EOF
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
YEYO_MODEL=gemini-3-flash-preview
YEYO_DATASET=${PROJECT_ID}.yeyo
YEYO_MEMBER_ID=M-1001
YEYO_HOLD_LIMIT=2
MODEL_ARMOR_TEMPLATE=projects/${PROJECT_ID}/locations/${ARMOR_LOCATION}/templates/${ARMOR_TEMPLATE}
EOF

echo
echo "Done. Signed-in demo member: Amelia Hart (M-1001)."
echo "  Her orders: YO-20481 (delivered, Merino Crew), YO-20513 (shipped). Another member's order: YO-20377."
echo "Agent settings written to agent/yeyo_agent/.env"
echo "Next: bash deploy/deploy.sh   (or, to try it in Cloud Shell first: cd agent && adk web --port 8080)"
