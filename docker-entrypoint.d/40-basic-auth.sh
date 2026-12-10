#!/bin/sh
# Turns on HTTP basic auth when BASIC_AUTH_USER and BASIC_AUTH_PASSWORD are set.
set -e
CONF=/etc/nginx/conf.d/auth.inc
if [ -n "$BASIC_AUTH_USER" ] && [ -n "$BASIC_AUTH_PASSWORD" ]; then
  htpasswd -bc /etc/nginx/.htpasswd "$BASIC_AUTH_USER" "$BASIC_AUTH_PASSWORD" >/dev/null 2>&1
  printf 'auth_basic "OOS Tracker";\nauth_basic_user_file /etc/nginx/.htpasswd;\n' > "$CONF"
  echo "basic auth: on"
else
  : > "$CONF"
  echo "basic auth: off (set BASIC_AUTH_USER and BASIC_AUTH_PASSWORD to turn it on)"
fi
