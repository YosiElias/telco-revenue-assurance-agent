#!/bin/bash
# Entrypoint for the analyst UI image.
#
# Renders the nginx server configuration from the template the image ships
# (packages/ui/nginx/default.conf.template) by substituting exactly the
# API_UPSTREAM variable — nginx runtime variables ($uri, $remote_addr, ...)
# stay intact because envsubst only substitutes the names it is given. The
# UI Deployment must always set API_UPSTREAM: envsubst renders an unset
# variable as an empty string, which would turn proxy_pass into a runtime
# 502 instead of a startup failure, so an empty value aborts here instead.
set -euo pipefail

if [ -z "${API_UPSTREAM:-}" ]; then
    echo "ERROR: API_UPSTREAM is not set — refusing to render an nginx config that would 502" >&2
    exit 1
fi

envsubst '${API_UPSTREAM}' \
    < /etc/nginx/templates/default.conf.template \
    > /etc/nginx/conf.d/default.conf

exec nginx -g 'daemon off;'
