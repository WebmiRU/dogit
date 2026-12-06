FROM nginx:alpine
COPY index.html /usr/share/nginx/html/index.html
RUN for step in 1 2 3 4 5 6; do echo "Nginx build step $step/6"; sleep 5; done; dd if=/dev/urandom of=/build-nonce bs=1048576 count=2
RUN set -eu; \
    built_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; \
    html=/usr/share/nginx/html/index.html; \
    version="$(sed -n 's/.*<span id="frontend-version">\([^<]*\)<\/span>.*/\1/p' "$html")"; \
    test -n "$version"; \
    sed -i "s/BUILD_TIME_UTC/$built_at/" "$html"; \
    printf '{"version":"%s","built_at":"%s"}\n' "$version" "$built_at" > /usr/share/nginx/html/build-info.json
