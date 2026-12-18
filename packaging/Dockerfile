FROM debian:stable-slim AS base
ENV LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive
RUN set -eu; . /etc/os-release; cat /etc/os-release; \
    test "$(dpkg --print-architecture)" = amd64; \
    apt-get update --error-on=any; \
    apt-cache policy | grep -F "o=Debian,a=stable,n=$VERSION_CODENAME,"

FROM base AS build
RUN apt-get install -y --no-install-recommends build-essential cmake ninja-build \
    pkg-config python3-dev libjson-c-dev libssl-dev git
COPY source /src
RUN chmod -R a+rX /src && install -d -o nobody -g nogroup /work /out
ENV HOME=/work
USER nobody
WORKDIR /work
ARG TAG
RUN --network=none bash /src/packaging/build.sh "$TAG"

FROM base AS runtime
COPY --from=build /out /out
COPY previous /previous
COPY source/packaging/lifecycle.sh /lifecycle.sh
RUN test ! -e /usr/bin/cpymacs && test ! -e /usr/share/cpymacs && test ! -e /usr/share/doc/cpymacs \
    && touch /.cpymacs-test-image && mkdir -p /tmp/test-home/.config/cpymacs \
    && echo "# keep user settings" >/tmp/test-home/.config/cpymacs/init.py && echo "unsaved work" >/tmp/test-home/draft
# Restore this package's documentation despite the slim image's path-exclude rule.
RUN echo "path-include /usr/share/doc/cpymacs/*" >/etc/dpkg/dpkg.cfg.d/zz-cpymacs
RUN apt-get install -y --no-install-recommends /out/*.deb
RUN --network=none bash /lifecycle.sh fresh
RUN if [ -f /previous/old.deb ]; then apt-get install -y --no-install-recommends /previous/old.deb; fi
RUN --network=none if [ -f /previous/old.deb ]; then bash /lifecycle.sh upgrade; fi

FROM scratch
COPY --from=runtime /out/ /
