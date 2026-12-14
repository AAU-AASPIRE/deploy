# Zenoh's remote API for browsers (zenoh-ts): zenoh-bridge-remote-api, a zenohd with the remote_api plugin
# built in, from the zenoh-ts release (eclipse-zenoh/zenoh-ts), checked against the digest recorded when
# it was chosen (the release publishes none). A client of the lab's router; WebSockets on 10000. The musl
# build is linked against libgcc's unwinder (libgcc_s.so.1), which alpine leaves out.
FROM alpine:3.20
ARG ZENOH_TS=1.10.2
ARG SHA256=c61b2dee16d7f0d23c8a4e15b7e42996cc47f7103ff386e78e490950bea704e9
RUN apk add --no-cache libgcc \
 && apk add --no-cache curl unzip \
 && curl -fsSL -o /tmp/z.zip "https://github.com/eclipse-zenoh/zenoh-ts/releases/download/${ZENOH_TS}/zenoh-ts-${ZENOH_TS}-x86_64-unknown-linux-musl-standalone.zip" \
 && echo "${SHA256}  /tmp/z.zip" | sha256sum -c - \
 && unzip /tmp/z.zip zenoh-bridge-remote-api -d /usr/local/bin \
 && rm /tmp/z.zip && apk del curl unzip
EXPOSE 10000
ENTRYPOINT ["zenoh-bridge-remote-api"]
CMD ["-m", "client", "-e", "tcp/zenohd:7447", "--no-multicast-scouting", "--ws-port", "10000"]
