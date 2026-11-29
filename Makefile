VERSION := $(shell python3 -c 'import sys; sys.path.insert(0, "."); from omrpipe import VERSION; print(VERSION)')
DESTDIR ?=
PREFIX ?= /usr
USERUNITDIR ?= $(PREFIX)/lib/systemd/user
LIBDIR := $(PREFIX)/lib/omr-service
DOCDIR ?= $(PREFIX)/share/doc/packages/omr-service

FILES := Makefile README.md DESIGN.md LICENSE omr-service.spec bin/* omrsvc/*.py omrsvc/static/* \
         omrpipe/*.py dist/omr-service.conf.example dist/omr-service.service dist/farm/* tests/*.py

# The score view in the browser needs the Verovio toolkit (LGPL-3.0): one file with its
# WebAssembly inside. It is not in git; `make verovio` fetches this version with npm
# and checks it against its hash.
VEROVIO_VERSION := 6.4.1
VEROVIO_SHA256 := 682b0917fa3b1a4977ed69cc19615816c21a95a71334be261e64d0aa5fa8a584
VENDOR := omrsvc/static/vendor

.PHONY: all install check dist verovio

all:

# The launchers find their packages next to themselves (through the symlinks in bin/).
install:
	install -d $(DESTDIR)$(LIBDIR)/bin $(DESTDIR)$(LIBDIR)/omrsvc/static $(DESTDIR)$(LIBDIR)/omrpipe \
	    $(DESTDIR)$(PREFIX)/bin
	install -m 644 omrsvc/*.py $(DESTDIR)$(LIBDIR)/omrsvc/
	install -m 644 omrsvc/static/*.* $(DESTDIR)$(LIBDIR)/omrsvc/static/
	if [ -d $(VENDOR) ]; then install -d $(DESTDIR)$(LIBDIR)/omrsvc/static/vendor && \
	    install -m 644 $(VENDOR)/* $(DESTDIR)$(LIBDIR)/omrsvc/static/vendor/; fi
	install -m 644 omrpipe/*.py $(DESTDIR)$(LIBDIR)/omrpipe/
	install -m 755 bin/omr-service bin/omrpipe $(DESTDIR)$(LIBDIR)/bin/
	ln -sf ../lib/omr-service/bin/omr-service $(DESTDIR)$(PREFIX)/bin/omr-service
	ln -sf ../lib/omr-service/bin/omrpipe $(DESTDIR)$(PREFIX)/bin/omrpipe
	install -D -m 644 dist/omr-service.service $(DESTDIR)$(USERUNITDIR)/omr-service.service
	install -D -m 644 dist/omr-service.conf.example $(DESTDIR)$(DOCDIR)/omr-service.conf.example
	install -D -m 644 dist/farm/homr-svc.conf $(DESTDIR)$(DOCDIR)/farm/homr-svc.conf

verovio:
	tmp=$$(mktemp -d) && npm install --prefix $$tmp --no-audit --no-fund --ignore-scripts \
	    verovio@$(VEROVIO_VERSION) && \
	    echo "$(VEROVIO_SHA256)  $$tmp/node_modules/verovio/dist/verovio-toolkit-wasm.js" | sha256sum -c - && \
	    install -D -m 644 $$tmp/node_modules/verovio/dist/verovio-toolkit-wasm.js \
	        $(VENDOR)/verovio-toolkit-wasm.js && \
	    printf 'verovio %s, LGPL-3.0-only, https://www.verovio.org, from the npm package\n' \
	        $(VEROVIO_VERSION) > $(VENDOR)/verovio.txt

check:
	python3 -W error -m unittest discover -s tests

# reproducible tarball: fixed order, owner and mtime
dist:
	tar --sort=name --owner=0 --group=0 --mtime=@$$(git log -1 --format=%ct 2>/dev/null || echo 0) \
	    --transform 's,^,omr-service-$(VERSION)/,' -czf omr-service-$(VERSION).tar.gz $(FILES)
