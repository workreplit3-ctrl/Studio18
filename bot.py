TOKEN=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
REPO=workreplit3-ctrl/Studio18

curl -s -X PUT "https://api.github.com/repos/$REPO/contents/requirements.txt" \
  -H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github+json" \
  -d '{"message":"add requirements","content":"YWlvaWdyYW0+PTEuMzphcHBzCmFpb2h0dHA+PTMuOQo="}'

curl -s -X PUT "https://api.github.com/repos/$REPO/contents/bot.py" \
  -H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github+json" \
  -d '{"message":"add bot","content":"IyAtKi0gY29kaW5nOiB1dGYtOCAtKi0KaW1wb3J0IGFzeW5jaW8sIG9zLCB0aW1lLCBhaW9odHRwCmZyb20gYWlvZ3JhbSBpbXBvcnQgQm90LCBEaXNwYXRjaGVyLCBGCmZyb20gYWlvZ3JhbS50eXBlcyBpbXBvcnQgTWVzc2FnZSwgSW5saW5lS2V5Ym9hcmRNYXJrdXAsIElubGluZUtleWJvYXJkQnV0dG9uLCBXZWJBcHBJbmZvCmZyb20gYWlvZ3JhbS5maWx0ZXJzIGltcG9ydCBDb21tYW5kU3RhcnQKZnJvbSBhaW9odHRwIGltcG9ydCB3ZWIKCkJPVF9UT0tFTiA9IG9zLmVudmlyb25bIkJPVF9UT0tFTiJdCkNSWVBUT0JPVF9UT0tFTiA9IG9zLmVudmlyb25bIkNSWVBUT0JPVF9UT0tFTiJdClJFUExJQ0FURV9UT0tFTiA9IG9zLmVudmlyb24uZ2V0KCJSRVBMSUNBVEVfVE9LRU4iLCAick44X1pvaFAzM2lqejNCZGtsdXM3M0RzNWVzalBYdGlYdk8yR1FQbTUyIikKV0FMTEVUID0gb3MuZW52aXJvbi5nZXQoIldBTExFVCIsICJVUUNpT2VBSm4tT0o1dWZCeEtHZWp0Z0x2WlBueVM4UEE5WGVLB2RZR1ZCQnNkMm4iKQpNSU5JX0FQUF9VUkwgPSBvcy5lbnZpcm9uLmdldCgiTUlOSV9BUFBfVVJMIiwgImh0dHBzOi8vdHZvaS1ob3N0IikKRkVFIChmbG9hdChvcy5lbnZpcm9uLmdldCgiRkVFIiwgIjAuMDIiKSkKUE9SVCA9IGludChvcy5lbnZpcm9uLmdldCgiUE9SVCIsICI4MDgwIikpCg=="}}'
