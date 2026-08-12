FROM lscr.io/linuxserver/chrome:latest

COPY cdp-proxy.py /usr/local/bin/cdp-proxy.py
COPY cdp-fwd.py /usr/local/bin/cdp-fwd.py
COPY entrypoint.sh /custom-entrypoint.sh
COPY root/ /

RUN chmod +x /custom-entrypoint.sh /usr/local/bin/cdp-proxy.py /usr/local/bin/cdp-fwd.py /usr/local/bin/chrome-watchdog.sh \
    && chmod +x /etc/s6-overlay/s6-rc.d/cdp-proxy/run \
    && chmod +x /etc/s6-overlay/s6-rc.d/cdp-fwd/run \
    && ln -sf /custom-entrypoint.sh /entrypoint.sh

ENTRYPOINT ["/custom-entrypoint.sh"]
