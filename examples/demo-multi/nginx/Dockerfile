FROM nginx:alpine
COPY index.html /usr/share/nginx/html/index.html
RUN for step in 1 2 3 4 5 6; do echo "Nginx build step $step/6"; sleep 5; done; dd if=/dev/urandom of=/build-nonce bs=1048576 count=2
RUN sed -i "s/BUILD_TIME_UTC/$(date -u +%Y-%m-%dT%H:%M:%SZ)/" /usr/share/nginx/html/index.html
