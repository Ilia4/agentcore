#!/usr/bin/env bash
# Manual main builds only. Do not tag, overwrite or publish an existing release.
set -euo pipefail
[[ "$GITHUB_EVENT_NAME" == workflow_dispatch && "$GITHUB_REF" == refs/heads/main ]]
[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ && "$(git rev-parse HEAD)" == "$GITHUB_SHA" ]]
[[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ ]]
[[ "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)" == "$GITHUB_SHA" ]]
(cd release && sha256sum --check SHA256SUMS)
(cd packages && sha256sum --check SHA256SUMS)
bundle=$(mktemp -d)
trap 'rm -rf -- "$bundle"' EXIT
cp "release/agentcore-$GITHUB_SHA.tar.gz" "$bundle/"
cp packages/agentcore-{connector,bridge}-0.3.1.zip "$bundle/"
{
  echo "commit=$GITHUB_SHA"
  echo "workflow=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/attempts/$GITHUB_RUN_ATTEMPT"
  docker image inspect --format '{{.Id}} {{json .RepoTags}}' "agentcore-backend:$GITHUB_SHA" "agentcore-ui:$GITHUB_SHA"
} > "$bundle/SOURCE"
cd "$bundle"
sha256sum ./*.tar.gz ./*.zip ./SOURCE > SHA256SUMS
sha256sum --check SHA256SUMS
for file in ./*; do
  test -f "$file" && test -s "$file" && test "$(stat -c %s "$file")" -lt 2147483648
done
cat SOURCE SHA256SUMS
sha256sum SHA256SUMS
tag="candidate-$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
id=$(gh api "repos/$GITHUB_REPOSITORY/releases" -X POST -f tag_name="$tag" \
  -f target_commitish="$GITHUB_SHA" -F draft=true -f name="$tag" --jq .id)
[[ "$id" =~ ^[0-9]+$ ]]
for file in ./*; do
  name=${file#./}
  expected="sha256:$(sha256sum "$file" | cut -d' ' -f1)"
  gh release upload "$tag" "$file" --repo "$GITHUB_REPOSITORY"
  actual=$(gh api "repos/$GITHUB_REPOSITORY/releases/$id" | jq -er --arg name "$name" '.assets[] | select(.name==$name) | .digest')
  test "$actual" = "$expected"
  echo "Verified $name $actual"
done
gh api "repos/$GITHUB_REPOSITORY/releases/$id" | jq -e --arg sha "$GITHUB_SHA" \
  '.draft and .target_commitish == $sha and (.assets | length == 5) and all(.assets[]; .state == "uploaded")'
echo "Verified draft $id for $GITHUB_SHA" >> "$GITHUB_STEP_SUMMARY"
