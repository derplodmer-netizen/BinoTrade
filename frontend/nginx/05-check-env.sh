#!/bin/sh
# Fail fast with a readable message instead of a Mini App that cannot reach its backend.
case "$API_ORIGIN" in
  */) echo "BinoTrade web: API_ORIGIN must not end with '/' (got $API_ORIGIN)" >&2; exit 1 ;;
  https://*|http://*) ;;
  *) echo "BinoTrade web: set API_ORIGIN to the backend URL, e.g. https://binotrade-api.up.railway.app" >&2; exit 1 ;;
esac
