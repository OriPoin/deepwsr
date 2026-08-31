FROM lscr.io/linuxserver/chrome:latest

# nginx built-in sub_filter rewrites Chrome's /json responses. Chrome embeds
# ws URLs using the rewritten Host (127.0.0.1:9223), which outside clients
# cannot reach; nginx rewrites them back to the caller's Host.
COPY entrypoint.sh /custom-entrypoint.sh
COPY root/ /

RUN chmod +x /custom-entrypoint.sh /usr/local/bin/chrome-watchdog.sh \
    && chmod +x /etc/s6-overlay/s6-rc.d/nginx-cdp/run \
    && nginx -t -c /etc/nginx-cdp/nginx.conf \
    && ln -sf /custom-entrypoint.sh /entrypoint.sh

ENTRYPOINT ["/custom-entrypoint.sh"]
