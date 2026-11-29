# SPDX-License-Identifier: AGPL-3.0-or-later
#!BuildTag: omr-service:latest
#!BuildTag: omr-service:0.1.0
#!UseOBSRepositories

# omr-service with everything a job needs on one host: the reader homr (this project's
# branch, as source), Tesseract for the lyrics, LilyPond for the engraving, poppler for
# PDF pages. Not in the image: Audiveris (the optional second reader) and the notehead
# detector (the optional checker).
#
#   podman run -d --name omr-service -p 127.0.0.1:8770:8770 -v omr-service:/var/lib/omr-service \
#       registry.opensuse.org/home/bmwiedemannai/music/containerfile/omr-service
#   podman logs omr-service        # the token of the first user; then http://127.0.0.1:8770/
#
# At its first start the container fetches homr's Python packages and models into the
# volume (about 400 MB, a few minutes, needs the network). To have them in the image
# instead, build it where the network is reachable:
#
#   podman build --build-arg PRELOAD=1 -t omr-service dist/container
FROM opensuse/tumbleweed

LABEL org.opencontainers.image.title="omr-service"
LABEL org.opencontainers.image.description="Photos of sheet music to MusicXML and LilyPond, with a list of what to double-check"
LABEL org.opencontainers.image.version="0.1.0"
LABEL org.opencontainers.image.licenses="AGPL-3.0-or-later"
LABEL org.opensuse.reference="registry.opensuse.org/home/bmwiedemannai/music/containerfile/omr-service:0.1.0"
LABEL org.openbuildservice.disturl="%DISTURL%"

# PACKAGE: what zypper installs as omr-service: the package of the repositories, or
# the path of an RPM in a directory mounted into the build (dist/container/build-local.sh)
ARG PACKAGE=omr-service
ARG PRELOAD=0

# fonts: LilyPond's text fonts, so that a PDF is the same wherever it is engraved
RUN zypper -n install --no-recommends --allow-unsigned-rpm \
        $PACKAGE \
        python3-pip \
        tesseract-ocr tesseract-ocr-traineddata-german tesseract-ocr-traineddata-english \
        lilypond poppler-tools \
        urw-base35-fonts-C059 urw-base35-fonts-NimbusSans urw-base35-fonts-NimbusMonoPS \
        catatonit util-linux timezone glibc-locale && \
    zypper clean --all && \
    install -d -o omr-service -g omr-service -m 0750 /var/lib/omr-service && \
    install -d -o omr-service -g omr-service /opt/omr-service

COPY container.conf /etc/omr-service/omr-service.conf
COPY omr-service-container /usr/bin/omr-service-container
# a source file in OBS keeps no file mode
RUN chmod 755 /usr/bin/omr-service-container

USER omr-service
ENV LANG=C.UTF-8 TZ=UTC
RUN if [ "$PRELOAD" = 1 ]; then HOME=/tmp omr-service-setup /opt/omr-service/engines; fi

WORKDIR /var/lib/omr-service
VOLUME /var/lib/omr-service
EXPOSE 8770
# catatonit as PID 1 reaps what engine processes leave behind
ENTRYPOINT ["/usr/bin/catatonit", "--", "/usr/bin/omr-service-container"]
