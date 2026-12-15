#!/usr/bin/env bash
# Prove, without changing anything, that production's active revision runs the
# image a release approved, and that it answers. Read-only: it only reads the
# container app and calls its public URL.
#
#   scripts/verify-production-release.sh CANDIDATE_JSON PRODUCTION_PREFIX
#
# CANDIDATE_JSON is a release's evidence/candidate.json; its "image" is the
# digest-pinned reference the promotion wrote. Needs az (logged in, read access
# to the production resource group), jq and curl. Prints verdicts only, never
# an id, a digest or a URL. Exit 0: proven; 1: a check failed; 2: usage.
set -euo pipefail

[ "$#" -eq 2 ] || { echo "usage: $0 CANDIDATE_JSON PRODUCTION_PREFIX" >&2; exit 2; }
candidate="$1"
prefix="$2"
[ -f "$candidate" ] || { echo "no candidate file" >&2; exit 2; }
[ -n "$prefix" ] || { echo "empty production prefix" >&2; exit 2; }

approved="$(jq -r '.image // empty' "$candidate")"
if ! printf '%s' "$approved" | grep -Eq '^[^@]+@sha256:[0-9a-f]{64}$'; then
  echo "FAIL the candidate carries no digest-pinned image" >&2
  exit 1
fi

app="${prefix}-app"
group="${prefix}-rg"

# The revisions that are active and take traffic, with the image each runs.
revisions="$(az containerapp revision list --name "$app" --resource-group "$group" \
  --query "[?properties.active && properties.trafficWeight > \`0\`].{image: properties.template.containers[0].image, weight: properties.trafficWeight, state: properties.runningState}" \
  --output json)"
count="$(jq 'length' <<<"$revisions")"
if [ "$count" -lt 1 ]; then
  echo "FAIL no active revision takes traffic" >&2
  exit 1
fi
wrong="$(jq --arg image "$approved" '[.[] | select(.image != $image)] | length' <<<"$revisions")"
if [ "$wrong" -ne 0 ]; then
  echo "FAIL $wrong of $count traffic-taking revisions run an image other than the approved one" >&2
  exit 1
fi
notrunning="$(jq '[.[] | select((.state // "") | test("^(Running|RunningAtMaxScale)$") | not)] | length' <<<"$revisions")"
if [ "$notrunning" -ne 0 ]; then
  states="$(jq -r '[.[] | (.state // "none")] | join(",")' <<<"$revisions")"
  echo "FAIL $notrunning of $count traffic-taking revisions are not running (states: $states)" >&2
  exit 1
fi
echo "OK   $count active revision(s) run the approved image"

# The app's own template must name it too: the next revision is not another image.
template="$(az containerapp show --name "$app" --resource-group "$group" \
  --query 'properties.template.containers[0].image' --output tsv)"
if [ "$template" != "$approved" ]; then
  echo "FAIL the app template names an image other than the approved one" >&2
  exit 1
fi
echo "OK   the app template names the approved image"

fqdn="$(az containerapp show --name "$app" --resource-group "$group" \
  --query properties.configuration.ingress.fqdn --output tsv)"
ready=false
for _ in $(seq 1 30); do
  status="$(curl --silent --max-time 10 --output /dev/null --write-out '%{http_code}' \
    "https://$fqdn/health")" || status=000
  if [ "$status" = 200 ]; then
    ready=true
    break
  fi
  sleep 10
done
[ "$ready" = true ] || { echo "FAIL /health never answered 200" >&2; exit 1; }
echo "OK   /health answers 200"
curl --fail --silent --show-error --max-time 30 "https://$fqdn/" >/dev/null
echo "OK   / answers"
